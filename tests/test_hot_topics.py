from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from opsloop import analyzer, editorial_cadence, hot_topics, selection, planning_handoff
from test_selection import example_angle, snapshot, PROJECT


NOW = datetime(2026, 12, 10, 1, tzinfo=timezone.utc)


def member(name, hour=0, anchor="https://example.com/release", entity="Model-A"):
    angle = example_angle(name, value=5, claim=name + "@1")
    when = NOW - timedelta(hours=hour)
    angle["time_basis"] = when.isoformat()
    angle["news_value"] = {"tier": "frontier", "basis": "重要公开模型研究"}
    angle["event_context"] = {"entity": entity, "anchor_url": anchor, "anchor_at": when.isoformat(),
                              "headline": entity + " 研究及应用", "basis": "同轮官方案例"}
    angle["publication_precheck"].update(reviewed_at=NOW.isoformat(), review_ref=name+"-review@1",
                                          checks={"test": {"outcome": "clear", "basis_ref": name,
                                                           "evidence_ref": name+"@1"}})
    fact = dict(snapshot([angle])["evidence"][0], claim_ref=name+"@1", source_url="https://example.com/"+name,
                source_published_at=when.isoformat(), source_title=entity + " " + name)
    return {"angle": angle, "evidence": [fact]}


class HotTopicTest(unittest.TestCase):
    def test_same_event_one_version_and_independent_events_separate(self):
        first, second, third = member("release", 2), member("physics", 3), member("game")
        separate = member("new", anchor="https://example.com/new")
        single = hot_topics.merge_records([first])[0]
        combined, distinct = sorted(hot_topics.merge_records([first, second, third, separate]),
                                    key=lambda value: -len(value["evidence"]))
        self.assertEqual(len(combined["evidence"]), 3)
        self.assertEqual(len(combined["angle"]["member_angle_refs"]), 3)
        self.assertEqual(combined["angle"]["cluster_ref"], single["angle"]["cluster_ref"])
        self.assertNotEqual(combined["angle"]["angle_ref"], single["angle"]["angle_ref"])
        self.assertNotEqual(combined["angle"]["cluster_ref"], distinct["angle"]["cluster_ref"])
        self.assertEqual(combined["angle"]["time_basis"], second["angle"]["time_basis"])
        self.assertEqual(combined["angle"]["publication_precheck"]["claim_refs"],
                         combined["angle"]["required_claim_refs"])
        after = hot_topics.merge_records([first, third], [combined["angle"]])[0]
        self.assertEqual(after["angle"]["time_basis"], combined["angle"]["time_basis"])

    def test_independent_origins_remain_available_for_review(self):
        cluster = {"members": [1, 2, 3], "origins": [[1, 2], [3]],
                   "facts": [{"signal_id": key} for key in (1, 2, 3)], "screening_findings": []}
        groups = list(analyzer.review_clusters([cluster]))
        self.assertEqual([group["members"] for group in groups], [[1, 2], [3]])
        self.assertEqual([fact["signal_id"] for fact in groups[1]["facts"]], [3])

    def test_attention_dedup_unknown_and_priority(self):
        one = member("release")
        with tempfile.TemporaryDirectory() as directory:
            storage = Path(directory)
            (storage/"config").mkdir()
            (storage/"data").mkdir()
            sources = [{"source_id": name, "enabled": True, "intelligence": {"publisher_id": publisher,
                        "region": "domestic", "role": "media"}} for name, publisher in
                       (("one", "pub-one"), ("copy", "pub-one"), ("two", "pub-two"))]
            (storage/"config/collector-sources.json").write_text(json.dumps({"sources": sources}))
            with sqlite3.connect(storage/"data/collector.db") as conn:
                conn.execute("CREATE TABLE collector_news(id,project_id,source_id,title,summary,link,published_at,first_discovered_at)")
                conn.execute("CREATE TABLE source_health(project_id,source_id,last_success_at)")
                for number, source, title, link in [(1, "one", "Model-A news", "https://one.example/1"),
                                                     (2, "copy", "Model-A news", "https://one.example/1?utm_source=copy"),
                                                     (3, "two", "Model-A technical review", "https://two.example/2")]:
                    conn.execute("INSERT INTO collector_news VALUES(?,?,?,?,?,?,?,?)", (number, PROJECT, source,
                                 title, "", link, NOW.isoformat(), NOW.isoformat()))
            angle = one["angle"]
            attention = hot_topics.attention_data(storage, PROJECT, [angle], one["evidence"], NOW)[angle["angle_ref"]]
            self.assertEqual(attention["publisher_count"], 2)
            self.assertEqual(attention["state"], "observed")
            other = member("other", entity="Model-B")
            unknown = hot_topics.attention_data(storage, PROJECT, [other["angle"]], other["evidence"], NOW)
            self.assertEqual(unknown[other["angle"]["angle_ref"]]["points"], 15)
            self.assertEqual(unknown[other["angle"]["angle_ref"]]["state"], "unknown")
            evidence = {one["evidence"][0]["claim_ref"]: one["evidence"][0]}
            card, _ = selection.evaluate_angle(angle, evidence, PROJECT, NOW, attention)
            angle["judgements"]["production_feasibility"]["grade"] = 3
            complex_card, _ = selection.evaluate_angle(angle, evidence, PROJECT, NOW, attention)
            self.assertLess(complex_card["score"], card["score"])
            self.assertEqual(complex_card["priority_score"], card["priority_score"])
            less_attention, _ = selection.evaluate_angle(angle, evidence, PROJECT, NOW,
                                                          unknown[other["angle"]["angle_ref"]])
            self.assertLess(complex_card["priority_score"], 101)
            self.assertLess(selection.angle_rank(complex_card), selection.angle_rank(less_attention))
            for index, candidate in enumerate([complex_card, less_attention]):
                candidate.update(flow=str(index), handoff_until=NOW.isoformat())
            self.assertEqual(sorted([less_attention, complex_card], key=editorial_cadence.order)[0],
                             complex_card)
            # With six independently checked publishers and no matching headline,
            # the observed low-coverage result is distinguishable from missing data.
            for region in ("international", "domestic"):
                for index in range(3):
                    key = f"{region}-{index}"
                    sources.append({"source_id": key, "enabled": True, "intelligence":
                                    {"publisher_id": key, "region": region, "role": "media"}})
                    with sqlite3.connect(storage/"data/collector.db") as conn:
                        conn.execute("INSERT INTO source_health VALUES(?,?,?)", (PROJECT, key, NOW.isoformat()))
            (storage/"config/collector-sources.json").write_text(json.dumps({"sources": sources}))
            low = hot_topics.attention_data(storage, PROJECT, [other["angle"]], other["evidence"], NOW)
            self.assertEqual(low[other["angle"]["angle_ref"]]["state"], "not_observed")
            self.assertLess(low[other["angle"]["angle_ref"]]["points"], 15)

    def test_trending_topic_precedes_quiet_frontier_and_can_fast_publish(self):
        hot = member("hot")
        cool = member("cool")
        hot["angle"]["news_value"] = {"tier": "routine", "basis": "普通动态"}
        for dimension in hot["angle"]["judgements"].values():
            dimension["grade"] = 3
        surge = {"state": "observed", "points": 18, "recent_discussion_count": 2}
        quiet = {"state": "not_observed", "points": 8}
        cards = []
        for record, attention in ((hot, surge), (cool, quiet)):
            card, _ = selection.evaluate_angle(record["angle"], {
                item["claim_ref"]: item for item in record["evidence"]
            }, PROJECT, NOW, attention)
            cards.append(dict(card, flow=card["angle_ref"], handoff_until=NOW.isoformat()))
        self.assertLess(selection.angle_rank(cards[0]), selection.angle_rank(cards[1]))
        self.assertLess(editorial_cadence.order(cards[0]), editorial_cadence.order(cards[1]))
        self.assertTrue(editorial_cadence.qualified(cards[0]))
        self.assertFalse(hot_topics.trending(dict(surge, recent_discussion_count=1)))

    def test_submitted_constituent_blocks_new_event_version(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = Path(directory)
            (worker/"data/xhs-publish/intents").mkdir(parents=True)
            (worker/"data/xhs-publish/attempts").mkdir()
            one, two = member("release"), member("physics")
            raw = json.dumps({"package_manifest": {"inputs": {"angle_ref": one["angle"]["angle_ref"]}}}).encode()
            (worker/"manifest.json").write_bytes(raw)
            intent = {"job_id": "xhs-W1", "reset": None, "delivery":
                      {"manifest": "manifest.json", "package_sha256": sha256(raw).hexdigest()}}
            (worker/"data/xhs-publish/intents/xhs-W1.json").write_text(json.dumps(intent))
            attempt = worker/"data/xhs-publish/attempts/xhs-W1.json"
            group = hot_topics.merge_records([one, two])[0]["angle"]
            group["flow"] = "example-flow"
            attempt.write_text(json.dumps({"status": "VERIFIED_PUBLIC"}))
            self.assertEqual(planning_handoff.event_already_submitted([group], worker), {"example-flow"})
            self.assertEqual(planning_handoff.event_already_submitted([group], worker, ignore_job_id="xhs-W1"), set())
            attempt.write_text(json.dumps({"status": "BLOCKED_BEFORE_SUBMIT", "consumed": []}))
            self.assertEqual(planning_handoff.event_already_submitted([group], worker), set())
