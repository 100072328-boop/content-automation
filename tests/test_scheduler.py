import io
import json
import subprocess
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID

from opsloop.collector import CollectionError, Collector, parse_snapshot
from opsloop.scheduler import Scheduler, read_snapshot, stamp, zero_counts


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.config_path = self.path / "sources.json"
        self.db_path = self.path / "collector.db"
        self.config = json.loads((Path(__file__).resolve().parents[1] /
                                  "harness-config/runtime-configs/collector-sources.json").read_text())
        self.config.pop("ai_watch", None)
        self.config["scheduler"].pop("coverage_trial", None)
        self.config["scheduler"].pop("routine_pacing_window_hours", None)
        self.config["scheduler"].pop("continuous_poll", None)
        self.config["sources"] = self.config["sources"][:1]
        self.source = self.config["sources"][0]
        self.source.pop("refresh_interval_seconds", None)
        self.source_id = self.source["source_id"]
        self.clock = datetime(2026, 12, 10, 0, 0, 0, tzinfo=timezone.utc)
        clock = patch("opsloop.collector.utc_now", side_effect=lambda: stamp(self.clock))
        clock.start()
        self.addCleanup(clock.stop)

    def open(self):
        self.config_path.write_text(json.dumps(self.config))
        collector = Collector(self.config_path, self.db_path)
        self.addCleanup(collector.close)
        return Scheduler(collector)

    def test_github_release_snapshot_preserves_conditional_requests_and_rate_limits(self):
        source = dict(self.source, json_shape="github_releases", allowed_hosts=["api.github.com"],
                      url="https://api.github.com/repos/example/engine/releases?per_page=10")
        settings = {"max_feed_bytes": 1000, "timeout_seconds": 30}
        responses = (
            subprocess.CompletedProcess([], 0, b'HTTP/2.0 200 OK\r\nEtag: "v1"\r\n\r\n[]'),
            subprocess.CompletedProcess([], 1, b'HTTP/2.0 304 Not Modified\r\nEtag: "v1"\r\n\r\n'),
            subprocess.CompletedProcess([], 1, b'HTTP/2.0 403 Forbidden\r\nX-Ratelimit-Remaining: 0\r\n\r\n'),
        )
        with patch("opsloop.scheduler.subprocess.run", side_effect=responses) as cli:
            self.assertEqual(read_snapshot(source, settings, {}), (b"[]", '"v1"', None))
            self.assertEqual(read_snapshot(source, settings, {"If-None-Match": '"v1"'}), (None, None, None))
            self.assertIn('If-None-Match: "v1"', cli.call_args.args[0])
            with self.assertRaises(urllib.error.HTTPError) as err:
                read_snapshot(source, settings, {})
            self.assertEqual(err.exception.code, 429)

    def snapshot(self, count=1):
        date = (self.clock - timedelta(minutes=30)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        entries = [f"<item><guid>{i}</guid><title>News {i}</title><link>https://openai.com/{i}</link>"
                   f"<pubDate>{date}</pubDate></item>" for i in range(count)]
        return ("<rss><channel>" + "".join(entries) + "</channel></rss>").encode(), '"v1"', None

    def enable_trial(self, **params):
        self.source["intelligence"] = {"publisher_id": "test-media", "role": "media", "region": "domestic"}
        self.config["scheduler"]["coverage_trial"] = {
            "starts_at": stamp(self.clock), "duration_hours": 72,
            "priority_requests": 24, "hotspot_requests": 6, "due_sla_seconds": 3600, "due_sla_percent": 90,
            "min_fresh_growth_percent": 10, "min_publishers_per_day": 1,
            "priority_sources": [self.source_id], "deprioritized_sources": [],
        }
        self.config["scheduler"]["coverage_trial"].update(params)

    def test_routine_pacing_defers_bursts_and_preserves_priority_and_daily_caps(self):
        self.enable_trial()
        self.config["scheduler"].update(routine_pacing_window_hours=3, project_request_limit=16,
                                        global_request_limit=16)
        scheduler = self.open()
        now = stamp(self.clock)

        def add_routine_usage(count, hours_ago):
            requested_at = stamp(self.clock - timedelta(hours=hours_ago))
            with scheduler.db:
                for _ in range(count):
                    result = scheduler.db.execute(
                        "INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                        (scheduler.project, "other-source", requested_at))
                    scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope,budget_lane) VALUES(?,?,?)",
                                         (result.lastrowid, "other-scope", "routine"))

        add_routine_usage(2, hours_ago=1)
        job = {"target_url": None, "reason": "manual", "mode": "live", "attempts": 0}
        later = stamp(self.clock + timedelta(hours=2))
        self.assertEqual(scheduler.routine_pacing(now), {"scope": "routine", "window_hours": 3, "used": 2,
                         "limit": 2, "exhausted": True, "next_capacity_at": later})
        priority = dict(job, reason="scheduled")
        hotspot = dict(job, reason="targeted_check")
        self.assertEqual(scheduler._request_ready_at(self.source, priority, now)[::3], (now, "priority"))
        self.assertEqual(scheduler._request_ready_at(self.source, hotspot, now)[::3], (now, "hotspot"))
        self.assertEqual(scheduler._request_ready_at(self.source, job, now)[0], later)
        self.assertEqual(scheduler._request_ready_at(self.source, job, later)[0], later)

        add_routine_usage(14, hours_ago=4)
        self.assertEqual(scheduler._request_ready_at(self.source, job, later)[0],
                         stamp(self.clock + timedelta(hours=20)))

    def test_startup_and_idle_poll_choose_an_available_source(self):
        alternate = dict(self.source, source_id="alternate", url="https://alternate.example/rss",
                         allowed_hosts=["alternate.example"])
        self.config["sources"].append(alternate)
        self.config["scheduler"]["continuous_poll"] = {"gap_seconds": 1800, "sources": [self.source_id, "alternate"]}
        scheduler = self.open()
        now = stamp(self.clock)
        due = stamp(self.clock + timedelta(hours=4))
        with scheduler.transaction():
            for source in scheduler.sources.values():
                scheduler._state(source, now)
                scheduler.db.execute("UPDATE dispatch_state SET next_due=? WHERE project=? AND source=?",
                                     (due, *scheduler.identity(source)))
            scheduler.db.execute("INSERT INTO dispatch_scope_holds(scope,until) VALUES(?,?)",
                                 (scheduler.scope(self.source), due))
            scheduler.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                 (scheduler.project, "another-source", stamp(self.clock - timedelta(minutes=5))))

        def alternate_snapshot(*args):
            body, etag, modified = self.snapshot()
            return body.replace(b"openai.com", b"alternate.example"), etag, modified

        with patch("opsloop.scheduler.read_snapshot", side_effect=alternate_snapshot) as fetch:
            self.assertEqual(scheduler.tick()["results"], [])
            held = scheduler.enqueue(self.source_id, "manual", "queued-during-cooldown")["job_id"]
            scheduler.tick(startup=True)
            fetch.assert_called_once()
            self.assertEqual(scheduler.db.execute("SELECT due FROM dispatch_jobs WHERE id=?", (held,)).fetchone()[0],
                             due)
            self.assertEqual(fetch.call_args.args[0]["source_id"], "alternate")
            scheduler.tick()
            fetch.assert_called_once()

            self.clock += timedelta(minutes=10)
            scheduler.tick()
            self.assertEqual(fetch.call_count, 2)
            self.clock += timedelta(minutes=30)
            with scheduler.db:
                scheduler.db.execute("UPDATE dispatch_runtime SET heartbeat=? WHERE project=?",
                                     (stamp(self.clock - timedelta(seconds=15)), scheduler.project))
            scheduler.tick()
            self.assertEqual(fetch.call_count, 3)

        rows = scheduler.db.execute("""SELECT source,status FROM dispatch_jobs WHERE operator_note='自动续采'
                                       ORDER BY created""").fetchall()
        self.assertEqual([tuple(row) for row in rows], [("alternate", "done")] * 3)
        self.assertEqual(scheduler.db.execute("SELECT until FROM dispatch_scope_holds").fetchone()[0], due)

    def test_transient_startup_failures_allow_an_earlier_poll_after_network_returns(self):
        alternate = dict(self.source, source_id="alternate", url="https://alternate.example/rss",
                         allowed_hosts=["alternate.example"])
        self.config["sources"].append(alternate)
        self.config["settings"]["retry_delays_seconds"] = [60, 300]
        self.config["scheduler"]["retry_jitter_seconds"] = 0
        self.config["scheduler"]["continuous_poll"] = {"gap_seconds": 1800, "sources": [self.source_id, "alternate"]}
        scheduler = self.open()
        startup = self.clock
        due = stamp(startup + timedelta(hours=4))
        network_returns = startup + timedelta(minutes=10)
        with scheduler.transaction():
            for source in scheduler.sources.values():
                scheduler._state(source, stamp(startup))
                scheduler.db.execute("UPDATE dispatch_state SET next_due=? WHERE project=? AND source=?",
                                     (due, *scheduler.identity(source)))

        def fetch(source, *args):
            if self.clock < network_returns:
                raise TimeoutError("network is not ready after startup")
            self.assertEqual(source["source_id"], "alternate")
            return None, None, None

        with patch("opsloop.scheduler.read_snapshot", side_effect=fetch):
            for minute in range(12):
                self.clock = startup + timedelta(minutes=minute)
                scheduler.tick(startup=minute == 0)

        rows = scheduler.db.execute("""SELECT r.source_id,r.requested_at,j.status
            FROM source_requests r JOIN dispatch_requests d ON r.id=d.request_id
            JOIN dispatch_jobs j ON d.job_id=j.id ORDER BY r.id""").fetchall()
        self.assertEqual([tuple(row) for row in rows], [
            (self.source_id, stamp(startup + timedelta(minutes=minute)), "failed")
            for minute in (0, 1, 6)
        ] + [("alternate", stamp(startup + timedelta(minutes=11)), "done")])

    def test_startup_reclaims_a_lease_without_waiting_for_its_deadline(self):
        self.source["poll_enabled"] = False
        scheduler = self.open()
        job_id = scheduler.enqueue(self.source_id, "manual", "interrupted")["job_id"]
        future = stamp(self.clock + timedelta(minutes=3))
        with scheduler.db:
            scheduler.db.execute("UPDATE dispatch_jobs SET status='running',token='old',lease_until=? WHERE id=?",
                                 (future, job_id))
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()) as fetch:
            scheduler.tick()
            fetch.assert_not_called()
            scheduler.tick(startup=True)
            fetch.assert_called_once()
        job = scheduler.db.execute("SELECT status,attempts,token FROM dispatch_jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(tuple(job), ("done", 1, None))

    def test_small_source_cap_retains_most_requests_for_regular_polling(self):
        self.source.update(max_requests_per_day=3, poll_enabled=False)
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()) as fetch:
            for offset in range(3):
                self.clock += timedelta(minutes=1)
                scheduler.enqueue(self.source_id, "manual", f"poll:{offset}")
                scheduler.tick()
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(scheduler.db.execute("SELECT COUNT(*) FROM source_requests").fetchone()[0], 2)

    def test_budget_change_revisits_request_waits_after_reload(self):
        self.config["scheduler"].update(project_request_limit=1, global_request_limit=1, scope_request_limit=1)
        self.source["poll_enabled"] = False
        for source_id, host in (("shared", "shared.example"), ("backoff", "backoff.example")):
            self.config["sources"].append(dict(self.source, source_id=source_id, url=f"https://{host}/rss",
                                               allowed_hosts=[host]))
        scheduler = self.open()
        earlier = stamp(self.clock - timedelta(hours=1))
        old_due = stamp(self.clock + timedelta(hours=23))
        retry_due = stamp(self.clock + timedelta(minutes=5))
        resume = scheduler.enqueue(self.source_id, "manual", "scheduled-again")["job_id"]
        shared = scheduler.enqueue("shared", "manual", "shared-wait")["job_id"]
        backoff = scheduler.enqueue("backoff", "manual", "failure-backoff")["job_id"]
        with scheduler.db:
            used = scheduler.db.execute(
                "INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                (scheduler.project, "another-source", earlier))
            scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope) VALUES(?,?)",
                                 (used.lastrowid, "shared.example"))
            scheduler.db.execute("UPDATE dispatch_jobs SET attempts=1,error='temporary_failure' WHERE id=?", (resume,))
            scheduler.db.execute("""UPDATE dispatch_jobs SET status='waiting',attempts=1,
                                  error='temporary_failure',due=? WHERE id=?""", (retry_due, backoff))

        def due(db, job):
            return db.execute("SELECT due FROM dispatch_jobs WHERE id=?", (job,)).fetchone()[0]

        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()) as fetch:
            scheduler.tick()
            fetch.assert_not_called()
            self.assertEqual(due(scheduler.db, resume), old_due)
            self.assertEqual(due(scheduler.db, shared), old_due)

            self.config["scheduler"].update(project_request_limit=2, global_request_limit=2)
            reloaded = self.open()
            reloaded.tick()
            fetch.assert_called_once()
            resumed = reloaded.db.execute("SELECT status,attempts FROM dispatch_jobs WHERE id=?", (resume,)).fetchone()
            self.assertEqual(tuple(resumed), ("done", 2))
            self.assertEqual(due(reloaded.db, shared), old_due)
            self.assertEqual(due(reloaded.db, backoff), retry_due)

    def test_scope_request_override_does_not_increase_other_shared_quotas(self):
        self.config["scheduler"].update(scope_request_limit=1, scope_request_limits={"rsshub-x-public": 2})
        scheduler = self.open()
        now = stamp(self.clock)
        hour_ago = stamp(self.clock - timedelta(hours=1))
        job = {"target_url": None, "reason": "scheduled", "mode": "live", "attempts": 0}

        def record_request(scope):
            request = scheduler.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                           (scheduler.project, "another-source", hour_ago))
            scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope,budget_lane) VALUES(?,?,?)",
                                 (request.lastrowid, scope, "routine"))

        x_source = dict(self.source, request_scope="rsshub-x-public")
        other_source = dict(self.source, request_scope="default-public")
        with scheduler.db:
            record_request("rsshub-x-public")
            record_request("default-public")
            self.assertLessEqual(scheduler._request_ready_at(x_source, job, now)[0], now)
            self.assertGreater(scheduler._request_ready_at(other_source, job, now)[0], now)
            record_request("rsshub-x-public")
            self.assertGreater(scheduler._request_ready_at(x_source, job, now)[0], now)
        [scoped] = scheduler.status()["scheduler"]["source_scope_budgets"]
        self.assertEqual(scoped["scope"], "rsshub-x-public")
        self.assertEqual((scoped["used"], scoped["limit"], scoped["exhausted"]), (2, 2, True))
        self.assertEqual(scoped["next_capacity_at"], stamp(self.clock + timedelta(hours=23)))

    def test_snapshot_explains_ingestion_filters_without_changing_totals(self):
        self.source["intelligence"] = {"dedicated_ai": False, "ai_only_ingestion": True,
                                       "publisher_id": "test-media", "role": "media", "region": "domestic"}
        self.source["max_items_per_run"] = 1
        recent = self.clock - timedelta(minutes=30)
        old = self.clock - timedelta(days=self.config["settings"]["lookback_days"] + 1)
        entries = [
            ("Gemini model now available", recent),
            ("Spring recipes", recent),
            ("Gemini model archive", old),
            ("Gemini model evaluation", recent),
        ]
        body = "".join(f"<item><title>{title}</title><link>https://openai.com/{i}</link>"
                       f"<pubDate>{published.strftime('%a, %d %b %Y %H:%M:%S GMT')}</pubDate></item>"
                       for i, (title, published) in enumerate(entries))
        payload = f"<rss><channel>{body}</channel></rss>".encode()
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", return_value=(payload, None, None)) as reader:
            [first] = scheduler.tick()["results"]
            self.assertEqual(first["status"], "batch_saved")
            self.clock += timedelta(seconds=15)
            [result] = scheduler.tick()["results"]
            reader.assert_called_once()
        self.assertEqual((result["items_read"], result["inserted"], result["filtered"]), (2, 2, 2))
        self.assertEqual(result["snapshot"], {"received": 4, "newest_published_at": stamp(recent),
                                             "filtered_by": {"outside_ai_scope": 1, "outside_window": 1}})

    def test_news_index_detail_uses_separate_quota_and_preserves_signal_identity(self):
        source = {
            "source_id": "thinking-news", "name": "Thinking Machines Lab",
            "format": "official_news_index", "index_layout": "thinkingmachines",
            "platform_id": "official-news", "url": "https://thinkingmachines.ai/news/",
            "allowed_hosts": ["thinkingmachines.ai"], "article_hosts": ["thinkingmachines.ai"],
            "enabled": True, "capture_body": False, "refresh_interval_seconds": 86400,
            "max_requests_per_day": 2, "max_items_per_run": 10,
            "access_basis": "public newsroom", "license_status": "metadata", "config_version": "v1",
        }
        self.config["sources"] = [source]
        self.clock = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
        index = b"""<html><body><a href="/news/release/"><h2>New model</h2>
                      <time datetime="2026-12-18">Dec 18</time></a></body></html>"""
        detail = b"""<html><head><meta itemprop="datePublished" content="2026-12-18T09:00:00Z">
                     </head><body>New model</body></html>"""
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", side_effect=[(index, '"idx"', None),
                                                               (detail, '"article"', None)]) as reader:
            scheduler.tick()
            first = scheduler.db.execute("SELECT id,source_published_at,content_version FROM raw_signals").fetchone()
            self.assertIsNone(first["source_published_at"])
            self.clock += timedelta(seconds=30)
            scheduler.tick()
            updated = scheduler.db.execute("SELECT id,source_published_at,content_version FROM raw_signals").fetchone()
            self.assertEqual(updated["id"], first["id"])
            self.assertEqual(updated["source_published_at"], "2026-12-18T09:00:00+00:00")
            self.assertEqual(updated["content_version"], 2)
            self.assertEqual(reader.call_count, 2)
            self.assertEqual(reader.call_args_list[1].args[0]["url"], "https://thinkingmachines.ai/news/release/")
            self.assertEqual(reader.call_args_list[1].args[2], {})
        self.assertEqual(scheduler.db.execute("SELECT COUNT(*) FROM source_requests").fetchone()[0], 2)
        self.assertEqual(scheduler.db.execute("SELECT etag FROM dispatch_state WHERE source='thinking-news'").fetchone()[0],
                         '"idx"')

    def test_priority_official_detail_uses_spare_lane_without_waiting_for_routine(self):
        self.source = {
            "source_id": "thinking-news", "name": "Thinking Machines", "format": "official_news_index",
            "index_layout": "thinkingmachines", "platform_id": "official-news",
            "url": "https://thinkingmachines.ai/news/", "allowed_hosts": ["thinkingmachines.ai"],
            "article_hosts": ["thinkingmachines.ai"], "enabled": True, "capture_body": False,
            "refresh_interval_seconds": 86400, "max_requests_per_day": 2, "max_items_per_run": 10,
            "access_basis": "public newsroom", "license_status": "metadata", "config_version": "v1",
        }
        self.source_id = self.source["source_id"]
        self.config["sources"] = [self.source]
        self.clock = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
        self.config["scheduler"].update(project_request_limit=1, global_request_limit=1)
        self.enable_trial(priority_requests=2, hotspot_requests=1)
        self.source["intelligence"]["role"] = "specialist"
        scheduler = self.open()
        index = b'<a href="/news/release/"><h2>New model</h2><time datetime="2026-12-18">Dec 18</time></a>'
        detail = b'<meta property="article:published_time" content="2026-12-18T09:00:00Z">'
        with scheduler.db:
            request = scheduler.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                           (scheduler.project, "previous", stamp(self.clock)))
            scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope,budget_lane) VALUES(?,?,?)",
                                 (request.lastrowid, "other.example", "routine"))
        with patch("opsloop.scheduler.read_snapshot", side_effect=[(index, None, None), (detail, None, None)]) as fetch:
            scheduler.tick()
            self.clock += timedelta(seconds=30)
            with scheduler.transaction():
                scheduler._queue_news_detail(self.source, stamp(self.clock))
                scheduler.db.execute("UPDATE dispatch_jobs SET status='waiting',due=? WHERE reason='news_detail'",
                                     (stamp(self.clock + timedelta(hours=1)),))
            scheduler.tick()
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual(scheduler.db.execute("SELECT source_published_at FROM raw_signals").fetchone()[0],
                         "2026-12-18T09:00:00+00:00")
        self.assertEqual(dict(scheduler.db.execute("SELECT budget_lane,COUNT(*) FROM dispatch_requests GROUP BY budget_lane")),
                         {"routine": 1, "priority": 2})

    def test_new_source_priority_releases_waiting_baseline_only_once(self):
        self.config["scheduler"].update(project_request_limit=1, global_request_limit=1)
        self.enable_trial(priority_requests=2, hotspot_requests=1)
        self.source["poll_enabled"] = False
        new_source = dict(self.source, source_id="new-ai-source", poll_enabled=True,
                          intelligence={"publisher_id": "new-ai", "role": "primary", "region": "international"})
        self.config["sources"].append(new_source)
        scheduler = self.open()
        with scheduler.db:
            request = scheduler.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                           (scheduler.project, "previous", stamp(self.clock)))
            scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope,budget_lane) VALUES(?,?,?)",
                                 (request.lastrowid, "other.example", "routine"))
        with patch("opsloop.scheduler.read_snapshot") as fetch:
            scheduler.tick()
            fetch.assert_not_called()
        before = scheduler.db.execute("SELECT id,due,status FROM dispatch_jobs WHERE source=?",
                                      (new_source["source_id"],)).fetchone()
        self.assertEqual(before["status"], "waiting")
        self.assertGreater(before["due"], stamp(self.clock))
        self.config["scheduler"]["coverage_trial"]["first_run_priority_sources"] = [new_source["source_id"]]
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()) as fetch:
            scheduler.tick()
            fetch.assert_called_once()
        reserved = scheduler.db.execute("SELECT budget_lane FROM dispatch_requests WHERE job_id=?",
                                        (before["id"],)).fetchone()
        self.assertEqual(reserved["budget_lane"], "priority")
        self.assertEqual(scheduler.db.execute("SELECT status FROM dispatch_jobs WHERE id=?",
                                              (before["id"],)).fetchone()[0], "done")
        for mode in ("baseline", "live"):
            job = {"mode": mode, "reason": "scheduled", "attempts": 0}
            self.assertEqual(scheduler._budget_lane(new_source, job, stamp(self.clock)), "routine")

    def test_shared_official_bulletin_does_not_enqueue_its_own_detail(self):
        source = {
            "source_id": "ssi-news", "name": "SSI", "format": "official_news_index",
            "index_layout": "ssi-updates", "platform_id": "official-news",
            "url": "https://ssi.inc/updates", "allowed_hosts": ["ssi.inc"], "article_hosts": ["ssi.inc"],
            "enabled": True, "capture_body": False, "refresh_interval_seconds": 86400,
            "max_requests_per_day": 2, "max_items_per_run": 1,
            "access_basis": "public newsroom", "license_status": "metadata", "config_version": "v1",
        }
        self.config["sources"] = [source]
        self.clock = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
        index = b'<div id="maincontent"><div><i>December 18th, 2026 - Official research update</i></div></div>'
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", return_value=(index, None, None)) as reader:
            scheduler.tick()
            self.clock += timedelta(seconds=30)
            scheduler.tick()
            self.assertEqual(reader.call_count, 1)
        entry = scheduler.db.execute("SELECT canonical_url,published_date,source_published_at FROM raw_signals").fetchone()
        self.assertEqual(tuple(entry), (source["url"], "2026-12-18", None))
        self.assertEqual(scheduler.db.execute("SELECT COUNT(*) FROM dispatch_jobs WHERE reason='news_detail'").fetchone()[0], 0)

    def test_official_launch_poll_precedes_media_coverage_poll(self):
        self.enable_trial()
        official = dict(self.source, source_id="vendor-official-rss",
                        url="https://example.test/news/rss.xml", allowed_hosts=["example.test"],
                        poll_priority=95,
                        intelligence={"publisher_id": "vendor", "role": "primary",
                                      "region": "international"})
        self.config["sources"].append(official)
        self.config["scheduler"]["project_concurrency"] = 1
        scheduler = self.open()
        with patch.object(scheduler, "_worker", return_value={"status": "ok"}) as worker:
            scheduler.tick()
        self.assertEqual(worker.call_args.args[0], official["source_id"])

    def test_ithome_empty_date_is_retried_without_disabling_archive(self):
        self.clock = datetime(2026, 12, 18, 16, 1, tzinfo=timezone.utc)
        source = self.source
        source.update(source_id="ithome-tech-rss", name="IT之家", format="rss",
                      url="https://www.ithome.com/rss/", allowed_hosts=["www.ithome.com"],
                      poll_enabled=False)
        archive = dict(source, source_id="ithome-archive-today", format="ithome_archive",
                       url="https://www.ithome.com/list/", archive_day_offset=0,
                       capture_body=False, field_map={}, poll_enabled=True)
        self.config["sources"].append(archive)
        scheduler = self.open()
        missing = urllib.error.HTTPError(archive["url"], 404, "not published yet", None, None)
        html = b'<ul class="datel"></ul>'
        with patch("opsloop.scheduler.read_snapshot", side_effect=[missing, (html, None, None), (html, None, None)]):
            for _ in range(3):
                scheduler.tick()
                self.assertIsNone(scheduler.db.execute(
                    "SELECT blocked FROM dispatch_state WHERE source=?", (archive["source_id"],)
                ).fetchone()[0])
                self.clock += timedelta(minutes=10)
        self.assertEqual(scheduler.db.execute(
            "SELECT status,error FROM dispatch_jobs WHERE source=?", (archive["source_id"],)
        ).fetchone()[0], "failed")
        self.clock += timedelta(hours=8)
        valid = ('<ul class="datel"><li><a class="c" data-ot="2026-12-19T01:00:00+08:00">IT</a>'
                 '<a class="t" href="https://www.ithome.com/1/044/121.htm">Grok 4.8</a></li></ul>').encode()
        with patch("opsloop.scheduler.read_snapshot", return_value=(valid, None, None)):
            scheduler.tick()
        self.assertEqual(scheduler.db.execute("SELECT COUNT(*) FROM raw_signals WHERE title='Grok 4.8'").fetchone()[0], 1)

    def test_ithome_archive_fills_gaps_without_overwriting_rss_at_local_midnight(self):
        self.clock = datetime(2026, 12, 16, 16, 5, tzinfo=timezone.utc)
        source = self.source
        source.update(source_id="ithome-tech-rss", name="IT之家",
                      url="https://www.ithome.com/rss/", allowed_hosts=["www.ithome.com"],
                      article_hosts=["www.ithome.com", "ithome.com"], poll_enabled=False,
                      intelligence={"publisher_id": "ithome", "role": "media", "region": "domestic",
                                    "ai_only_ingestion": True})
        archive = dict(source, source_id="ithome-previous-day", format="ithome_archive",
                       url="https://www.ithome.com/list/", archive_day_offset=-1,
                       capture_body=False, field_map={})
        archive.pop("article_hosts")
        self.config["sources"].append(archive)
        scheduler = self.open()
        link = "https://www.ithome.com/1/042/670.htm"
        archived = "https://www.ithome.com/1/042/671.htm"
        feed = (f"<rss><channel><item><title>豆包官方消息</title><link>{link}</link>"
                "<description>RSS summary</description><pubDate>Wed, 16 Dec 2026 04:40:02 GMT</pubDate>"
                "</item></channel></rss>").encode()
        with scheduler.db:
            scheduler.collector._store_entries(source, parse_snapshot(feed, source))
        html = f"""
            <ul class="datel">
              <li><a class="c" data-ot="2026-12-16T12:40:02.0600000+08:00">IT</a>
                  <a class="t" href="{link}">豆包官方消息</a></li>
              <li><a class="c" data-ot="2026-12-16T12:41:03.0600000+08:00">IT</a>
                  <a class="t" href="{archived}">字节发布豆包世界模型</a></li>
              <li><a class="c" data-ot="2026-12-16T12:42:03+08:00">IT</a>
                  <a class="t" href="https://example.com/1/042/672.htm">豆包错误域名</a></li>
              <li><a class="c" data-ot="2026-12-16T12:43:03+08:00">IT</a>
                  <a class="t" href="https://www.ithome.com/1/042/673.htm">今日天气</a></li>
            </ul>""".encode()
        scheduler.enqueue(archive["source_id"], "targeted_check", "ithome-archive")
        with patch("opsloop.scheduler.read_snapshot", return_value=(html, None, None)) as fetch:
            scheduler.tick()
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(fetch.call_args.args[0]["url"], "https://www.ithome.com/list/2026-12-16.html")
        self.assertEqual(fetch.call_args.args[2], {})
        self.assertEqual([tuple(row) for row in scheduler.db.execute(
            "SELECT source_id,canonical_url,summary,source_published_at FROM raw_signals ORDER BY canonical_url")], [
                (source["source_id"], link, "RSS summary", "2026-12-16T04:40:02+00:00"),
                (source["source_id"], archived, "", "2026-12-16T04:41:03+00:00"),
        ])
        self.assertEqual(tuple(scheduler.db.execute(
            "SELECT source_id,scope FROM source_requests JOIN dispatch_requests ON request_id=source_requests.id"
        ).fetchone()), (archive["source_id"], "www.ithome.com"))

    def test_trial_reservations_remain_available_at_routine_limit_and_survive_restart(self):
        self.enable_trial()
        self.config["scheduler"].update(queue_age_seconds=1, project_request_limit=80, global_request_limit=80)
        other = dict(self.source, source_id="target")
        self.config["sources"].append(other)
        scheduler = self.open()
        with scheduler.db:
            scheduler.db.executemany("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                     [(scheduler.project, "previous", stamp(self.clock))] * 80)
        ordinary = scheduler.enqueue("target", "manual", "bulk")
        self.clock += timedelta(seconds=2)
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()) as fetch:
            scheduler.tick()
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(scheduler.db.execute("SELECT attempts FROM dispatch_jobs WHERE id=?",
                                                  (ordinary["job_id"],)).fetchone()[0], 0)
            targeted = scheduler.enqueue("target", "watch_event", "hotspot")
            self.assertEqual((targeted["status"], targeted["job_id"]), ("merged", ordinary["job_id"]))
            self.assertEqual(scheduler.enqueue("target", "watch_event", "hotspot")["status"], "duplicate")
            self.clock += timedelta(seconds=5)
            scheduler.tick()
            self.assertEqual(fetch.call_count, 2)
        restarted = self.open()
        self.assertEqual([(row["used"], row["limit"]) for row in restarted.lane_budgets(stamp(self.clock))],
                         [(80, 80), (1, 24), (1, 6)])
        self.assertEqual(restarted.request_budgets(stamp(self.clock))[0]["limit"], 110)

    def test_priority_and_hotspot_limits_do_not_borrow_from_other_lanes(self):
        self.enable_trial(priority_requests=1, hotspot_requests=1)
        self.config["sources"].append(dict(self.source, source_id="target", poll_enabled=False))
        scheduler = self.open()
        with scheduler.db:
            for lane in ("priority", "hotspot"):
                request = scheduler.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                               (scheduler.project, "previous", stamp(self.clock)))
                scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope,budget_lane) VALUES(?,?,?)",
                                     (request.lastrowid, "other.example", lane))
        scheduler.enqueue("target", "targeted_check", "manual-hot")
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()) as fetch:
            scheduler.tick()
            scheduler.tick()
            self.assertEqual(fetch.call_count, 0)
        budgets = scheduler.lane_budgets(stamp(self.clock))
        self.assertEqual([(b["used"], b["exhausted"]) for b in budgets], [(0, False), (1, True), (1, True)])

    def test_trial_failure_recovery_waits_a_day_and_uses_routine_budget(self):
        self.enable_trial()
        scheduler = self.open()
        with scheduler.db:
            scheduler.db.execute("""INSERT INTO source_health(project_id,source_id,last_checked_at,status,consecutive_failures)
              VALUES(?,?,?,'failed',3)""", (scheduler.project, self.source_id, stamp(self.clock)))
        scheduler.enqueue(self.source_id, "manual", "recovery-check")
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()) as fetch:
            scheduler.tick()
            self.assertEqual(fetch.call_count, 0)
            self.clock += timedelta(days=1)
            scheduler.tick()
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual([row["used"] for row in scheduler.lane_budgets(stamp(self.clock))], [1, 0, 0])

    def test_trial_review_requires_timeliness_and_coverage_and_persists_decision(self):
        self.enable_trial()
        self.config["scheduler"].update(project_request_limit=80, global_request_limit=80)
        scheduler = self.open()
        self.clock += timedelta(hours=72)
        with patch("opsloop.scheduler.coverage_snapshot", side_effect=[
            *[{"fresh": 10, "independent_publishers": 3}] * 3,
            *[{"fresh": 11, "independent_publishers": 4}] * 3,
        ]), patch.object(scheduler, "_priority_timeliness", return_value={self.source_id: {"due": 10, "on_time": 9}}):
            scheduler._review_if_due(stamp(self.clock))
        restarted = self.open()
        self.assertTrue(restarted._trial_review()["retain_extra"])
        self.assertEqual(restarted.request_budgets(stamp(self.clock))[0]["limit"], 110)

    def test_trial_with_no_coverage_improvement_reverts_to_80(self):
        self.enable_trial()
        self.config["scheduler"].update(project_request_limit=80, global_request_limit=80)
        scheduler = self.open()
        self.clock += timedelta(hours=72)
        scheduler._review_if_due(stamp(self.clock))
        restarted = self.open()
        self.assertFalse(restarted._trial_review()["retain_extra"])
        self.assertEqual(restarted.request_budgets(stamp(self.clock))[0]["limit"], 80)

    def test_budget_status_reports_effective_release_and_clears_alerts(self):
        self.config["scheduler"].update(project_request_limit=2, global_request_limit=2)
        scheduler = self.open()
        with scheduler.db:
            scheduler.db.executemany("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                     [(scheduler.project, self.source_id, stamp(self.clock - timedelta(seconds=age)))
                                      for age in (30, 20, 10)])
        status = scheduler.watch()
        for budget in status["scheduler"]["request_budgets"]:
            self.assertEqual((budget["used"], budget["limit"], budget["exhausted"]), (3, 2, True))
            self.assertEqual(budget["next_capacity_at"], stamp(self.clock + timedelta(days=1, seconds=-20)))
        self.assertIn("global_request_budget", [a["kind"] for a in status["scheduler"]["alerts"]])
        self.clock += timedelta(days=1, seconds=-15)
        status = scheduler.watch()
        self.assertFalse(any(b["exhausted"] for b in status["scheduler"]["request_budgets"]))
        self.assertNotIn("global_request_budget", [a["kind"] for a in status["scheduler"]["alerts"]])

    def test_missing_component_is_reported_by_monitor(self):
        from opsloop.components import ComponentError

        scheduler = self.open()
        with patch("opsloop.components.execute", side_effect=ComponentError("解析环境未就绪")):
            status = scheduler.watch()
        self.assertFalse(status["components"]["ready"])
        self.assertIn("component_unavailable", [a["kind"] for a in status["scheduler"]["alerts"]])

    def json_source(self):
        self.source.update(platform_id="publisher", format="json", items_path="response.articles",
                           capture_body=True, asset_hosts=["openai.com"],
                           credential={"type":"query","parameter":"api-key","file":"test-key"},
                           field_map={"id":["key"],"title":["name"],"url":["url"],
                                      "published_at":["time"],"source":["publication"],"summary":["intro"],
                                      "body":["text"],"media_urls":["images"]})
        credentials = self.path / "credentials"
        credentials.mkdir()
        secret = credentials / "test-key"
        secret.write_text("test-secret-not-real")
        secret.chmod(0o600)

    def test_media_json_request_and_content_versions_across_restart(self):
        self.json_source()
        scheduler = self.open()
        article = {"key":"release","name":"AI release","url":"https://openai.com/release",
                   "publication":"Example Desk","time":"2026-12-09T18:30:00-05:00","intro":"Summary",
                   "text":"<p>The original announcement.</p>",
                   "images":["https://openai.com/image.png#anchor","https://openai.com/image.png",
                             "https://unauthorized.example/image.png"]}
        response = {"response":{"articles":[article]}}
        def open_response(request, timeout):
            self.assertEqual(request.get_header("Accept"),"application/json")
            self.assertIn("api-key=test-secret-not-real", request.full_url)
            body = io.BytesIO(json.dumps(response).encode())
            body.headers = {"ETag": '"1"'}
            return body
        with patch("urllib.request.OpenerDirector.open", side_effect=open_response) as fetch:
            self.assertEqual(scheduler.tick()["results"][0]["inserted"],1)
            first = scheduler.collector.news(query="original")["items"][0]
            self.assertEqual(first["published_at"], "2026-12-09T23:30:00+00:00")
            self.assertEqual(first["source"],"Example Desk")
            self.assertEqual(first["body_status"],"body_available")
            self.assertEqual(first["media_urls"],["https://openai.com/image.png"])
            self.clock += timedelta(hours=2)
            scheduler = self.open()
            article["key"] = "reissued-id"
            self.assertEqual(scheduler.tick()["results"][0]["duplicates"],1)
            self.clock += timedelta(hours=2)
            article["text"] = "Corrected announcement"
            self.assertEqual(scheduler.tick()["results"][0]["updated"],1)
            self.assertEqual(fetch.call_count,3)
        self.assertEqual(scheduler.collector.news()["items"][0]["id"], first["id"])
        self.assertEqual(scheduler.collector.news()["items"][0]["content_version"],2)
        self.assertEqual([row[0] for row in scheduler.db.execute(
            "SELECT body FROM raw_signal_versions ORDER BY content_version")],
                         ["The original announcement.", "Corrected announcement"])

    def test_media_api_auth_failure_blocks_without_logging_credentials(self):
        self.json_source()
        scheduler = self.open()
        def reject(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 401, "test-secret-not-real", {}, io.BytesIO())
        with patch("urllib.request.OpenerDirector.open", side_effect=reject) as fetch:
            self.assertEqual(scheduler.tick()["results"][0]["status"],"fetch_failed")
            self.assertEqual(scheduler.enqueue(self.source_id,"manual","again")["status"],"blocked")
            self.assertEqual(fetch.call_count,1)
        status = json.dumps(scheduler.status())
        self.assertIn("authorization_blocked",status)
        self.assertNotIn("test-secret-not-real",status)

    def test_media_private_file_permissions_are_required(self):
        self.json_source()
        (self.path / "credentials" / "test-key").chmod(0o644)
        scheduler = self.open()
        with patch("urllib.request.OpenerDirector.open") as fetch:
            self.assertEqual(scheduler.tick()["results"][0]["status"],"fetch_failed")
            fetch.assert_not_called()
        self.assertIn("authorization_blocked",json.dumps(scheduler.status()))

    def test_douyin_account_snapshot_and_business_permission_error(self):
        self.json_source()
        self.source.update(platform_id="douyin", json_shape="douyin_videos", published_epoch="seconds",
                           url="https://open.douyin.com/video/list/?open_id=fixture&count=20",
                           allowed_hosts=["open.douyin.com"], article_hosts=["www.douyin.com"],
                           items_path="data.list", credential={"type":"douyin_access_token","file":"test-key"},
                           field_map={"id":["item_id"],"title":["title"],"url":["share_url"],
                                      "published_at":["create_time"]})
        scheduler = self.open()
        video = {"item_id":"id1","title":"创作者发布","share_url":"https://www.douyin.com/video/111",
                 "create_time":int((self.clock - timedelta(minutes=1)).timestamp())}
        responses = iter([{"data":{"error_code":0,"list":[video],"has_more":False}},
                          {"data":{"error_code":2190008,"description":"fixture-secret"}}])
        def open_response(request, timeout):
            self.assertEqual(request.get_header("Access-token"), "test-secret-not-real")
            self.assertNotIn("test-secret-not-real", request.full_url)
            body = io.BytesIO(json.dumps(next(responses)).encode())
            body.headers = {}
            return body
        with patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            self.assertEqual(scheduler.collector.news(platform_id="douyin")["items"][0]["published_at"],
                             "2026-12-09T23:59:00+00:00")
            self.clock += timedelta(hours=2)
            self.assertEqual(scheduler.tick()["results"][0]["status"], "fetch_failed")
        status = json.dumps(scheduler.status())
        self.assertIn("authorization_blocked", status)
        self.assertNotIn("fixture-secret", status)

    def test_linkedin_version_headers_and_public_posts_only(self):
        self.json_source()
        self.source.update(platform_id="linkedin", json_shape="linkedin_org_posts", published_epoch="milliseconds",
                           linkedin_version="202610", allowed_hosts=["api.linkedin.com"],
                           article_hosts=["www.linkedin.com"], items_path="elements",
                           url="https://api.linkedin.com/rest/posts?q=author&author=urn%3Ali%3Aorganization%3A123",
                           credential={"type":"bearer","file":"test-key"},
                           field_map={"id":["id"], "title":["commentary"], "url":["permalink"],
                                      "published_at":["publishedAt"]})
        scheduler = self.open()
        post = {"id":"urn:li:share:123456","commentary":"Hello", "visibility":"PUBLIC",
                "lifecycleState":"PUBLISHED", "distribution":{"feedDistribution":"MAIN_FEED"},
                "publishedAt":int((self.clock - timedelta(minutes=1)).timestamp() * 1000)}
        def open_response(request, timeout):
            self.assertEqual(request.get_header("Linkedin-version"), "202610")
            self.assertEqual(request.get_header("X-restli-protocol-version"), "2.0.0")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-secret-not-real")
            body = io.BytesIO(json.dumps({"elements":[post, dict(post, visibility="CONNECTIONS")]}).encode())
            body.headers = {}
            return body
        with patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
        item, = scheduler.collector.news(platform_id="linkedin")["items"]
        self.assertEqual(item["link"], "https://www.linkedin.com/feed/update/urn:li:share:123456/")
        self.assertEqual(item["published_at"], "2026-12-09T23:59:00+00:00")

    def test_kuaishou_business_rate_limit_uses_shared_cooldown(self):
        self.json_source()
        self.source.update(platform_id="kuaishou", json_shape="kuaishou_videos", published_epoch="milliseconds",
                           url="https://open.kuaishou.com/openapi/photo/list?app_id=fixture&count=20",
                           allowed_hosts=["open.kuaishou.com"], article_hosts=["www.kuaishou.com"],
                           items_path="video_list", article_url_prefix="https://www.kuaishou.com/short-video/",
                           credential={"type":"query","parameter":"access_token","file":"test-key"},
                           field_map={"id":["photo_id"],"title":["caption"],"url":["photo_id"],
                                      "published_at":["create_time"]})
        scheduler = self.open()
        video = {"photo_id":"abc","caption":"作品","pending":False,
                 "create_time":int((self.clock - timedelta(minutes=1)).timestamp() * 1000)}
        responses = iter([{"result":1,"video_list":[video, dict(video, photo_id="draft", pending=True)]},
                          {"result":10000302,"error_msg":"fixture-secret"}])
        def open_response(request, timeout):
            self.assertIn("access_token=test-secret-not-real", request.full_url)
            body = io.BytesIO(json.dumps(next(responses)).encode())
            body.headers = {}
            return body
        with patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            self.clock += timedelta(hours=2)
            self.assertEqual(scheduler.tick()["results"][0]["status"], "fetch_failed")
        item, = scheduler.collector.news(platform_id="kuaishou")["items"]
        self.assertEqual(item["link"], "https://www.kuaishou.com/short-video/abc")
        state = scheduler.status()["scheduler"]
        self.assertEqual(state["jobs"][0]["error"], "source_rate_limited")
        self.assertGreater(state["sources"][0]["cooldown"], stamp(self.clock))
        self.assertNotIn("fixture-secret", json.dumps(state))

    def test_platform_verification_requires_current_configuration_run(self):
        self.source["platform_id"] = "example"
        self.config["platform_scope"] = [{"platform_id":"example", "name":"Example"}]
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            self.assertEqual(scheduler.status()["platform_scope"][0]["state"], "verified")
            self.source["config_version"] += "-changed"
            self.clock += timedelta(hours=2)
            scheduler = self.open()
            self.assertEqual(scheduler.status()["platform_scope"][0]["state"], "enabled_unverified")
            self.assertEqual(scheduler.tick()["results"][0]["duplicates"], 1)
            self.assertEqual(scheduler.status()["platform_scope"][0]["state"], "verified")

    def test_wechat_publications_uses_read_post_and_keeps_article_dates_unknown(self):
        self.json_source()
        self.source.update(platform_id="wechat-official", json_shape="wechat_publications",
                           url="https://api.weixin.qq.com/cgi-bin/freepublish/batchget",
                           allowed_hosts=["api.weixin.qq.com"], article_hosts=["mp.weixin.qq.com"],
                           items_path="item", credential={"type":"query","parameter":"access_token","file":"test-key"},
                           field_map={"title":["title"], "url":["url"], "summary":["digest"], "body":["content"]})
        scheduler = self.open()
        first = {"title":"发布正文","url":"https://mp.weixin.qq.com/s/a","digest":"原始摘要",
                 "content":"<p>授权内容</p>", "is_deleted":False}
        second = dict(first, title="同一批次的第二篇", url="https://mp.weixin.qq.com/s/b")
        removed = dict(first, url="https://mp.weixin.qq.com/s/c", is_deleted=True)
        def open_response(request, timeout):
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Content-type"), "application/json")
            self.assertIn("access_token=test-secret-not-real", request.full_url)
            self.assertEqual(json.loads(request.data), {"offset":0,"count":20,"no_content":0})
            article = {"article_id":"group", "update_time":1796860800,
                       "content":{"news_item":[first,second,removed]}}
            body = io.BytesIO(json.dumps({"total_count":1,"item_count":1,"item":[article]}).encode())
            body.headers = {}
            return body
        with patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 2)
        posts = scheduler.collector.news(platform_id="wechat-official")["items"]
        self.assertEqual({post["link"] for post in posts},
                         {"https://mp.weixin.qq.com/s/a","https://mp.weixin.qq.com/s/b"})
        self.assertTrue(all(post["published_at"] is None and post["body"] == "授权内容" for post in posts))

    def test_bilibili_get_signature_and_original_public_draft_filter(self):
        self.json_source()
        name = self.path / "credentials/test-key"
        name.write_text(json.dumps({"client_id":"sample-id","app_secret":"sample-secret","access_token":"sample-token"}))
        self.source.update(platform_id="bilibili", json_shape="bilibili_archives", published_epoch="seconds",
                           url="https://member.bilibili.com/arcopen/fn/archive/viewlist?pn=1&ps=20&status=pubed",
                           allowed_hosts=["member.bilibili.com"], article_hosts=["www.bilibili.com"],
                           items_path="data.list", credential={"type":"bilibili_signed","file":"test-key"},
                           field_map={"id":["resource_id"],"title":["title"],"url":["video_info.share_url"],
                                      "published_at":["ptime"],"summary":["desc"]})
        scheduler = self.open()
        video = {"resource_id":"BV-fixture","title":"原创视频","desc":"视频说明",
                 "addit_info":{"state":0},"copyright":1,
                 "video_info":{"share_url":"https://www.bilibili.com/video/BV-fixture"},
                 "ptime":int((self.clock - timedelta(minutes=1)).timestamp())}
        def open_response(request, timeout):
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.data, None)
            self.assertEqual(request.get_header("Access-token"), "sample-token")
            self.assertEqual(request.get_header("X-bili-content-md5"), "d41d8cd98f00b204e9800998ecf8427e")
            self.assertEqual(request.get_header("Authorization"),
                             "9c11220e1c2a1e0e585060bfde06b86b1914a3facc451ca0e6f4d23d08e69dd3")
            self.assertNotIn("sample-secret", repr(request.headers))
            items = [video, dict(video, addit_info={"state":-30}), dict(video, copyright=2)]
            body = io.BytesIO(json.dumps({"code":0,"data":{"list":items}}).encode())
            body.headers = {}
            return body
        with patch("opsloop.collector.time.time", return_value=1796860800), \
                patch("opsloop.collector.uuid.uuid4", return_value=UUID(int=1)), \
                patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
        post, = scheduler.collector.news(platform_id="bilibili")["items"]
        self.assertEqual(post["published_at"], "2026-12-09T23:59:00+00:00")

    def test_weibo_reads_own_posts_and_handles_http_business_rate_limit(self):
        self.json_source()
        self.source.update(platform_id="weibo", json_shape="weibo_timeline",
                           url="https://api.weibo.com/2/statuses/user_timeline.json?uid=42&feature=1&count=5",
                           allowed_hosts=["api.weibo.com"], article_hosts=["weibo.com"], items_path="statuses",
                           credential={"type":"query","parameter":"access_token","file":"test-key"},
                           field_map={"id":["post_id"],"title":["text"],"url":["permalink"],
                                      "published_at":["created_at"],"source":["user.screen_name"]})
        scheduler = self.open()
        post = {"id":123,"text":"账号原帖","user":{"id":42,"screen_name":"示例"},
                "created_at":"Thu Dec 10 07:59:00 +0800 2026"}
        body = io.BytesIO(json.dumps({"statuses":[post, dict(post, retweeted_status={})]}).encode())
        body.headers = {}
        def open_response(request, timeout):
            self.assertIn("access_token=test-secret-not-real", request.full_url)
            if self.clock.hour:
                raise urllib.error.HTTPError(request.full_url, 403, "fixture",
                                             {}, io.BytesIO(b'{"error_code":10023,"error":"private-message"}'))
            return body
        with patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            self.clock += timedelta(hours=2)
            self.assertEqual(scheduler.tick()["results"][0]["status"], "fetch_failed")
        item, = scheduler.collector.news(platform_id="weibo")["items"]
        self.assertEqual((item["source"],item["link"]), ("示例","https://weibo.com/detail/123"))
        status = json.dumps(scheduler.status()["scheduler"])
        self.assertIn("source_rate_limited", status)
        self.assertNotIn("private-message", status)

    def test_zhihu_search_uses_timestamp_header_and_keeps_source_attribution(self):
        self.json_source()
        self.source.update(platform_id="zhihu", json_shape="zhihu_search",
                           url="https://developer.zhihu.com/api/v1/content/zhihu_search?Query=AI&Count=10",
                           allowed_hosts=["developer.zhihu.com"], article_hosts=["zhuanlan.zhihu.com"],
                           items_path="Data.Items", credential={"type":"bearer","file":"test-key"},
                           field_map={"id":["qualified_id"],"title":["Title"],"url":["Url"],
                                      "source":["AuthorName"],"summary":["ContentText"]})
        scheduler = self.open()
        url = "https://zhuanlan.zhihu.com/p/123?utm_medium=openapi_platform"
        item = {"Title":"测试文章","ContentType":"Article","ContentID":"123","AuthorName":"示例作者",
                "Url":url,"ContentText":"摘要","EditTime":1796860800}
        def open_response(request, timeout):
            self.assertEqual(request.get_header("X-request-timestamp"), "1796860800")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-secret-not-real")
            body = io.BytesIO(json.dumps({"Code":0,"Data":{"Items":[item],"HasMore":False}}).encode())
            body.headers = {}
            return body
        with patch("opsloop.scheduler.time.time", return_value=1796860800), \
                patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
        post, = scheduler.collector.news(platform_id="zhihu")["items"]
        self.assertEqual((post["source_object_id"],post["source"],post["link"]),
                         ("Article:123","示例作者",url))
        self.assertIsNone(post["published_at"])

    def test_authorized_delivery_uses_persistent_queue_with_no_network_or_duplicate_records(self):
        self.source.update(platform_id="xiaohongshu", format="json", json_shape="authorized_delivery",
                           delivery_supplier="Fixture Publisher", poll_enabled=False, trusted_local_push=True,
                           url="https://www.xiaohongshu.com/", allowed_hosts=["www.xiaohongshu.com"],
                           article_hosts=["www.xiaohongshu.com"], items_path="items",
                           field_map={"id":["id"],"title":["title"],"url":["url"],"source":["source"]})
        self.config["platform_scope"] = [{"platform_id":"xiaohongshu","name":"小红书"}]
        link = "https://www.xiaohongshu.com/explore/0123456789abcdef01234567"
        payload = {"schema_version":1,"platform_id":"xiaohongshu","supplier":"Fixture Publisher",
                   "delivery_id":"batch-1","items":[{"title":"样例笔记","source":"样例作者",
                   "url":link+"?access_token=fixture-ignored"}]}
        file = self.path / "input.json"
        file.write_text(json.dumps(payload))
        scheduler = self.open()
        self.assertEqual(scheduler.enqueue(self.source_id,"manual","test")["reason"], "delivery_file_required")
        with patch("opsloop.scheduler.read_snapshot") as fetch:
            self.assertEqual(scheduler.tick()["results"], [])
            job = scheduler.notify(self.source_id, "batch-1", file=file)
            self.assertEqual(job["status"], "queued")
            self.assertEqual(scheduler.notify(self.source_id,"batch-1",file=file)["status"], "duplicate")
            scheduler = self.open()
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            payload["delivery_id"] = "batch-2"
            payload["items"][0]["url"] = link
            file.write_text(json.dumps(payload))
            scheduler.notify(self.source_id, "batch-2", file=file)
            self.assertEqual(scheduler.tick()["results"][0]["duplicates"], 1)
            self.assertEqual(scheduler.collector.status()["raw_signal_count"], 1)
            fetch.assert_not_called()
        platform, = scheduler.status()["platform_scope"]
        self.assertEqual(platform["state"], "delivery_received")
        self.assertEqual(platform["verified_sources"], [])
        self.assertEqual(platform["delivery_sources"], [self.source_id])
        item, = scheduler.collector.news(platform_id="xiaohongshu")["items"]
        self.assertEqual(item["link"], link)
        self.assertEqual(item["source_object_id"], "0123456789abcdef01234567")

    def test_authorized_delivery_rejects_bad_envelope_wrong_host_and_disabled_source(self):
        self.source.update(platform_id="wechat-channels", format="json", json_shape="authorized_delivery",
                           delivery_supplier="Fixture Publisher", poll_enabled=False, trusted_local_push=True,
                           url="https://weixin.qq.com/", allowed_hosts=["weixin.qq.com"],
                           article_hosts=["weixin.qq.com"], items_path="items",
                           field_map={"id":["id"],"title":["title"],"url":["url"],"source":["source"]})
        scheduler = self.open()
        file = self.path / "input.json"
        item = {"title":"测试视频","source":"发布方","url":"https://weixin.qq.com/sph/A123456"}
        payload = {"schema_version":1,"platform_id":"wechat-channels","supplier":"Fixture Publisher",
                   "delivery_id":"batch","items":[item]}
        for changes in ({"supplier":"Another publisher"}, {"delivery_id":"different"},
                        {"items":[dict(item,url="https://mp.weixin.qq.com/s/wrong-platform")]},
                        {"items":[dict(item,url="https://weixin.qq.com/")]},
                        {"items":[dict(item,published_at="2026-12-10T08:00:00")]}):
            file.write_text(json.dumps(dict(payload, **changes)))
            with self.assertRaises(CollectionError):
                scheduler.notify(self.source_id, "batch", file=file)
        self.assertEqual(scheduler.tick()["results"], [])
        self.source["enabled"] = False
        self.source["config_version"] += "-inactive"
        scheduler = self.open()
        missing = self.path / "unreadable.json"
        task = scheduler.notify(self.source_id, "batch", file=missing)
        self.assertEqual(task["reason"], "project_or_source_inactive")

    def test_publisher_catalogue_stores_date_and_evidence_without_claiming_direct_access(self):
        address = "https://sc.news.cn/topic/gssc/gssc86.htm"
        self.source.update(platform_id="xiaohongshu", format="publisher_catalogue", url=address,
                           catalogue_publisher="新华社小红书", allowed_hosts=["sc.news.cn"],
                           article_hosts=["www.xiaohongshu.com"])
        self.config["platform_scope"] = [{"platform_id":"xiaohongshu","name":"小红书"}]
        scheduler = self.open()
        link = "https://www.xiaohongshu.com/explore/0123456789abcdef01234567"
        def card(host_link, publisher, title):
            return f"""<div class="scpd_more unload">
                <div class="title scpd_fxum"><a href="{host_link}">{title}</a></div>
                <div class="from scpd_fxum">{publisher}</div>
                <div class="time scpd_fxum">2026-12-05</div></div>"""
        html = ("<html>" + card(link+"?xsec_token=fixture-token", "新华社小红书", "作品 &amp; 标题") +
                card(link.replace("67","ab"), "外部发布者", "第三方作品") +
                card("https://www.xiaohongshu.com/user/profile/test","新华社小红书","个人主页") + "</html>")
        def open_response(request, timeout):
            self.assertEqual(request.full_url, address)
            self.assertEqual(request.get_header("Accept"), "text/html")
            body = io.BytesIO(html.encode())
            body.headers = {}
            return body
        with patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            self.clock += timedelta(hours=2)
            self.assertEqual(scheduler.tick()["results"][0]["duplicates"], 1)
        item, = scheduler.collector.news(platform_id="xiaohongshu")["items"]
        self.assertEqual(item["title"], "作品 & 标题")
        self.assertEqual(item["link"], link)
        self.assertEqual(item["evidence_url"], address)
        self.assertEqual(item["published_date"], "2026-12-05")
        self.assertIsNone(item["published_at"])
        self.assertIsNone(item["body"])
        state, = scheduler.status()["platform_scope"]
        self.assertEqual(state["state"], "catalogue_verified")
        self.assertEqual(state["catalogue_sources"], [self.source_id])
        self.assertEqual(state["verified_sources"], [])

    def test_publisher_reference_reads_cited_post_only_when_present_in_the_publisher_document(self):
        document = "https://raw.githubusercontent.com/example/project/main/README.md"
        post = "https://x.com/OpenBMB/status/2008916790399701335"
        self.source.update(platform_id="x", format="publisher_links", url=document,
                           allowed_hosts=["raw.githubusercontent.com"], article_hosts=["x.com"],
                           reference_items=[{"url":post,"title":"示例项目发布帖","source":"项目维护者"}])
        self.config["platform_scope"] = [{"platform_id":"x","name":"X"}]
        scheduler = self.open()
        replies = iter([f"[发布帖]({post}?tracking=example)", f"<script>var url='{post}'</script>"])
        def open_response(request, timeout):
            self.assertEqual(request.full_url, document)
            self.assertIn("text/markdown", request.get_header("Accept"))
            response = io.BytesIO(next(replies).encode())
            response.headers = {}
            return response
        with patch("urllib.request.OpenerDirector.open", side_effect=open_response) as fetch:
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            post_item, = scheduler.collector.news(platform_id="x")["items"]
            self.assertEqual((post_item["link"],post_item["evidence_url"]), (post,document))
            self.assertEqual(scheduler.status()["platform_scope"][0]["state"], "catalogue_verified")
            self.clock += timedelta(hours=2)
            self.assertEqual(scheduler.tick()["results"][0]["status"], "fetch_failed")
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual(scheduler.collector.status()["raw_signal_count"], 1)
        self.assertFalse(scheduler.status()["platform_scope"][0]["verified_sources"])

    def test_xinhua_index_fetches_each_edition_once_and_routes_platform_records(self):
        host = "https://sc.news.cn/topic/gssc/"
        index = host + "scyw.htm"
        first, second, third = (host + f"gssc{n}.htm" for n in (86, 87, 88))
        xhs = "https://www.xiaohongshu.com/explore/0123456789abcdef01234567"
        weibo = "https://weibo.com/1699432410/5348896914017236"
        self.source.update(platform_id="xiaohongshu", format="publisher_catalogue", url=first,
                           allowed_hosts=["sc.news.cn"], article_hosts=["www.xiaohongshu.com"],
                           catalogue_publisher="新华社小红书", poll_enabled=False)
        weibo_source = dict(self.source, source_id="weibo-xinhua", platform_id="weibo", url=first,
                            article_hosts=["weibo.com"], catalogue_publisher="新华社")
        discovery = dict(self.source, source_id="xinhua-index", format="xinhua_index", url=index,
                         poll_enabled=True, catalogue_limit=2, max_requests_per_day=6,
                         catalogue_targets=[self.source_id,"weibo-xinhua"])
        discovery.pop("platform_id")
        self.config["sources"].extend([weibo_source, discovery])
        self.config["platform_scope"] = [{"platform_id":"xiaohongshu"},{"platform_id":"weibo"}]
        scheduler = self.open()
        requested = []

        def card(url, title, publisher):
            return (f'<div class="title scpd_fxum"><a href="{url}">{title}</a></div>'
                    f'<div class="from scpd_fxum">{publisher}</div><div class="time scpd_fxum">2026-12-05</div>')

        initial = card(xhs, "笔记", "新华社小红书") + card(weibo, "微博帖", "新华社")
        changed = card(xhs, "笔记", "新华社小红书") + card(weibo + "8", "新微博帖", "新华社")
        indexes = iter([(first,second),(first,second),(third,first)])

        def open_response(request, timeout):
            url = request.full_url
            requested.append(url)
            if url == index:
                html = ''.join(f'<a href="{edition}">目录</a>' for edition in next(indexes))
                html += '<a href="https://outside.example/gssc99.htm">外部链接</a>'
            elif url == second:
                raise urllib.error.HTTPError(url,404,"未发布",{},None)
            else:
                html = {first:initial,third:changed}[url]
            response = io.BytesIO(html.encode())
            response.headers = {"ETag": '"index"'} if url == index else {}
            return response

        def tick_edition():
            self.clock += timedelta(seconds=15)
            return scheduler.tick()["results"][0]

        with patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["editions_queued"], 2)
            first_attempt = tick_edition()
            if first_attempt["status"] == "fetch_failed":
                received = tick_edition()
            else:
                received = first_attempt
                self.assertEqual(tick_edition()["status"], "fetch_failed")
            self.assertEqual(received["inserted"], 2)
            self.clock += timedelta(hours=24)
            self.assertEqual(scheduler.tick()["results"][0]["editions_queued"], 0)
            self.clock += timedelta(hours=24)
            self.assertEqual(scheduler.tick()["results"][0]["editions_queued"], 1)
            result = tick_edition()
            self.assertEqual((result["inserted"], result["updated"]), (1, 1))
        self.assertEqual(requested.count(index), 3)
        self.assertEqual([requested.count(url) for url in (first,second,third)], [1,1,1])
        self.assertEqual({row["state"] for row in scheduler.status()["platform_scope"]}, {"catalogue_verified"})
        latest, = scheduler.collector.news(platform_id="xiaohongshu")["items"]
        self.assertEqual((latest["link"], latest["evidence_url"]), (xhs,third))

    def test_github_publisher_reference_requires_the_expected_root_post_author(self):
        document = "https://github.com/publisher/project/issues/37"
        post = "https://zhuanlan.zhihu.com/p/2089435870394839550"
        self.source.update(platform_id="zhihu", format="publisher_links", url=document,
                           allowed_hosts=["github.com"], article_hosts=["zhuanlan.zhihu.com"],
                           github_issue_author="publisher",
                           reference_items=[{"url":post,"title":"作品题名","source":"publisher"}])
        self.open()
        issue = {"@type": "DiscussionForumPosting", "url": document,
                 "author": {"url": "https://github.com/publisher"}, "articleBody": f"[原文]({post})"}

        def snapshot(issue):
            return (f'<script type="application/ld+json">{json.dumps(issue)}</script>'
                    f'<section class="comments"><a href="{post}">留言里的链接</a></section>').encode()

        item, = parse_snapshot(snapshot(issue), self.source)
        self.assertEqual((item["canonical_url"], item["evidence_url"]), (post, document))
        for changed in (
            dict(issue, articleBody="原帖没有链接", comment=[{"url":post}]),
            dict(issue, author={"url":"https://github.com/another-publisher"}),
            dict(issue, url=document + "0"),
        ):
            with self.assertRaises(CollectionError):
                parse_snapshot(snapshot(changed), self.source)

    def test_publisher_markdown_picks_up_new_works_and_deduplicates_previous_ones(self):
        document = "https://raw.githubusercontent.com/publisher/project/main/README.md"
        self.source.update(platform_id="bilibili", format="publisher_links", url=document,
                           allowed_hosts=["raw.githubusercontent.com"], article_hosts=["www.bilibili.com"],
                           markdown_index={"layout":"recorded_videos", "heading":"## 作品",
                                           "publisher":"作者", "limit":5})
        self.config["platform_scope"] = [{"platform_id":"bilibili", "name":"B站"}]
        scheduler = self.open()

        def row(day, title, video):
            return f"| {day} | {title} | — | — | [视频](https://www.bilibili.com/video/{video}) |"

        original = row("12/01/26", "原有作品", "BV1Example01")
        new = row("12/10/26", "新增作品", "BV1Example02")
        ignored = row("12/10/26", "文档示例", "BV1Ignored")
        drafts = f"\n<!--\n{ignored}\n-->\n```md\n{ignored}\n```\n## 其他\n{ignored}"
        replies = iter(["## 作品\n" + original + drafts, "## 作品\n" + new + "\n" + original + drafts])

        def open_response(request, timeout):
            self.assertEqual(request.full_url, document)
            body = io.BytesIO(next(replies).encode())
            body.headers = {"ETag": '"publisher-index"'}
            return body

        with patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            self.clock += timedelta(hours=2)
            result = scheduler.tick()["results"][0]
            self.assertEqual((result["inserted"], result["duplicates"]), (1, 1))
        records = scheduler.collector.news(platform_id="bilibili")["items"]
        self.assertEqual({row["title"]:row["published_date"] for row in records},
                         {"原有作品":"2026-12-01", "新增作品":"2026-12-10"})
        self.assertTrue(all(row["published_at"] is None and row["evidence_url"] == document for row in records))
        self.assertEqual(scheduler.status()["platform_scope"][0]["state"], "catalogue_verified")

    def test_ai_era_index_discovers_new_linkedin_editions_with_publisher_evidence(self):
        document = "https://www.greenpulse-talent.com/read-ai-era"
        self.source.update(platform_id="linkedin", format="publisher_links", url=document,
                           allowed_hosts=["www.greenpulse-talent.com"], article_hosts=["www.linkedin.com"],
                           ai_era_limit=2)
        self.config["platform_scope"] = [{"platform_id":"linkedin", "name":"LinkedIn"}]
        scheduler = self.open()

        def issue(slug, title, day, author="Alyssa Christensen", original=None):
            url = f"https://www.linkedin.com/pulse/{slug}"
            return (f'<article class="gp-nr-entry" data-edition="{url}">'
                    '<header class="gp-nr-entry-header">'
                    f'<h2 class="gp-nr-entry-title">{title}</h2>'
                    f'<div><time datetime="{day}"></time><span>By {author}</span></div>'
                    f'<a class="gp-nr-original" href="{original or url}/?trk=archive">Original</a>'
                    '</header><div class="gp-nr-body">Article body</div></article>')

        old = issue("previous-edition", "Earlier &amp; verified", "2026-12-04")
        new = issue("new-edition", "Latest edition", "2026-12-10")
        outside_limit = issue("older-edition", "Before the window", "2026-12-01")
        ignored = (issue("third-party", "Different byline", "2026-12-10", "Other author")
                   + issue("inconsistent", "Conflicting URLs", "2026-12-10", original="https://www.linkedin.com/pulse/other")
                   + issue("bad-date", "Missing date", "2026-12-32"))
        replies = [(old.encode(), '"v1"', None), ((outside_limit + new + ignored + old).encode(), '"v2"', None)]
        with patch("opsloop.scheduler.read_snapshot", side_effect=replies) as fetch:
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            self.clock += timedelta(hours=2)
            result = scheduler.tick()["results"][0]
            self.assertEqual((result["inserted"], result["duplicates"]), (1, 1))
            self.assertEqual(fetch.call_args.args[2], {"If-None-Match": '"v1"'})
        records = scheduler.collector.news(platform_id="linkedin")["items"]
        self.assertEqual({row["title"]:row["published_date"] for row in records},
                         {"Earlier & verified":"2026-12-04", "Latest edition":"2026-12-10"})
        self.assertTrue(all(row["published_at"] is None and row["body"] is None
                            and row["evidence_url"] == document and row["media_urls"] == [] for row in records))
        self.assertEqual(scheduler.status()["platform_scope"][0]["state"], "catalogue_verified")

    def test_public_browser_headlines_keep_missing_fields_and_pause_on_invalid_page(self):
        self.source.update(name="今日头条公开要闻目录", platform_id="toutiao", format="browser_headlines", url="https://www.toutiao.com/",
                           allowed_hosts=["www.toutiao.com"], article_hosts=["www.toutiao.com"],
                           refresh_interval_seconds=86400, max_requests_per_day=2)
        self.config["platform_scope"] = [{"platform_id":"toutiao", "name":"今日头条"}]
        scheduler = self.open()
        payload = json.dumps({"schema_version":1,"page_url":self.source["url"],"items":[
            {"title":"Public headline","url":"https://www.toutiao.com/article/12345?from=home"},
            {"title":"Public headline","url":"https://www.toutiao.com/article/12345"},
        ]}).encode()
        with patch("opsloop.browser_headlines.read_headlines", return_value=(payload,None,None)) as reader:
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            self.assertEqual(scheduler.status()["platform_scope"][0]["state"], "headlines_verified")
            self.clock += timedelta(days=1)
            self.assertEqual(scheduler.tick()["results"][0]["duplicates"], 1)
            reader.side_effect = CollectionError("公开页面读取暂停")
            self.clock += timedelta(days=1)
            scheduler.tick()
            self.assertEqual(reader.call_count, 3)
            self.clock += timedelta(days=1)
            scheduler.tick()
            self.assertEqual(reader.call_count, 3)
        record, = scheduler.collector.news(platform_id="toutiao")["items"]
        self.assertIsNone(record["published_at"])
        self.assertIsNone(record["body"])
        self.assertEqual(record["source"], self.source["name"])
        self.assertIsNone(scheduler.db.execute("SELECT publisher FROM raw_signals").fetchone()[0])
        self.assertEqual(record["summary"], "")
        self.assertEqual(record["evidence_url"], self.source["url"])
        self.assertTrue(scheduler.status()["scheduler"]["sources"][0]["blocked"])
        for changed in ({"page_url":"https://example.org/","items":[]},
                        {"page_url":self.source["url"],"items":[{"title":"Wrong site","url":"https://example.org/article/1"}]}):
            with self.assertRaises(CollectionError):
                parse_snapshot(json.dumps(dict(schema_version=1, **changed)).encode(), self.source)

    def test_douyin_profile_discovery_dedupe_and_missing_timestamp(self):
        profile = "https://www.douyin.com/user/MS4wLjABAAAApublictest12345"
        self.source.update(platform_id="douyin", format="browser_profile", url=profile,
                           allowed_hosts=["www.douyin.com"], article_hosts=["www.douyin.com"],
                           request_scope="ego-browser-public-collector", browser_limit=5,
                           max_requests_per_day=8, refresh_interval_seconds=43200)
        self.config["platform_scope"] = [{"platform_id":"douyin", "name":"抖音"}]
        scheduler = self.open()
        item = {"url":"https://www.douyin.com/video/12345?from=profile", "title":"AI 硬件实践",
                "summary":"作者公开说明 <b>AI 电路板</b>", "source":"示例作者"}
        payload = json.dumps({"schema_version":1,"platform_id":"douyin","page_url":profile,
                              "items":[item, dict(item, url="https://www.douyin.com/video/12345")]}).encode()
        with patch("opsloop.browser_headlines.read_profile", return_value=(payload,None,None)) as reader:
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            status = scheduler.status()
            self.assertEqual(status["platform_scope"][0]["state"], "verified")
            self.assertEqual(status["source_catalog"][0]["request_unit"], "page_navigation")
            self.clock += timedelta(hours=12)
            repeated = scheduler.tick()["results"][0]
            self.assertEqual(repeated.get("duplicates"), 1, repeated)
            reader.side_effect = CollectionError("公开账号读取暂停")
            self.clock += timedelta(hours=12)
            scheduler.tick()
            self.clock += timedelta(hours=12)
            scheduler.tick()
            self.assertEqual(reader.call_count, 3)
        row, = scheduler.collector.news(platform_id="douyin")["items"]
        self.assertEqual(row["source"], "示例作者")
        self.assertEqual(row["summary"], "作者公开说明 AI 电路板")
        self.assertEqual(row["evidence_url"], profile)
        self.assertIsNone(row["published_at"])
        self.assertIsNone(row["body"])
        for change in ({"platform_id":"kuaishou"}, {"page_url":"https://example.org/"},
                       {"items":[dict(item, url="https://www.douyin.com/user/self")]},
                       {"items":[dict(item, published_at="昨天")]}, {"items":[dict(item, source="")]},
                       {"items":[item] * 6}):
            with self.assertRaises(CollectionError):
                parse_snapshot(json.dumps(dict(json.loads(payload), **change)).encode(), self.source)
        for field, value in (("url", "https://www.douyin.com/user/self"), ("browser_limit", True),
                             ("capture_body", True), ("request_scope", "different")):
            original = self.source.copy()
            self.source[field] = value
            with self.assertRaises(CollectionError):
                self.open()
            self.source.clear()
            self.source.update(original)

    def test_disabled_kuaishou_source_rejects_new_collection_jobs(self):
        self.source.update(platform_id="kuaishou", enabled=False)
        self.config["platform_scope"] = []
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot") as reader:
            self.assertEqual(scheduler.tick()["results"], [])
            result = scheduler.enqueue(self.source_id, "manual-removed-platform", "快手已移除")
            self.assertNotEqual(result["status"], "queued")
            reader.assert_not_called()

    def test_bilibili_public_uploads_keep_full_dates_without_fabricating_summaries(self):
        profile = "https://space.bilibili.com/1567748478/upload/video"
        self.source.update(platform_id="bilibili", format="browser_profile", url=profile,
                           allowed_hosts=["space.bilibili.com"], article_hosts=["www.bilibili.com"],
                           request_scope="ego-browser-public-collector", browser_limit=5,
                           refresh_interval_seconds=86400, max_requests_per_day=2)
        self.config["platform_scope"] = [{"platform_id":"bilibili", "name":"B站"}]
        item = {"title":"公开 AI 视频", "url":"https://www.bilibili.com/video/BV1Example123",
                "source":"公开作者", "summary":"", "published_date":"2025-07-23"}
        payload = {"schema_version":1,"platform_id":"bilibili","page_url":profile,
                   "items":[item, dict(item, title="缺少完整日期", url="https://www.bilibili.com/video/BV2Example123",
                                       published_date=None)]}
        scheduler = self.open()
        with patch("opsloop.browser_headlines.read_profile", return_value=(json.dumps(payload).encode(),None,None)):
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 2)
            self.clock += timedelta(days=1)
            self.assertEqual(scheduler.tick()["results"][0]["duplicates"], 2)
        rows = scheduler.collector.news(platform_id="bilibili")["items"]
        self.assertEqual({row["published_date"] for row in rows}, {"2025-07-23", None})
        self.assertTrue(all(row["summary"] == "" and row["published_at"] is None
                            and row["body"] is None and row["evidence_url"] == profile for row in rows))
        self.assertEqual(scheduler.status()["platform_scope"][0]["state"], "verified")
        for item_change in ({"published_date":"11月6日"}, {"published_date":"2026-02-30"},
                            {"url":"https://www.bilibili.com/read/cv123"}):
            with self.assertRaises(CollectionError):
                parse_snapshot(json.dumps(dict(payload, items=[dict(item, **item_change)])).encode(), self.source)

    def test_first_scheduled_baseline_merges_into_pending_manual_live_job(self):
        scheduler = self.open()
        manual = scheduler.enqueue(self.source_id, "manual", "first-manual")
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()) as reader:
            result = scheduler.tick()
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["results"][0]["job_id"], manual["job_id"])
        self.assertEqual(result["results"][0]["inserted"], 1)
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(scheduler.db.execute("SELECT COUNT(*) FROM dispatch_jobs").fetchone()[0], 1)

    def test_periodic_incremental_304_and_idle_ticks(self):
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", side_effect=[self.snapshot(), (None,None,None)]) as fetch:
            self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
            self.clock += timedelta(seconds=30)
            self.assertEqual(scheduler.tick()["results"], [])
            self.clock += timedelta(seconds=7170)
            result = scheduler.tick()["results"][0]
            self.assertTrue(result["not_modified"])
            self.assertEqual(fetch.call_args.args[2], {"If-None-Match": '"v1"'})
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual(scheduler.collector.status()["raw_signal_count"], 1)

    def test_signal_burst_and_complete_push(self):
        self.source.update(trusted_local_push=True, poll_enabled=False)
        scheduler = self.open()
        first = scheduler.notify(self.source_id,"a")
        self.assertEqual(scheduler.notify(self.source_id,"a")["status"],"duplicate")
        self.assertEqual(scheduler.notify(self.source_id,"b")["job_id"],first["job_id"])
        with patch("opsloop.scheduler.read_snapshot",return_value=self.snapshot()) as fetch:
            self.assertEqual(scheduler.tick()["results"],[])
            self.clock += timedelta(seconds=60)
            self.assertEqual(scheduler.tick()["results"][0]["inserted"],1)
            body = self.path / "push.xml"
            body.write_bytes(self.snapshot(count=2)[0])
            scheduler.notify(self.source_id,"c",file=body)
            self.assertEqual(scheduler.tick()["results"][0]["inserted"],1)
            self.assertEqual(fetch.call_count,1)

    def test_batch_persisted_across_restart_without_refetch(self):
        self.config["settings"]["max_items_per_source"] = 1
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot",return_value=self.snapshot(count=3)) as fetch:
            self.assertEqual(scheduler.tick()["results"][0]["remaining"],2)
            self.clock += timedelta(seconds=15)
            scheduler = self.open()
            self.assertEqual(scheduler.tick()["results"][0]["remaining"],1)
            self.clock += timedelta(seconds=15)
            self.assertEqual(scheduler.tick()["results"][0]["inserted"],3)
            self.assertEqual(fetch.call_count,1)
        self.assertEqual(scheduler.db.execute("SELECT count(*) FROM collection_events").fetchone()[0],3)

    def test_429_cooldown_delays_manual_request_and_recovers(self):
        scheduler = self.open()
        error = urllib.error.HTTPError(self.source["url"],429,"Slow down",{"Retry-After":"300"},io.BytesIO())
        with patch("opsloop.scheduler.read_snapshot",side_effect=[error,self.snapshot()]) as fetch:
            scheduler.tick()
            self.clock += timedelta(seconds=30)
            self.assertEqual(scheduler.enqueue(self.source_id,"manual","request:1")["status"],"merged")
            self.assertEqual(scheduler.tick()["results"],[])
            self.clock += timedelta(seconds=270)
            self.assertEqual(scheduler.tick()["results"][0]["attempts"],2)
            self.assertEqual(fetch.call_count,2)

    def test_rolling_budget_reserves_last_request_for_change_and_persists(self):
        self.config["settings"]["max_requests_per_day"] = 2
        self.config["scheduler"]["reserved_requests"] = 1
        self.source.update(trusted_local_push=True,poll_enabled=False)
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot",return_value=self.snapshot()) as fetch:
            scheduler.enqueue(self.source_id,"manual","manual:a")
            scheduler.tick()
            self.clock += timedelta(hours=1)
            scheduler.enqueue(self.source_id,"manual","manual:b")
            scheduler.tick()
            self.assertEqual(fetch.call_count,1)
            scheduler.notify(self.source_id,"changed")
            self.clock += timedelta(seconds=60)
            scheduler.tick()
            self.assertEqual(fetch.call_count,2)
            scheduler = self.open()
            self.assertEqual(scheduler.db.execute("SELECT COUNT(*) FROM source_requests").fetchone()[0],2)
            self.clock += timedelta(hours=23)
            scheduler.enqueue(self.source_id,"manual","manual:c")
            scheduler.tick()
            self.assertEqual(fetch.call_count,2)
            self.clock += timedelta(minutes=61)
            scheduler.tick()
            self.assertEqual(fetch.call_count,3)

    def test_recovery_uses_reserved_budget_and_still_obeys_total_limit(self):
        self.config["settings"]["max_requests_per_day"] = 2
        self.config["scheduler"]["reserved_requests"] = 1
        self.source.update(poll_enabled=False)
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()) as fetch:
            scheduler.enqueue(self.source_id, "manual", "first")
            scheduler.tick()
            self.clock += timedelta(minutes=1)
            waiting = scheduler.enqueue(self.source_id, "manual", "second")
            scheduler.tick()
            self.assertEqual(fetch.call_count, 1)
            recovery = scheduler.enqueue(self.source_id, "recovery", "retry:second")
            self.assertEqual(recovery["job_id"], waiting["job_id"])
            scheduler.tick()
            self.assertEqual(fetch.call_count, 2)
            self.clock += timedelta(minutes=1)
            scheduler.enqueue(self.source_id, "recovery", "retry:third")
            scheduler.tick()
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(scheduler.db.execute("SELECT COUNT(*) FROM source_requests").fetchone()[0], 2)

    def test_watch_closes_recovered_alerts_and_preserves_unresolved_conditions(self):
        self.source.update(poll_enabled=False)
        scheduler = self.open()
        failed_at = stamp(self.clock)
        counts = dict(items_read=0, inserted=0, updated=0, duplicates=0, filtered=0)
        kinds = {"source_invalid", "authorization_blocked", "task_failed"}
        with scheduler.transaction():
            scheduler._state(self.source, failed_at)
            for kind in kinds | {"source_stale"}:
                scheduler._alert(self.source_id, kind, "test alert", failed_at)
            scheduler._gap(self.source_id, stamp(self.clock - timedelta(hours=1)), failed_at, "test", failed_at)
            scheduler._alert("removed-source", "task_failed", "retired", failed_at)
        self.clock += timedelta(minutes=1)
        with scheduler.transaction():
            # A successful result from an older configuration cannot clear the incident.
            scheduler.collector._store_run(dict(self.source, config_version="previous"), failed_at,
                                           stamp(self.clock), counts, "success")
        def open_kinds():
            return {row["kind"] for row in scheduler.watch()["scheduler"]["alerts"]
                    if row["source"] == self.source_id}
        self.assertEqual(open_kinds(), kinds | {"coverage_gap"})
        self.assertIsNotNone(scheduler.db.execute("SELECT closed FROM dispatch_alerts WHERE source='removed-source'").fetchone()[0])

        self.clock += timedelta(minutes=1)
        with scheduler.transaction():
            scheduler.db.execute("UPDATE dispatch_state SET blocked='authorization_blocked'")
            scheduler.collector._store_run(self.source, failed_at, stamp(self.clock), counts, "success")
        self.assertEqual(open_kinds(), kinds | {"coverage_gap"})
        with scheduler.transaction():
            scheduler.db.execute("UPDATE dispatch_state SET blocked=NULL")
        self.assertEqual(open_kinds(), {"coverage_gap"})
        history = scheduler.db.execute("SELECT kind,closed FROM dispatch_alerts WHERE source=?", (self.source_id,))
        self.assertEqual({row["kind"] for row in history if row["closed"]}, kinds | {"source_stale"})

        self.clock += timedelta(minutes=1)
        with scheduler.transaction():
            scheduler._alert(self.source_id, "task_failed", "new failure", stamp(self.clock))
            scheduler.db.execute("UPDATE dispatch_gaps SET resolved=?", (stamp(self.clock),))
        self.assertEqual(open_kinds(), {"task_failed"})
        scheduler.sources[self.source_id]["enabled"] = False
        self.assertEqual(open_kinds(), set())

    def test_expired_authorization_and_heartbeat_alert(self):
        self.source["authorization_expires_at"] = "2026-12-09T23:00:00+00:00"
        scheduler = self.open()
        self.assertEqual(scheduler.enqueue(self.source_id,"manual","manual:expired")["status"],"blocked")
        with patch("opsloop.scheduler.read_snapshot") as fetch:
            self.assertEqual(scheduler.tick()["results"],[])
            fetch.assert_not_called()
        self.clock += timedelta(minutes=4)
        self.assertIn("heartbeat_missing",{row["kind"] for row in scheduler.watch()["scheduler"]["alerts"]})
        scheduler.tick()
        self.assertNotIn("heartbeat_missing",{row["kind"] for row in scheduler.watch()["scheduler"]["alerts"]})

    def test_queued_initial_snapshot_survives_deadline_before_first_request(self):
        live = dict(self.source, source_id="existing-live", poll_enabled=False,
                    url="https://live.example/rss", allowed_hosts=["live.example"])
        self.config["sources"].append(live)
        scheduler = self.open()
        scheduler._prepare(stamp(self.clock))
        initial = scheduler.db.execute("SELECT id,deadline FROM dispatch_jobs WHERE mode='baseline'").fetchone()
        manual = scheduler.enqueue(live["source_id"], "manual", "live-deadline")["job_id"]
        self.clock += timedelta(seconds=self.config["scheduler"]["recovery_seconds"] + 1)
        scheduler._prepare(stamp(self.clock))
        waiting = scheduler.db.execute("SELECT status,deadline,attempts FROM dispatch_jobs WHERE id=?",
                                       (initial["id"],)).fetchone()
        self.assertIn(waiting["status"], ("pending", "waiting"))
        self.assertGreater(waiting["deadline"], stamp(self.clock))
        self.assertEqual(waiting["attempts"], 0)
        self.assertEqual(tuple(scheduler.db.execute("SELECT status,error FROM dispatch_jobs WHERE id=?",
                                                    (manual,)).fetchone()), ("failed", "recovery_deadline"))

    def test_initial_snapshot_retry_survives_quota_wait_and_backpressure(self):
        live = dict(self.source, source_id="existing-live", poll_enabled=False,
                    url="https://live.example/rss", allowed_hosts=["live.example"])
        self.config["sources"].append(live)
        self.config["scheduler"].update(project_concurrency=2, global_concurrency=2)
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", side_effect=OSError("temporary network failure")):
            scheduler.tick()
        baseline = scheduler.db.execute("SELECT id,status,attempts,deadline FROM dispatch_jobs WHERE mode='baseline'").fetchone()
        self.assertEqual((baseline["status"], baseline["attempts"]), ("waiting", 1))
        age = self.config["scheduler"]["queue_age_seconds"]
        self.clock += timedelta(seconds=self.config["scheduler"]["recovery_seconds"] - age - 10)
        live_job = scheduler.enqueue(live["source_id"], "manual", "live-wait")["job_id"]
        self.clock += timedelta(seconds=age + 11)
        with scheduler.db:
            request = scheduler.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                           (scheduler.project, live["source_id"], stamp(self.clock)))
            scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope,budget_lane,job_id) VALUES(?,?,?,?)",
                                 (request.lastrowid, scheduler.scope(live), "routine", live_job))
        with patch.object(scheduler, "_worker", return_value={"status": "ok"}) as worker:
            scheduler.tick()
        self.assertEqual(worker.call_args_list[0].args, (self.source_id, baseline["id"]))
        waiting = scheduler.db.execute("SELECT status,attempts,deadline FROM dispatch_jobs WHERE id=?", (baseline["id"],)).fetchone()
        self.assertEqual((waiting["status"], waiting["attempts"]), ("waiting", 1))
        self.assertGreater(waiting["deadline"], baseline["deadline"])

    def test_live_scheduled_poll_survives_when_quota_releases_after_deadline(self):
        self.source["poll_enabled"] = False
        self.config["scheduler"]["scope_request_limit"] = 1
        scheduler = self.open()
        start = self.clock
        poll = scheduler.enqueue(self.source_id, "scheduled", "rolling-live")["job_id"]
        fixed = scheduler.enqueue(self.source_id, "scheduled", "fixed-live",
                                  start=stamp(start - timedelta(hours=1)), end=stamp(start))["job_id"]
        self.clock += timedelta(minutes=1)
        with scheduler.transaction():
            reserved = scheduler.db.execute("""INSERT INTO source_requests(project_id,source_id,requested_at)
                                               VALUES(?,?,?)""", (scheduler.project,self.source_id,stamp(self.clock)))
            scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope) VALUES(?,?)",
                                 (reserved.lastrowid,scheduler.scope(self.source)))

        with patch("opsloop.scheduler.read_snapshot", return_value=(None, None, None)) as fetch:
            scheduler.tick()
            self.clock = start + timedelta(days=1)
            scheduler.tick()
            fetch.assert_not_called()
            self.assertEqual(tuple(scheduler.db.execute("SELECT status,error FROM dispatch_jobs WHERE id=?",
                                                        (fixed,)).fetchone()), ("failed", "recovery_deadline"))
            self.clock += timedelta(minutes=1)
            scheduler.tick()
            fetch.assert_called_once()

        self.assertEqual(tuple(scheduler.db.execute("SELECT status,attempts FROM dispatch_jobs WHERE id=?",
                                                    (poll,)).fetchone()), ("done", 1))

    def test_international_primary_then_other_international_then_domestic(self):
        def source(sid, region, role, priority):
            host = f"{sid}.example"
            return dict(self.source, source_id=sid, url=f"https://{host}/rss",
                        allowed_hosts=[host], poll_enabled=False, poll_priority=priority,
                        intelligence={"publisher_id": sid, "role": role, "region": region})

        domestic = source("domestic-official", "domestic", "primary", 100)
        press = source("overseas-media", "international", "media", 50)
        official = source("overseas-official", "international", "primary", 25)
        self.config["sources"] = [domestic, press, official]
        self.config["scheduler"].update(prefer_international_sources=True, project_concurrency=1)
        scheduler = self.open()
        for item in self.config["sources"]:
            scheduler.enqueue(item["source_id"], "manual", item["source_id"])
        for expected in (official, press, domestic):
            with patch.object(scheduler, "_worker", return_value={"status": "ok"}) as worker:
                scheduler.tick()
            worker.assert_called_once()
            sid, job = worker.call_args.args
            self.assertEqual(expected["source_id"], sid)
            with scheduler.db:
                scheduler.db.execute("UPDATE dispatch_jobs SET status='done' WHERE id=?", (job,))

    def test_reset_reserves_one_slot_for_productive_sources_until_their_first_request(self):
        def source(sid, region, role):
            host = f"{sid}.example"
            return dict(self.source, source_id=sid, url=f"https://{host}/rss",
                        allowed_hosts=[host], poll_enabled=False, format="rss",
                        intelligence={"publisher_id": sid, "role": role, "region": region})

        official = source("official", "international", "primary")
        overseas = source("overseas", "international", "media")
        domestic = source("domestic", "domestic", "media")
        self.config["sources"] = [official, overseas, domestic]
        self.config["scheduler"].update(prefer_international_sources=True, project_concurrency=2)
        scheduler = self.open()
        reset = stamp(self.clock - timedelta(minutes=5))
        for item in self.config["sources"]:
            scheduler.enqueue(item["source_id"], "scheduled", item["source_id"])
        with scheduler.db:
            for item, added in ((domestic, 8), (overseas, 1)):
                at = stamp(self.clock - timedelta(hours=2))
                scheduler.collector._store_run(item, at, at, {**zero_counts(), "inserted": added}, "success")
        scheduler.collector.gate = Mock()
        scheduler.collector.gate.state.return_value = {"mode": "running", "lastResetAt": reset}

        def dispatched():
            with patch.object(scheduler, "_worker", return_value={"status": "ok"}) as worker:
                scheduler._tick()
            return {call.args[0] for call in worker.call_args_list}

        self.assertEqual(dispatched(), {"official", "domestic"})
        with scheduler.db:
            scheduler.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                 (scheduler.project, domestic["source_id"], stamp(self.clock)))
        self.assertEqual(dispatched(), {"official", "overseas"})
        self.clock += timedelta(minutes=30)
        self.assertFalse(scheduler._reset_discovery_yield(stamp(self.clock)))

    def test_international_official_poll_can_use_priority_allowance(self):
        self.enable_trial()
        self.source["intelligence"].update(role="primary", region="international")
        scheduler = self.open()
        with patch("opsloop.scheduler.read_snapshot", return_value=self.snapshot()):
            scheduler.tick()
        row, = scheduler.db.execute("SELECT budget_lane FROM dispatch_requests").fetchall()
        self.assertEqual("priority", row["budget_lane"])

    def test_backpressure_alternates_overdue_initial_poll_and_live(self):
        live_a = dict(self.source, poll_enabled=False)
        live_b = dict(live_a, source_id="live-b", url="https://live.example/rss",
                      allowed_hosts=["live.example"])
        new_a = dict(self.source, source_id="new-a", url="https://a.example/rss",
                     allowed_hosts=["a.example"], poll_priority=90)
        new_b = dict(new_a, source_id="new-b", url="https://b.example/rss",
                     allowed_hosts=["b.example"], poll_priority=80)
        self.config["sources"] = [live_a, live_b, new_a, new_b]
        self.config["scheduler"].update(project_concurrency=2, global_concurrency=2)
        scheduler = self.open()
        scheduler.enqueue(live_a["source_id"], "manual", "live-a")
        scheduler.enqueue(live_b["source_id"], "manual", "live-b")
        scheduler._prepare(stamp(self.clock))
        self.clock += timedelta(seconds=self.config["scheduler"]["queue_age_seconds"] + 1)
        with patch.object(scheduler, "_worker", return_value={"status": "ok"}) as worker:
            scheduler.tick()
        self.assertEqual([call.args[0] for call in worker.call_args_list], [new_a["source_id"]])
        initial_job = worker.call_args.args[1]
        with scheduler.db:
            request = scheduler.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                           (scheduler.project, new_a["source_id"], stamp(self.clock)))
            scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope,budget_lane,job_id) VALUES(?,?,?,?)",
                                 (request.lastrowid, scheduler.scope(new_a), "routine", initial_job))
            scheduler.db.execute("UPDATE dispatch_jobs SET status='done' WHERE id=?", (initial_job,))
        self.clock += timedelta(seconds=30)
        with patch.object(scheduler, "_worker", return_value={"status": "ok"}) as worker:
            scheduler.tick()
        chosen = {call.args[0] for call in worker.call_args_list}
        self.assertEqual(chosen, {live_a["source_id"], live_b["source_id"]})
        live_source, live_job = worker.call_args.args
        with scheduler.db:
            request = scheduler.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                           (scheduler.project, live_source, stamp(self.clock)))
            scheduler.db.execute("INSERT INTO dispatch_requests(request_id,scope,budget_lane,job_id) VALUES(?,?,?,?)",
                                 (request.lastrowid, scheduler.scope(scheduler.sources[live_source]), "routine", live_job))
            scheduler.db.execute("UPDATE dispatch_jobs SET status='done' WHERE id=?", (live_job,))
        self.clock += timedelta(seconds=30)
        with patch.object(scheduler, "_worker", return_value={"status": "ok"}) as worker:
            scheduler.tick()
        self.assertEqual([call.args[0] for call in worker.call_args_list], [new_b["source_id"]])
        self.assertEqual(scheduler.status()["scheduler"]["runtime"][0]["backpressure"], 1)

    def test_push_backpressure_drains_and_recovers_at_low_water(self):
        self.source.update(trusted_local_push=True,poll_enabled=False)
        self.config["scheduler"]["queue_capacity"] = 2
        scheduler = self.open()
        body = self.path / "push.xml"
        body.write_bytes(self.snapshot()[0])
        for key in ("first","second"):
            self.assertEqual(scheduler.notify(self.source_id,key,file=body)["status"],"queued")
        self.assertEqual(scheduler.notify(self.source_id,"third",file=body)["status"],"queue_full")
        with patch("opsloop.scheduler.read_snapshot") as fetch:
            scheduler.tick()
            self.assertEqual(scheduler.status()["scheduler"]["runtime"][0]["backpressure"],1)
            scheduler.tick()
            scheduler.tick()
            self.clock += timedelta(minutes=5)
            scheduler.tick()
            self.assertEqual(scheduler.status()["scheduler"]["runtime"][0]["backpressure"],0)
            fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
