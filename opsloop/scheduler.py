"""Durable dispatch and recovery for the Harness collection bot."""
import contextlib
from collections import Counter
import fcntl
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import random
import shutil
import socket
import sqlite3
import ssl
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from . import collector as rss
from .intelligence import coverage_snapshot, is_ai

DAY = 86400
TARGETED_CHECKS = ("watch_event", "targeted_check")
OFFICIAL_LAUNCH_POLL_PRIORITY = 90
RESET_DISCOVERY_SECONDS = 1800
RESUME_HEARTBEAT_SECONDS = 120


def stamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def shift(when, seconds):
    return stamp(datetime.fromisoformat(when) + timedelta(seconds=seconds))


def zero_counts():
    return dict(items_read=0, inserted=0, updated=0, duplicates=0, filtered=0)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_github_releases(url, settings, validators):
    # Use the operating account's existing CLI login without exporting its token.
    gh = shutil.which("gh") or str(Path.home() / ".local/bin/gh")
    headers = [arg for name, value in validators.items() for arg in ("-H", f"{name}: {value}")]
    fields = "map({name, tag_name, draft, html_url, published_at, body})"
    try:
        result = subprocess.run([gh, "api", "--hostname", "github.com", "--include", *headers,
                                 "--jq", fields, url.path + "?" + url.query], capture_output=True,
                                timeout=settings["timeout_seconds"], check=False)
    except FileNotFoundError:
        raise rss.CredentialError("未找到用于读取公开 GitHub Releases 的 GitHub CLI") from None
    except subprocess.TimeoutExpired:
        raise rss.TemporarySourceError("GitHub Releases 读取超时") from None
    status, _, response = result.stdout.partition(b"\r\n")
    parts = status.split()
    if len(parts) < 2 or not parts[0].startswith(b"HTTP/") or not parts[1].isdigit():
        raise rss.TemporarySourceError("GitHub CLI 未返回 HTTP 响应")
    code = int(parts[1])
    raw_headers, separator, body = response.partition(b"\r\n\r\n")
    metadata = http.client.parse_headers(io.BytesIO(raw_headers + b"\r\n\r\n"))
    if code == 304 and validators:
        return None, None, None
    if code == 403 and (metadata.get("X-RateLimit-Remaining") == "0" or metadata.get("Retry-After")):
        code = 429
    if code != 200:
        raise urllib.error.HTTPError(url.geturl(), code, "GitHub Releases", metadata, None)
    if result.returncode or not separator or not body:
        raise rss.TemporarySourceError("GitHub Releases 响应不完整")
    if len(body) > settings["max_feed_bytes"]:
        raise rss.CollectionError("来源快照超出字节上限")
    return body, metadata.get("ETag"), metadata.get("Last-Modified")


def read_snapshot(source, settings, validators, credential_root=None):
    if source.get("format") == "xhs_search":
        from .xhs_reader import read_search
        return read_search(settings, source)
    if source.get("format") == "browser_article":
        from .browser_headlines import read_article
        return read_article(settings, source)
    if source.get("format") == "browser_profile":
        from .browser_headlines import read_profile
        return read_profile(settings, source)
    if source.get("format") == "browser_headlines":
        from .browser_headlines import read_headlines
        return read_headlines(settings)
    if source.get("json_shape") == "authorized_delivery":
        raise rss.CollectionError("此来源只接收授权本地交付文件")
    url = urlsplit(source["url"])
    local_rsshub = rss.is_local_rsshub_x(source)
    if not local_rsshub and (url.scheme != "https" or url.hostname not in source["allowed_hosts"]
                            or url.username or url.password):
        raise rss.CollectionError("数据源地址不在授权 HTTPS 范围内")
    if source.get("json_shape") == "github_releases":
        return read_github_releases(url, settings, validators)
    address, authorization = rss.credential_request(source, credential_root)
    accept = {
        "json": "application/json",
        "html_article": "text/html, application/xhtml+xml",
        "official_news_index": "text/html, application/xhtml+xml",
        "ithome_archive": "text/html",
        "publisher_catalogue": "text/html",
        "publisher_links": "text/html, text/plain, text/markdown",
        "xinhua_index": "text/html",
    }.get(source.get("format"), "application/rss+xml, application/atom+xml, application/xml, text/xml")
    version_headers = {}
    if "linkedin_version" in source:
        version_headers = {
            "LinkedIn-Version": source["linkedin_version"],
            "X-Restli-Protocol-Version": "2.0.0",
        }
    if source.get("json_shape") == "zhihu_search":
        version_headers["Content-Type"] = "application/json"
        version_headers["X-Request-Timestamp"] = str(int(time.time()))
    data = None
    if source.get("json_shape") == "wechat_publications":
        data = json.dumps({"offset": 0, "count": 20, "no_content": 0}).encode("utf-8")
        version_headers["Content-Type"] = "application/json"
        validators = {}
    request = urllib.request.Request(address, data=data, headers={
        "User-Agent": source.get("user_agent", "CrossIndustryContentCollector/1.1 (local operator)"),
        "Accept": accept,
        **authorization,
        **version_headers,
        **validators,
    })
    opener = (urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))
              if local_rsshub else urllib.request.build_opener(
                  NoRedirect(), urllib.request.HTTPSHandler(context=rss.trusted_ssl_context())))
    timeout = max(settings["timeout_seconds"], 60) if local_rsshub else settings["timeout_seconds"]
    try:
        deadline = time.monotonic() + timeout
        with opener.open(request, timeout=timeout) as response:
            body = bytearray()
            limit = source.get("max_feed_bytes", settings["max_feed_bytes"])
            while len(body) <= limit:
                if time.monotonic() >= deadline:
                    raise TimeoutError("读取来源快照超时")
                chunk = response.read1(min(65536, limit + 1 - len(body)))
                if not chunk:
                    return bytes(body), response.headers.get("ETag"), response.headers.get("Last-Modified")
                body.extend(chunk)
            raise rss.CollectionError("来源快照超出字节上限")
    except urllib.error.HTTPError as error:
        if error.code == 304 and validators:
            error.close()
            return None, None, None
        if source.get("json_shape") == "weibo_timeline" and error.code in (400, 401, 403) and error.fp:
            try:
                rss.check_weibo_error(json.loads(error.read(16384)))
            except (rss.CredentialError, rss.TemporarySourceError, rss.ProviderRateLimitError):
                error.close()
                raise
            except (OSError, ValueError, RecursionError, rss.http.client.HTTPException):
                pass
        raise


class Scheduler:
    def __init__(self, collector):
        self.collector = collector
        self.db = collector.conn
        self.project = collector.project["project_id"]
        self.settings = collector.settings
        self.policy = collector.config["scheduler"]
        self.sources = {source["source_id"]: source for source in collector.config["sources"]}
        self.trial = self.policy.get("coverage_trial")
        self._validate_policy()
        self.catalogue_managers = {target:source["source_id"] for source in self.sources.values()
                                   if source.get("format") == "xinhua_index" for target in source["catalogue_targets"]}
        self.db.execute("PRAGMA busy_timeout=10000")
        self._init_db()

    def _validate_policy(self):
        numbers = ("global_concurrency","project_concurrency","project_request_limit","global_request_limit",
                   "scope_request_limit","merge_seconds","overlap_seconds","max_backfill_days","recovery_seconds",
                   "lease_seconds","queue_capacity","queue_high_percent","queue_low_percent","queue_age_seconds",
                   "queue_clear_seconds","failure_alert_count","budget_warning_percent","heartbeat_timeout_seconds")
        if any(type(self.policy.get(key)) is not int or self.policy[key] <= 0 for key in numbers):
            raise rss.CollectionError("采集调度配置缺少正整数参数")
        overrides = self.policy.get("scope_request_limits", {})
        if (not isinstance(overrides, dict)
                or any(not scope.strip() or type(cap) is not int or cap <= 0 for scope, cap in overrides.items())):
            raise rss.CollectionError("采集共享范围额度须为正整数")
        for key in ("reserved_requests", "retry_jitter_seconds"):
            if type(self.policy.get(key)) is not int or self.policy[key] < 0:
                raise rss.CollectionError("无效调度参数 " + key)
        if not self.policy["reserved_requests"] < self.settings["max_requests_per_day"]:
            raise rss.CollectionError("预留额度须低于来源日限额")
        if type(self.policy.get("prefer_international_sources", False)) is not bool:
            raise rss.CollectionError("prefer_international_sources 须为布尔值")
        pacing_hours = self.policy.get("routine_pacing_window_hours", 0)
        if type(pacing_hours) is not int or not 0 <= pacing_hours < 24:
            raise rss.CollectionError("常规采集节奏窗口须为 0–23 小时")
        if "continuous_poll" in self.policy:
            continuous = self.policy["continuous_poll"]
            if (not isinstance(continuous, dict)
                    or type(continuous.get("gap_seconds")) is not int
                    or continuous["gap_seconds"] < self.settings["minimum_request_interval_seconds"]
                    or not isinstance(continuous.get("sources"), list) or not continuous["sources"]
                    or any(not isinstance(sid, str) or not sid for sid in continuous["sources"])):
                raise rss.CollectionError("连续采集须配置来源和轮询间隔")
        if not self.policy["queue_low_percent"] < self.policy["queue_high_percent"] < 100:
            raise rss.CollectionError("积压水位配置无效")
        if not self.settings["retry_delays_seconds"] or any(type(value) is not int or value < 1
                                                            for value in self.settings["retry_delays_seconds"]):
            raise rss.CollectionError("重试间隔必须为正整数")
        if self.trial is not None:
            trial = self.trial
            fields = ("duration_hours", "priority_requests", "hotspot_requests", "due_sla_seconds",
                      "due_sla_percent", "min_fresh_growth_percent", "min_publishers_per_day")
            if (not isinstance(trial, dict)
                    or any(type(trial.get(key)) is not int or trial[key] <= 0 for key in fields)
                    or trial["duration_hours"] % 24 or trial["due_sla_seconds"] >= DAY
                    or trial["due_sla_percent"] > 100
                    or not isinstance(trial.get("starts_at"), str)
                    or rss.parse_published(trial["starts_at"]) != trial["starts_at"]
                    or any(not isinstance(trial.get(key), list) or any(
                        not isinstance(sid, str) or sid not in self.sources for sid in trial[key])
                        for key in ("priority_sources", "deprioritized_sources"))
                    or not trial["priority_sources"]
                    or any(self.sources[sid].get("intelligence", {}).get("role") not in ("primary", "media", "specialist")
                           for sid in trial["priority_sources"])
                    or not isinstance(trial.get("first_run_priority_sources", []), list)
                    or any(not isinstance(sid, str) or sid not in self.sources
                           for sid in trial.get("first_run_priority_sources", []))):
                raise rss.CollectionError("覆盖试运行配置无效")

    def _init_db(self):
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS dispatch_state (
          project TEXT NOT NULL, source TEXT NOT NULL, config TEXT NOT NULL,
          scope TEXT NOT NULL, next_due TEXT, blocked TEXT, cooldown TEXT, rate_streak INTEGER NOT NULL DEFAULT 0,
          etag TEXT, modified TEXT, visible_from TEXT, coverage_end TEXT, PRIMARY KEY(project,source));
        CREATE TABLE IF NOT EXISTS dispatch_jobs (
          id TEXT PRIMARY KEY, project TEXT NOT NULL, source TEXT NOT NULL, config TEXT NOT NULL,
          mode TEXT NOT NULL, reason TEXT NOT NULL, operator_note TEXT,
          status TEXT NOT NULL, created TEXT NOT NULL, due TEXT NOT NULL, deadline TEXT NOT NULL,
          window_start TEXT, window_end TEXT, attempts INTEGER NOT NULL DEFAULT 0,
          token TEXT, lease_until TEXT, staged TEXT, result TEXT, error TEXT, finished TEXT, target_url TEXT);
        CREATE INDEX IF NOT EXISTS dispatch_jobs_ready ON dispatch_jobs(project,status,due);
        CREATE TABLE IF NOT EXISTS dispatch_triggers (
          project TEXT NOT NULL, source TEXT NOT NULL, trigger_key TEXT NOT NULL,
          type TEXT NOT NULL, job TEXT NOT NULL REFERENCES dispatch_jobs(id),
          at TEXT NOT NULL, PRIMARY KEY(project,source,trigger_key));
        CREATE TABLE IF NOT EXISTS dispatch_scope_holds (scope TEXT PRIMARY KEY, until TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS dispatch_requests (
          request_id INTEGER PRIMARY KEY REFERENCES source_requests(id), scope TEXT NOT NULL,
          budget_lane TEXT NOT NULL DEFAULT 'routine', job_id TEXT);
        CREATE TABLE IF NOT EXISTS dispatch_trial_review (
          project TEXT NOT NULL, starts_at TEXT NOT NULL, reviewed_at TEXT NOT NULL, report TEXT NOT NULL,
          PRIMARY KEY(project,starts_at));
        CREATE TABLE IF NOT EXISTS dispatch_runtime (
          project TEXT PRIMARY KEY, heartbeat TEXT, backpressure INTEGER NOT NULL DEFAULT 0, below_since TEXT);
        CREATE TABLE IF NOT EXISTS dispatch_alerts (
          project TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL, opened TEXT NOT NULL,
          updated TEXT NOT NULL, closed TEXT, detail TEXT NOT NULL, PRIMARY KEY(project,source,kind));
        CREATE TABLE IF NOT EXISTS dispatch_gaps (
          project TEXT NOT NULL, source TEXT NOT NULL, start TEXT NOT NULL,
          end TEXT NOT NULL, reason TEXT NOT NULL, recorded TEXT NOT NULL, resolved TEXT,
          PRIMARY KEY(project,source,start,end));
        CREATE INDEX IF NOT EXISTS dispatch_request_window ON source_requests(requested_at,project_id,source_id);
        """)
        with self.transaction():
            for table, migrations in (
                ("dispatch_jobs", ("target_url TEXT", "poll_due TEXT", "request_wait_policy TEXT")),
                ("dispatch_requests", ("budget_lane TEXT NOT NULL DEFAULT 'routine'", "job_id TEXT")),
            ):
                columns = {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}
                for definition in migrations:
                    if definition.split()[0] not in columns:
                        self.db.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")
            self.db.execute("CREATE INDEX IF NOT EXISTS dispatch_requests_job ON dispatch_requests(job_id)")
            self.db.execute("CREATE INDEX IF NOT EXISTS dispatch_jobs_poll_due ON dispatch_jobs(project,poll_due)")
            for source_id, source in self.sources.items():
                self.db.execute("""INSERT OR IGNORE INTO dispatch_requests(request_id,scope)
                  SELECT id,? FROM source_requests WHERE project_id=? AND source_id=?
                  AND requested_at>? AND id NOT IN (SELECT request_id FROM dispatch_requests)""",
                    (self.scope(source), self.project, source_id,
                    shift(rss.utc_now(), -86400)))

    @contextlib.contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        with self.db:
            yield

    @staticmethod
    def scope(source):
        return source.get("request_scope") or urlsplit(source["url"]).hostname

    def identity(self, source):
        return self.project, source["source_id"]

    def _source_region_rank(self, source):
        if not self.policy.get("prefer_international_sources", False):
            return 0
        profile = source.get("intelligence") or {}
        if profile.get("region") != "international":
            return 2
        return int(profile.get("role") != "primary")

    def _window(self, source):
        return source.get("refresh_interval_seconds", self.settings["refresh_interval_seconds"])

    def _request_limit(self, source):
        default = self.settings["max_requests_per_day"]
        return min(default, source.get("max_requests_per_day", default))

    def _trial_window(self):
        start = self.trial["starts_at"]
        return start, shift(start, self.trial["duration_hours"] * 3600)

    def _trial_review(self):
        row = self.db.execute("""SELECT report FROM dispatch_trial_review WHERE project=? AND starts_at=?""",
                              (self.project, self.trial["starts_at"])).fetchone()
        return json.loads(row[0]) if row else None

    def _extra_active(self, now):
        if not self.trial:
            return False
        start, end = self._trial_window()
        if start <= now < end:
            return True
        review = self._trial_review() if now >= end else None
        return bool(review and review["retain_extra"])

    def _first_priority_check(self, source, job):
        if (not self.trial or source["source_id"] not in self.trial.get("first_run_priority_sources", [])
                or job["reason"] != "scheduled" or job["mode"] != "baseline" or job["attempts"]):
            return False
        # The one-time allowance belongs to the source configuration, including
        # a request that was reserved but interrupted before its run was stored.
        return not self.db.execute("""SELECT 1 FROM dispatch_jobs j
            JOIN dispatch_requests r ON r.job_id=j.id
            WHERE j.project=? AND j.source=? AND j.config=? LIMIT 1""",
            (*self.identity(source), source["config_version"])).fetchone()

    def _priority_check(self, source, job):
        return (self.trial and source["source_id"] in self.trial["priority_sources"]
                and job["reason"] in ("scheduled", "news_detail") and job["mode"] in ("live", "baseline")
                or self._first_priority_check(source, job))

    def _recovery_at(self, source, now):
        if not self.trial or now < self.trial["starts_at"]:
            return None
        row = self.db.execute("""SELECT last_checked_at FROM source_health
          WHERE project_id=? AND source_id=? AND consecutive_failures>=?""",
          (*self.identity(source), self.policy["failure_alert_count"])).fetchone()
        return shift(row[0], DAY) if row and row[0] else None

    def _budget_lane(self, source, job, now):
        if job["attempts"] or not self._extra_active(now) or self._recovery_at(source, now):
            return "routine"
        if job["reason"] in TARGETED_CHECKS or self._priority_check(source, job):
            limited = self.db.execute("""SELECT 1 FROM source_runs WHERE project_id=? AND source_id=?
              AND error_code='source_rate_limited' AND finished_at>? LIMIT 1""",
              (*self.identity(source), shift(now, -DAY))).fetchone()
            if not limited:
                return "hotspot" if job["reason"] in TARGETED_CHECKS else "priority"
        return "routine"

    def _allowed(self, source, now):
        expires = source.get("authorization_expires_at")
        return (self.collector.project.get("status") == "active" and source.get("enabled")
                and (not expires or stamp(datetime.fromisoformat(expires)) > now)
                and (source.get("format") != "xinhua_index" or any(
                    self._allowed(self.sources[target],now) for target in source["catalogue_targets"]))
                and (source.get("format") != "ithome_archive" or self._allowed(self.sources[rss.ITHOME_RSS], now)))

    def _state(self, source, now):
        key = self.identity(source)
        self.db.execute("""INSERT OR IGNORE INTO dispatch_state(project,source,config,scope,next_due,cooldown)
          VALUES(?,?,?,?,?,(SELECT next_allowed_at FROM source_state WHERE project_id=? AND source_id=?))""",
          (*key, source["config_version"], self.scope(source), now, *key))
        row = self.db.execute("SELECT * FROM dispatch_state WHERE project=? AND source=?", key).fetchone()
        if row["config"] != source["config_version"]:
            self.db.execute("""UPDATE dispatch_state SET config=?,scope=?,blocked=NULL,etag=NULL,
              modified=NULL,next_due=? WHERE project=? AND source=?""",
              (source["config_version"], self.scope(source), now, *key))
            row = self.db.execute("SELECT * FROM dispatch_state WHERE project=? AND source=?", key).fetchone()
        return row

    def _alert(self, source_id, kind, detail, now):
        if detail is None:
            self.db.execute("""UPDATE dispatch_alerts SET closed=?,updated=?
              WHERE project=? AND source=? AND kind=? AND closed IS NULL""",
              (now, now, self.project, source_id, kind))
            return
        self.db.execute("""INSERT INTO dispatch_alerts VALUES(?,?,?,?,?,NULL,?)
          ON CONFLICT(project,source,kind) DO UPDATE SET
          opened=CASE WHEN closed IS NULL THEN opened ELSE excluded.opened END,
          updated=excluded.updated,closed=NULL,detail=excluded.detail""",
          (self.project, source_id, kind, now, now, detail))

    def _gap(self, source_id, start, end, reason, now):
        if start and start < end:
            self.db.execute("""INSERT INTO dispatch_gaps(project,source,start,end,reason,recorded)
              VALUES(?,?,?,?,?,?) ON CONFLICT(project,source,start,end) DO UPDATE SET
              resolved=NULL,reason=excluded.reason""", (self.project, source_id, start, end, reason, now))

    def _live_config(self, source):
        current = json.loads(self.collector.config_path.read_text(encoding="utf-8"))
        configured = {item["source_id"]: item for item in current["sources"]}
        targets = source.get("catalogue_targets", ())
        if source.get("format") == "ithome_archive":
            targets = (rss.ITHOME_RSS,)
        return (current["project"] == self.collector.project and current["settings"] == self.settings
                and current["scheduler"] == self.policy and configured.get(source["source_id"]) == source
                and self._allowed(source, rss.utc_now()) and all(
                    configured.get(target) == self.sources[target] for target in targets))

    def enqueue(self, source_id, reason, key, mode="live", start=None, end=None, note=None, entries=None, target_url=None):
        if source_id not in self.sources:
            raise rss.CollectionError("未知来源 ID")
        source = self.sources[self.catalogue_managers.get(source_id,source_id)]
        now = rss.utc_now()
        with rss.project_control.managed_work(self.collector.gate) as allowed:
            if not allowed:
                return {"source_id": source_id, "status": "blocked", "reason": "project_paused"}
            with self.transaction():
                return self._enqueue(source, reason, key, mode, start, end, note, entries, now, target_url)

    def _enqueue(self, source, reason, key, mode, start, end, note, entries, now, target_url=None):
        identity = self.identity(source)
        index = source.get("format") == "xinhua_index"
        if target_url is not None:
            if index and rss.XINHUA_EDITION.fullmatch(target_url):
                pass
            elif (source.get("format") != "official_news_index"
                  or not self._news_record(source, target_url)):
                raise rss.CollectionError("原文任务地址未绑定已入库的发布机构目录记录")
        if index and (start is not None or end is not None or mode == "push"):
            raise rss.CollectionError("新华社目录索引仅支持按已发布期次检查")
        if source.get("format") == "ithome_archive" and mode not in ("live", "baseline"):
            raise rss.CollectionError("IT之家归档仅检查当天或前一天的公开新闻")
        prior = self.db.execute("""SELECT job FROM dispatch_triggers WHERE project=? AND source=?
          AND trigger_key=?""", (*identity, key)).fetchone()
        if prior:
            return {"job_id": prior[0], "status": "duplicate"}
        state = self._state(source, now)
        if not self._allowed(source, now) or state["blocked"]:
            return {"source_id": source["source_id"], "status": "blocked",
                    "reason": state["blocked"] or "project_or_source_inactive"}
        if source.get("json_shape") == "authorized_delivery" and (mode != "push" or entries is None):
            return {"source_id": source["source_id"], "status": "blocked", "reason": "delivery_file_required"}
        targeted = reason in TARGETED_CHECKS
        if targeted and self.db.execute("""SELECT 1 FROM source_requests
          WHERE project_id=? AND source_id=? AND requested_at>? LIMIT 1""",
          (*identity, shift(now, -7200))).fetchone():
            return {"source_id": source["source_id"], "status": "checked_recently"}
        merge_states = ("('pending','waiting','running')" if reason == "scheduled" or targeted
                        else "('pending','waiting')")
        match = self.db.execute(f"""SELECT id FROM dispatch_jobs WHERE project=? AND source=? AND config=?
          AND (mode=? OR (?='live' AND mode='baseline')
               OR (?='baseline' AND ?='scheduled' AND mode='live')) AND status IN {merge_states} AND staged IS NULL
          AND window_start IS ? AND window_end IS ? AND target_url IS ? ORDER BY created,id LIMIT 1""",
          (*identity, source["config_version"], mode, mode, mode, reason, start, end, target_url)).fetchone()
        # A complete push carries its own payload and must retain that payload.
        if match and entries is None and mode != "push":
            job_id = match[0]
            if targeted:
                self.db.execute("""UPDATE dispatch_jobs SET reason=?,due=MIN(due,?)
                  WHERE id=? AND status IN ('pending','waiting') AND attempts=0
                  AND reason NOT IN ('change','recovery','watch_event','targeted_check')""", (reason,now,job_id))
            elif reason in ("change", "recovery"):
                due = shift(now, self.policy["merge_seconds"]) if reason == "change" else now
                self.db.execute("""UPDATE dispatch_jobs SET reason=?,
                  due=CASE WHEN attempts=0 THEN MIN(due,?) ELSE due END
                  WHERE id=?""",(reason,due,job_id))
            status = "merged"
        else:
            waiting = self.db.execute("""SELECT COUNT(*) FROM dispatch_jobs WHERE project=?
              AND status IN ('pending','waiting','running')""", (self.project,)).fetchone()[0]
            if waiting >= self.policy["queue_capacity"]:
                if reason == "change":
                    self._gap(source["source_id"], shift(now, -1), now, "push_queue_full", now)
                self._alert("", "queue_capacity", "队列达到硬上限，延后新拉取", now)
                return {"source_id": source["source_id"], "status": "queue_full"}
            due = shift(now, self.policy["merge_seconds"]) if reason == "change" and entries is None else now
            job_id = uuid.uuid4().hex
            payload = json.dumps({"entries": entries, "fetched": now, "bytes": 0}, ensure_ascii=False) if entries is not None else None
            self.db.execute("""INSERT INTO dispatch_jobs(id,project,source,config,mode,reason,operator_note,
              status,created,due,deadline,window_start,window_end,staged,target_url)
              VALUES(?,?,?,?,?,?,?,'pending',?,?,?,?,?,?,?)""", (job_id, *identity, source["config_version"],
              mode, reason, note, now, due, shift(now, self.policy["recovery_seconds"]), start, end, payload, target_url))
            status = "queued"
        self.db.execute("INSERT INTO dispatch_triggers VALUES(?,?,?,?,?,?)", (*identity, key, reason, job_id, now))
        return {"job_id": job_id, "status": status, "source_id": source["source_id"]}

    def notify(self, source_id, event_id, file=None):
        source = self.sources.get(source_id)
        if not source or not source.get("trusted_local_push"):
            raise rss.CollectionError("该来源尚未启用经授权的本地推送入口")
        delivery = source.get("json_shape") == "authorized_delivery"
        if delivery and not self._allowed(source, rss.utc_now()):
            return {"source_id": source_id, "status": "blocked", "reason": "project_or_source_inactive"}
        entries = None
        if file is not None:
            try:
                descriptor = os.open(file, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                with os.fdopen(descriptor, "rb") as handle:
                    if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                        raise rss.CollectionError("推送来源须为本地普通文件")
                    body = handle.read(self.settings["max_feed_bytes"] + 1)
            except OSError:
                raise rss.CollectionError("无法读取本地推送文件") from None
            if len(body) > self.settings["max_feed_bytes"]:
                raise rss.CollectionError("推送内容超出字节上限")
            entries = rss.parse_snapshot(body, source, event_id)
        return self.enqueue(source_id, "change", "event:" + event_id, "push" if entries is not None else "live", entries=entries)

    def _news_record(self, source, url):
        if (url == source["url"] or rss.normalized_url(url, source, source.get("article_hosts", [])) != url):
            return None
        return self.db.execute("""SELECT * FROM raw_signals
            WHERE project_id=? AND source_id=? AND canonical_url=?
              AND source_config_version=? AND published_date IS NOT NULL""",
            (*self.identity(source), url, source["config_version"])).fetchone()

    def _queue_news_detail(self, source, now):
        # Each detail lookup is a separate request in the existing quota ledger.
        # At most one new lookup per source per rolling day.
        existing = self.db.execute("""SELECT * FROM dispatch_jobs WHERE project=? AND source=?
                AND reason='news_detail' AND (created>? OR status IN ('pending','waiting','running'))
                ORDER BY created DESC LIMIT 1""", (*self.identity(source), shift(now, -DAY))).fetchone()
        if existing:
            # Priority sources may use their own spare lane for a single fresh original-detail lookup.
            # Reconsider a quota-deferred first attempt; never accelerate a retry.
            if (existing["status"] == "waiting" and not existing["attempts"] and existing["due"] > now
                    and self._budget_lane(source, existing, now) == "priority"):
                wait_until, _, _, _ = self._request_ready_at(source, existing, now)
                if wait_until < existing["due"]:
                    self.db.execute("UPDATE dispatch_jobs SET due=? WHERE id=?", (wait_until, existing["id"]))
            return
        candidates = self.db.execute("""SELECT canonical_url,id FROM raw_signals
            WHERE project_id=? AND source_id=? AND source_config_version=?
              AND source_published_at IS NULL AND canonical_url<>? AND published_date BETWEEN ? AND ?
            ORDER BY published_date DESC,id DESC LIMIT 5""",
            (*self.identity(source), source["config_version"], source["url"], shift(now, -36 * 3600)[:10], now[:10]))
        for row in candidates.fetchall():
            key = "news-detail:" + source["config_version"] + ":" + str(row["id"])
            if self.db.execute("""SELECT 1 FROM dispatch_triggers WHERE project=? AND source=?
                    AND trigger_key=?""", (*self.identity(source), key)).fetchone():
                continue
            self._enqueue(source, "news_detail", key, "live", None, None,
                          "官方目录只提供日期，读取原文发布时间", None, now, row["canonical_url"])
            break

    def _request_wait_policy(self, now):
        policy = {key: self.policy.get(key) for key in (
            "project_request_limit", "global_request_limit", "scope_request_limit",
            "scope_request_limits", "reserved_requests", "routine_pacing_window_hours",
        )}
        for key in ("max_requests_per_day", "minimum_request_interval_seconds"):
            policy[key] = self.settings[key]
        policy["source_request_limits"] = {sid: self._request_limit(source) for sid, source in self.sources.items()}
        if self._extra_active(now):
            for key in ("priority_requests", "hotspot_requests", "priority_sources", "first_run_priority_sources"):
                policy[key] = self.trial.get(key)
        return hashlib.sha256(json.dumps(policy, sort_keys=True).encode("utf-8")).hexdigest()

    def _refresh_request_waits(self, now):
        policy = self._request_wait_policy(now)
        # A first attempt in waiting state can predate the request-wait marker.
        # A legacy retry may still be in failure backoff and keeps its recorded due time.
        jobs = self.db.execute("""SELECT j.* FROM dispatch_jobs j JOIN dispatch_state s
            ON s.project=j.project AND s.source=j.source AND s.config=j.config
            WHERE j.project=? AND j.status='waiting' AND j.due>? AND j.staged IS NULL
              AND s.blocked IS NULL AND (j.request_wait_policy<>?
                OR (j.request_wait_policy IS NULL AND j.attempts=0 AND j.error IS NULL))""",
            (self.project, now, policy)).fetchall()
        for job in jobs:
            source = self.sources.get(job["source"])
            if (not source or source["source_id"] in self.catalogue_managers
                    or source["config_version"] != job["config"] or not self._allowed(source, now)):
                continue
            due, recovery_at, _, _ = self._request_ready_at(source, job, now)
            deadline = job["deadline"]
            if recovery_at and recovery_at >= deadline:
                deadline = shift(recovery_at, self.policy["recovery_seconds"])
            self.db.execute("UPDATE dispatch_jobs SET due=?,deadline=?,request_wait_policy=? WHERE id=?",
                            (due, deadline, policy, job["id"]))

    def _poll_mode(self, source, state):
        prior = self.db.execute("SELECT last_success_at FROM source_health WHERE project_id=? AND source_id=?",
                                self.identity(source)).fetchone()
        return "live" if state["coverage_end"] or (prior and prior[0]) else "baseline"

    def _queue_continuous_poll(self, now, resumed):
        continuous = self.policy.get("continuous_poll")
        if not continuous:
            return
        if not resumed:
            last = self.db.execute("""SELECT r.requested_at,j.error FROM source_requests r
                LEFT JOIN dispatch_requests d ON d.request_id=r.id
                LEFT JOIN dispatch_jobs j ON j.id=d.job_id
                WHERE r.project_id=? AND r.requested_at>?
                ORDER BY r.requested_at DESC,r.id DESC LIMIT 1""",
                (self.project, shift(now, -continuous["gap_seconds"]))).fetchone()
            if last:
                # A failed network attempt should not restart the full idle window.
                retry_cutoff = shift(now, -self.settings["retry_delays_seconds"][-1])
                if last["error"] != "temporary_failure" or last["requested_at"] > retry_cutoff:
                    return
        due_jobs = self.db.execute("""SELECT j.* FROM dispatch_jobs j JOIN dispatch_state s
            ON s.project=j.project AND s.source=j.source AND s.config=j.config
            WHERE j.project=? AND j.status IN ('pending','waiting') AND j.due<=?
              AND j.staged IS NULL AND j.attempts<? AND s.blocked IS NULL""",
            (self.project, now, self.settings["max_attempts"])).fetchall()
        ready = False
        for job in due_jobs:
            source = self.sources[job["source"]]
            due, recovery_at, _, _ = self._request_ready_at(source, job, now)
            if due <= now:
                ready = True
            else:
                self._wait_for_request(job, due, recovery_at, now)
        if ready:
            return

        last_requests = dict(self.db.execute("""SELECT source_id, MAX(requested_at) FROM source_requests
            WHERE project_id=? AND requested_at>? GROUP BY source_id""", (self.project, shift(now, -DAY))))
        for sid in sorted(continuous["sources"], key=lambda key: last_requests.get(key, "")):
            source = self.sources.get(sid)
            if not source or source.get("format", "rss") not in ("rss", "json"):
                continue
            state = self._state(source, now)
            if (not self._allowed(source, now) or not source.get("poll_enabled", True) or state["blocked"]
                    or sid in self.catalogue_managers
                    or self.db.execute("""SELECT 1 FROM dispatch_jobs WHERE project=? AND source=?
                          AND status IN ('pending','waiting','running') LIMIT 1""", self.identity(source)).fetchone()):
                continue
            mode = self._poll_mode(source, state)
            proposal = {"reason": "scheduled", "mode": mode, "attempts": 0, "target_url": None}
            due, _, _, _ = self._request_ready_at(source, proposal, now)
            if due > now:
                continue
            result = self._enqueue(source, "scheduled", "continuous:" + now, mode, None, None,
                                   "自动续采", None, now)
            if result["status"] == "queued":
                self.db.execute("UPDATE dispatch_state SET next_due=? WHERE project=? AND source=?",
                                (shift(now, self._window(source)), *self.identity(source)))
            return

    def _prepare(self, now, *, startup=False):
        with self.transaction():
            previous = self.db.execute("SELECT heartbeat FROM dispatch_runtime WHERE project=?",
                                       (self.project,)).fetchone()
            resumed = startup or bool(previous and previous[0]
                                      and previous[0] <= shift(now, -RESUME_HEARTBEAT_SECONDS))
            self.db.execute("""INSERT INTO dispatch_runtime(project,heartbeat) VALUES(?,?)
              ON CONFLICT(project) DO UPDATE SET heartbeat=excluded.heartbeat""", (self.project, now))
            self.db.execute("""UPDATE dispatch_jobs SET status='waiting',token=NULL,lease_until=NULL
              WHERE project=? AND status='running' AND (lease_until<=? OR ?)""", (self.project, now, startup))
            # A scheduled feed fetch uses the available snapshot when it runs. Preserve
            # its bounded retry allowance if capacity only returns after the old deadline.
            polls_past_deadline = self.db.execute("""SELECT id,source,mode,due FROM dispatch_jobs WHERE project=?
              AND status IN ('pending','waiting')
              AND ((mode='baseline' AND reason IN ('scheduled','recovery')) OR (mode='live' AND reason='scheduled'))
              AND (attempts=0 OR (attempts<? AND error IN ('temporary_failure','source_rate_limited')))
              AND staged IS NULL AND target_url IS NULL
              AND window_start IS NULL AND window_end IS NULL AND deadline<=?""",
              (self.project, self.settings["max_attempts"], now)).fetchall()
            self.db.executemany("UPDATE dispatch_jobs SET deadline=? WHERE id=?", (
                (shift(max(now, poll["due"]), self.policy["recovery_seconds"]), poll["id"])
                for poll in polls_past_deadline
                if poll["mode"] == "baseline" or self.sources.get(poll["source"], {}).get("format") != "ithome_archive"
            ))
            self.db.execute("""UPDATE dispatch_jobs SET status='failed',error='recovery_deadline',finished=?,staged=NULL
              WHERE project=? AND status IN ('pending','waiting') AND deadline<=?""", (now, self.project, now))
            for job in self.db.execute("""SELECT * FROM dispatch_jobs WHERE project=? AND status='failed'
                AND finished=? AND error='recovery_deadline'""", (self.project, now)):
                self._gap(job["source"], job["window_start"] or job["created"], now, job["error"], now)
                self._alert(job["source"], "task_failed", job["error"], now)
            self._refresh_request_waits(now)
            runtime = self.db.execute("SELECT * FROM dispatch_runtime WHERE project=?", (self.project,)).fetchone()
            size = self.db.execute("""SELECT COUNT(*) FROM dispatch_jobs WHERE project=?
              AND status IN ('pending','waiting','running')""", (self.project,)).fetchone()[0]
            aged = self.db.execute("""SELECT 1 FROM dispatch_jobs WHERE project=? AND status IN ('pending','waiting')
              AND mode IN ('live','push') AND due<=? AND created<=? LIMIT 1""",
              (self.project, now, shift(now, -self.policy["queue_age_seconds"]))).fetchone()
            percent = size * 100 / self.policy["queue_capacity"]
            pressure = runtime["backpressure"]
            below = runtime["below_since"]
            if percent >= self.policy["queue_high_percent"] or aged:
                pressure, below = 1, None
            elif pressure and percent < self.policy["queue_low_percent"]:
                below = below or now
                if now >= shift(below, self.policy["queue_clear_seconds"]):
                    pressure, below = 0, None
            else:
                below = None
            self.db.execute("UPDATE dispatch_runtime SET backpressure=?,below_since=? WHERE project=?",
                            (pressure, below, self.project))
            self._alert("", "queue_backpressure", "队列已优先处理实时/已接收任务" if pressure else None, now)
            if size < self.policy["queue_capacity"]:
                self._alert("", "queue_capacity", None, now)
            for row in self.db.execute("""SELECT DISTINCT source FROM dispatch_jobs WHERE project=?
                AND status IN ('pending','waiting')""",(self.project,)):
                if row["source"] not in self.sources:
                    self.db.execute("""UPDATE dispatch_jobs SET status='blocked',error='source_removed',finished=?,staged=NULL
                      WHERE project=? AND source=? AND status IN ('pending','waiting')""",
                      (now,self.project,row["source"]))
            extra_active = self._extra_active(now)
            for source in sorted(self.sources.values(), key=self._source_region_rank):
                state = self._state(source, now)
                identity = self.identity(source)
                self.db.execute("""UPDATE dispatch_jobs SET status='superseded',finished=?,staged=NULL
                   WHERE project=? AND source=? AND config<>? AND status IN ('pending','waiting')""",
                   (now,*identity,source["config_version"]))
                if source["source_id"] in self.catalogue_managers:
                    self.db.execute("""UPDATE dispatch_jobs SET status='superseded',finished=?,staged=NULL
                       WHERE project=? AND source=? AND status IN ('pending','waiting')""",(now,*identity))
                    continue
                if not self._allowed(source, now):
                    self.db.execute("""UPDATE dispatch_jobs SET status='blocked',finished=?,error='source_inactive',staged=NULL
                       WHERE project=? AND source=? AND status IN ('pending','waiting')""",(now,*identity))
                    continue
                if (source.get("format") == "official_news_index" and source.get("poll_enabled", True)
                        and not state["blocked"]):
                    self._queue_news_detail(source, now)
                if (extra_active and not state["blocked"]
                        and source["source_id"] in self.trial.get("first_run_priority_sources", [])):
                    waiting = self.db.execute("""SELECT * FROM dispatch_jobs WHERE project=? AND source=?
                        AND status='waiting' AND reason='scheduled' AND mode='baseline' AND attempts=0
                        AND due>? AND staged IS NULL""", (*identity, now))
                    for job in waiting.fetchall():
                        if self._first_priority_check(source, job) and self._budget_lane(source, job, now) == "priority":
                            due, _, _, _ = self._request_ready_at(source, job, now)
                            if due < job["due"]:
                                self.db.execute("UPDATE dispatch_jobs SET due=? WHERE id=?", (due, job["id"]))
                if not source.get("poll_enabled", True) or state["blocked"] or state["next_due"] > now:
                    continue
                recovery_at = self._recovery_at(source, now)
                if recovery_at and recovery_at > now:
                    continue
                mode = self._poll_mode(source, state)
                priority = extra_active and self._priority_check(source, {"reason": "scheduled", "mode": mode, "attempts": 0})
                if pressure and not priority:
                    continue
                result = self._enqueue(source, "scheduled", "schedule:" + source["config_version"] + ":" + state["next_due"],
                                       mode, None, None, None, None, now)
                if result["status"] in ("queued","merged","duplicate"):
                    if self.trial and source["source_id"] in self.trial["priority_sources"]:
                        self.db.execute("""UPDATE dispatch_jobs SET poll_due=COALESCE(poll_due,?)
                          WHERE id=? AND status IN ('pending','waiting','running')""",
                          (state["next_due"], result["job_id"]))
                    self.db.execute("UPDATE dispatch_state SET next_due=? WHERE project=? AND source=?",
                                    (shift(now, self._window(source)), *identity))
            self._queue_continuous_poll(now, resumed)
            return pressure

    def _claim(self, source, job_id, token, now):
        identity = self.identity(source)
        state = self._state(source, now)
        if not self._allowed(source, now) or state["blocked"]:
            return None
        job = self.db.execute("""SELECT * FROM dispatch_jobs WHERE id=? AND project=? AND source=?
          AND config=? AND status IN ('pending','waiting') AND due<=?""",
          (job_id,*identity,source["config_version"],now)).fetchone()
        if not job:
            return None
        active = list(self.db.execute("""SELECT j.project,j.source,s.scope FROM dispatch_jobs j JOIN dispatch_state s
          ON s.project=j.project AND s.source=j.source WHERE j.status='running' AND j.lease_until>?""", (now,)))
        if len(active) >= self.policy["global_concurrency"] or sum(row["project"] == self.project for row in active) >= self.policy["project_concurrency"]:
            return None
        if any((row["project"], row["source"]) == identity for row in active):
            return None
        if any(row["scope"] == self.scope(source) for row in active):
            return None
        self.db.execute("UPDATE dispatch_jobs SET status='running',token=?,lease_until=? WHERE id=?",
                        (token, shift(now, self.policy["lease_seconds"]), job_id))
        return job

    def _request_ready_at(self, source, job, now):
        identity = self.identity(source)
        state = self._state(source, now)
        scope = self.scope(source)
        scope_last = self.db.execute("""SELECT MAX(r.requested_at) FROM source_requests r JOIN dispatch_requests d
          ON d.request_id=r.id WHERE d.scope=?""", (scope,)).fetchone()[0]
        scope_hold = self.db.execute("""SELECT MAX(until) FROM dispatch_scope_holds WHERE scope=?""",
                                     (scope,)).fetchone()[0]
        delay = [value for value in (state["cooldown"], scope_hold) if value and value > now]
        if scope_last:
            delay.append(shift(scope_last, self.settings["minimum_request_interval_seconds"]))
        recovery_at = self._recovery_at(source, now)
        if recovery_at:
            delay.append(recovery_at)
        lane = self._budget_lane(source, job, now)
        source_limit = self._request_limit(source)
        if (not job["target_url"] and job["reason"] not in ("change", "recovery")
                and not (job["mode"] in ("live","baseline") and job["attempts"])):
            source_limit -= min(source_limit - 1, self.policy["reserved_requests"], (source_limit + 3) // 4)
        project_limit, global_limit = self._total_caps(now)
        scope_limit = self.policy.get("scope_request_limits", {}).get(scope, self.policy["scope_request_limit"])
        budgets = [
            ("r.project_id=? AND r.source_id=?", identity, source_limit),
            ("r.project_id=?", (self.project,), project_limit),
            ("1=1", (), global_limit),
            ("r.id IN (SELECT request_id FROM dispatch_requests WHERE scope=?)", (scope,), scope_limit),
        ]
        if self._extra_active(now):
            lane_condition = self._lane_condition(lane)
            budgets.append((lane_condition, (), self._lane_cap(lane)))
            if lane == "routine":
                budgets.append(("r.project_id=? AND " + lane_condition, (self.project,), self.policy["project_request_limit"]))
        for condition, values, cap in budgets:
            release = self._budget_release(condition, values, cap, now)
            if release:
                delay.append(release)
        if lane == "routine":
            pacing = self.routine_pacing(now)
            if pacing and pacing["next_capacity_at"]:
                delay.append(pacing["next_capacity_at"])
        return max(delay, default=now), recovery_at, scope, lane

    def _wait_for_request(self, job, due, recovery_at, now):
        deadline = job["deadline"]
        if recovery_at and recovery_at >= deadline:
            deadline = shift(recovery_at, self.policy["recovery_seconds"])
        self.db.execute("""UPDATE dispatch_jobs SET status='waiting',due=?,deadline=?,token=NULL,
          lease_until=NULL,request_wait_policy=? WHERE id=?""",
            (due, deadline, self._request_wait_policy(now), job["id"]))

    def _reserve(self, source, job, now):
        identity = self.identity(source)
        wait_until, recovery_at, scope, lane = self._request_ready_at(source, job, now)
        if wait_until > now:
            self._wait_for_request(job, wait_until, recovery_at, now)
            return False
        request = self.db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                  (*identity, now))
        self.db.execute("""INSERT INTO dispatch_requests(request_id,scope,budget_lane,job_id) VALUES(?,?,?,?)""",
                        (request.lastrowid, scope, lane, job["id"]))
        self.db.execute("UPDATE dispatch_jobs SET attempts=attempts+1,request_wait_policy=NULL WHERE id=?",
                        (job["id"],))
        return True

    def _owned(self, job_id, token, now):
        job = self.db.execute("""SELECT * FROM dispatch_jobs WHERE id=? AND token=? AND status='running'
          AND lease_until>?""", (job_id,token,now)).fetchone()
        if job is None:
            raise rss.CollectionError("执行租约已失效")
        return job

    def _finish(self, job, source, result, now, status="done"):
        self.db.execute("""UPDATE dispatch_jobs SET status=?,finished=?,error=?,result=?,staged=NULL,
          token=NULL,lease_until=NULL WHERE id=?""", (status,now,result.get("error"),json.dumps(result,ensure_ascii=False),job["id"]))
        if status != "done":
            self._gap(source["source_id"], job["window_start"] or job["created"], job["window_end"] or now,
                      result["error"], now)

    def _failure(self, source, job, exc, now):
        identity = self.identity(source)
        code = getattr(exc, "code", None)
        state = self._state(source, now)
        wait = None
        # Never record request URLs, response text, or provider-supplied reason strings.
        detail = ("API 业务限流" if isinstance(exc, rss.ProviderRateLimitError) else
                  "HTTP " + str(code) if isinstance(code, int) else
                  str(exc) if isinstance(exc, rss.CollectionError) else type(exc).__name__)
        if isinstance(exc, urllib.error.URLError) and not isinstance(code, int):
            if isinstance(exc.reason, ssl.SSLCertVerificationError):
                detail = "TLS 证书验证失败"
            elif isinstance(exc.reason, socket.gaierror):
                detail = "DNS 解析失败"
            elif isinstance(exc.reason, TimeoutError):
                detail = "连接超时"
        if code == 429:
            error = "source_rate_limited"
            headers = getattr(exc, "headers", None)
            raw = headers.get("Retry-After", "") if headers else ""
            if raw.isascii() and raw.isdigit() and len(raw) <= 9:
                wait = shift(now, int(raw))
            else:
                wait = rss.parse_published(raw)
            streak = state["rate_streak"] + 1
            wait = max(wait or shift(now, min(14400, 1800 * (2 ** min(streak - 1, 3)))),
                       shift(now, self.settings["minimum_request_interval_seconds"]))
            self.db.execute("UPDATE dispatch_state SET cooldown=?,rate_streak=? WHERE project=? AND source=?",
                            (wait,streak,*identity))
            self.db.execute("""INSERT INTO dispatch_scope_holds VALUES(?,?)
              ON CONFLICT(scope) DO UPDATE SET until=MAX(until,excluded.until)""", (self.scope(source),wait))
            self._alert(source["source_id"],error,"限流恢复时间 " + wait,now)
        elif code in (401,403,404,410) or isinstance(exc,rss.CollectionError) or (code and code < 500 and code != 408):
            error = ("authorization_blocked" if code in (401,403) or isinstance(exc,rss.CredentialError)
                     else "source_invalid")
            if not job["target_url"]:
                self.db.execute("UPDATE dispatch_state SET blocked=? WHERE project=? AND source=?", (error,*identity))
                self._alert(source["source_id"],error,detail,now)
        else:
            error = "temporary_failure"
            delays = self.settings["retry_delays_seconds"]
            index = min(max(0, job["attempts"] - 1), len(delays) - 1)
            wait = shift(now, delays[index] + random.randint(0, self.policy["retry_jitter_seconds"]))
        final = not wait or wait >= job["deadline"] or job["attempts"] >= self.settings["max_attempts"]
        self.collector._store_run(source, job["created"], now, zero_counts(), "failed",
                                  {"code":error,"detail":detail})
        if final:
            self._finish(job,source,{"error":error,"attempts":job["attempts"]},now,"failed")
            edition = rss.XINHUA_EDITION.fullmatch(job["target_url"] or "")
            self._alert(source["source_id"],f"edition_{edition[1]}_failed" if edition else "task_failed",
                        detail if edition else error,now)
        else:
            self.db.execute("""UPDATE dispatch_jobs SET status='waiting',due=?,error=?,token=NULL,lease_until=NULL
              WHERE id=?""",(wait,error,job["id"]))

    def _stage(self, source, job, validators, now):
        if source.get("format") == "official_news_index" and job["target_url"]:
            row = self._news_record(source, job["target_url"])
            if row is None:
                raise rss.CollectionError("官方目录原文记录已失效")
            article = dict(source, url=job["target_url"], format="html_article")
            body, _, _ = read_snapshot(article, self.settings, {})
            fetched = rss.utc_now()
            published = rss.parse_official_article_timestamp(body, row["published_date"], fetched)
            return {"published": published, "fetched": fetched, "bytes": len(body)}
        if source.get("format") == "xinhua_index":
            return self._stage_catalogue(source, job, validators)
        if source.get("format") == "ithome_archive":
            local_day = datetime.fromisoformat(job["created"]).astimezone(rss.ITHOME_TZ).date()
            day = local_day + timedelta(days=source["archive_day_offset"])
            source = {**source, "url": f"{rss.ITHOME_ARCHIVE}{day.isoformat()}.html"}
            validators = {}
        credential = (self.collector.config_path.resolve().parent / "credentials",) if source.get("credential") else ()
        try:
            body, etag, modified = read_snapshot(source, self.settings, validators, *credential)
        except urllib.error.HTTPError as exc:
            if source.get("format") != "ithome_archive" or exc.code != 404:
                raise
            if exc.fp is not None:
                exc.close()
            raise rss.TemporarySourceError("IT之家指定日期新闻归档尚未就绪") from None
        entries = None if body is None else rss.parse_snapshot(body, source)
        return {"entries":entries,"etag":etag,"modified":modified,
                "window_end":now,"fetched":rss.utc_now(),"bytes":len(body or b"")}

    def _stage_catalogue(self, source, job, validators):
        address = job["target_url"]
        if address and not rss.XINHUA_EDITION.fullmatch(address):
            raise rss.CollectionError("期次地址超出新华社公开目录范围")
        request_source = dict(source, url=address) if address else source
        body, etag, modified = read_snapshot(request_source, self.settings, {} if address else validators)
        payload = {"etag":etag,"modified":modified,"fetched":rss.utc_now(),"bytes":len(body or b"")}
        if not address:
            payload["editions"] = None if body is None else rss.catalogue_editions(body, source)
        else:
            rows = rss.catalogue_rows(body)
            destinations = (self.sources[sid] for sid in source["catalogue_targets"])
            payload["routed_entries"] = {
                target["source_id"]:rss.catalogue_entries(rows,target,address,rss.XINHUA_PUBLISHERS[target["platform_id"]])
                for target in destinations}
        return payload

    def _save_catalogue(self, source, job, now):
        payload = json.loads(job["staged"])
        identity = self.identity(source)
        totals = zero_counts()
        result = {"job_id":job["id"],"source_id":source["source_id"],"status":"success", "attempts":job["attempts"]}
        edition = rss.XINHUA_EDITION.fullmatch(job["target_url"] or "")
        if edition:
            routed = {}
            for sid, entries in payload["routed_entries"].items():
                destination = self.sources[sid]
                if not self._allowed(destination, now) or not entries:
                    continue
                limit = min(destination.get("max_items_per_run",self.settings["max_items_per_source"]),
                            self.settings["max_items_per_source"])
                accepted = []
                for entry in entries[:limit]:
                    prior = self.collector._existing_entry(destination, entry)
                    prior_edition = rss.XINHUA_EDITION.fullmatch(prior["evidence_url"] or "") if prior else None
                    if not prior_edition or int(prior_edition[1]) <= int(edition[1]):
                        accepted.append(entry)
                counts = self.collector._store_entries(destination,accepted,payload["fetched"])
                counts["duplicates"] += min(len(entries),limit) - len(accepted)
                counts["filtered"] += max(0,len(entries)-limit)
                counts["items_read"] = len(entries)
                self.collector._store_run(destination,job["created"],now,counts,"success",feed_bytes=payload["bytes"])
                routed[sid] = counts
                totals = {key:totals[key]+counts[key] for key in totals}
            result.update(edition=int(edition[1]),routed=routed,not_modified=False)
            self._alert(source["source_id"],f"edition_{edition[1]}_failed",None,now)
        else:
            addresses = payload["editions"]
            queued = [self._enqueue(source,"edition",f"edition:{source['config_version']}:{url}","live",
                                    None,None,None,None,now,url) for url in addresses or ()]
            complete = all(row["status"] in ("queued","merged","duplicate") for row in queued)
            if addresses is not None:
                self.db.execute("UPDATE dispatch_state SET etag=?,modified=? WHERE project=? AND source=?",
                                (payload["etag"] if complete else None,payload["modified"] if complete else None,*identity))
            self.db.execute("UPDATE dispatch_state SET next_due=? WHERE project=? AND source=?",
                            (shift(now,self._window(source)),*identity))
            result.update(not_modified=addresses is None, editions_seen=len(addresses or ()),
                          editions_queued=sum(row["status"]=="queued" for row in queued))
            self._alert(source["source_id"],"task_failed",None,now)
        self.db.execute("UPDATE dispatch_state SET cooldown=NULL,rate_streak=0 WHERE project=? AND source=?",identity)
        self._alert(source["source_id"],"source_rate_limited",None,now)
        run_id = self.collector._store_run(source,job["created"],now,totals,"success",feed_bytes=payload["bytes"])
        result.update(run_id=run_id,**totals)
        self._finish(job,source,result,now)
        return result

    def _save_news_detail(self, source, job, now):
        payload = json.loads(job["staged"])
        row = self._news_record(source, job["target_url"])
        counts = zero_counts()
        if row and payload["published"] and not row["source_published_at"]:
            entry = {field: row[field] for field in (
                "source_object_id", "canonical_url", "title", "summary", "publisher",
                "language", "body", "published_date", "evidence_url")}
            entry["media_urls"] = json.loads(row["media_urls"] or "[]")
            entry["source_published_at"] = payload["published"]
            counts = self.collector._store_entries(source, [entry], payload["fetched"])
        run_id = self.collector._store_run(source, job["created"], now, counts, "success",
                                           feed_bytes=payload["bytes"])
        result = {"job_id": job["id"], "source_id": source["source_id"], "status": "success",
                  "run_id": run_id, "timestamp_verified": bool(payload["published"]), **counts}
        self._finish(job, source, result, now)
        return result

    def _save_batch(self, source, job, now):
        if source.get("format") == "official_news_index" and job["target_url"]:
            return self._save_news_detail(source, job, now)
        if source.get("format") == "xinhua_index":
            return self._save_catalogue(source,job,now)
        state = self._state(source, now)
        payload = json.loads(job["staged"])
        archive = source.get("format") == "ithome_archive"
        direct = source.get("format") in ("browser_article", "html_article", "ithome_archive")
        destination = source
        if archive:
            destination = {**self.sources[rss.ITHOME_RSS], "access_basis": source["access_basis"],
                           "config_version": source["config_version"]}
        mode = job["mode"]
        end = job["window_end"] or payload.get("window_end",payload["fetched"])
        coverage = state["coverage_end"]
        if not coverage:
            prior = self.db.execute("""SELECT last_success_at FROM source_health WHERE project_id=? AND source_id=?""",
                                    self.identity(source)).fetchone()
            coverage = prior[0] if prior else None
        floor = shift(end, -self.settings["lookback_days"] * 86400)
        start = job["window_start"] or floor
        if mode == "live" and coverage and not archive:
            recovery_floor = shift(end, -self.policy["max_backfill_days"] * 86400)
            recovery_start = min(coverage, recovery_floor)
            self._gap(source["source_id"], recovery_start, recovery_floor, "automatic_backfill_limit",now)
            start = job["window_start"] or max(floor,recovery_floor,shift(coverage,-self.policy["overlap_seconds"]))
        entries = payload["entries"]
        counts = zero_counts()
        totals = payload.get("totals", zero_counts())
        visible = payload.get("visible")
        snapshot = payload.get("snapshot")
        left = []
        if entries is not None:
            if "visible" not in payload:
                visible = min((entry["source_published_at"] for entry in entries if entry["source_published_at"]),
                              default=None)
                newest = max((entry["source_published_at"] for entry in entries if entry["source_published_at"]),
                             default=None)
                filtered_by = Counter()
                selected = {}
                explicit_window = job["window_start"] is not None
                direct_work = direct and not explicit_window
                profile = destination.get("intelligence", {})
                for entry in entries:
                    if profile.get("ai_only_ingestion") and not is_ai(entry, profile):
                        filtered_by["outside_ai_scope"] += 1
                        continue
                    published = entry["source_published_at"]
                    if source.get("format") == "official_news_index" and not published:
                        # Day-only records are research leads. Retain only days that can still
                        # intersect the project's 36-hour window, without inventing a timestamp.
                        day = entry.get("published_date") or ""
                        if not shift(end, -36 * 3600)[:10] <= day <= end[:10]:
                            filtered_by["date_only_outside_window"] += 1
                            continue
                    if not direct_work and mode in ("backfill","baseline") and (
                            (published and not start <= published < end)
                            or (not published and (explicit_window or "platform_id" not in source))):
                        filtered_by["outside_window" if published else "missing_publication_time"] += 1
                        continue
                    if not direct_work and mode == "live" and published and published < start:
                        filtered_by["outside_window"] += 1
                        continue
                    if (mode == "live" or archive) and published and published > end:
                        filtered_by["after_snapshot_end"] += 1
                        continue
                    if entry["source_object_id"] in selected:
                        counts["duplicates"] += 1
                        counts["items_read"] += 1
                    else:
                        selected[entry["source_object_id"]] = entry
                counts["filtered"] = sum(filtered_by.values())
                snapshot = {"received": len(entries), "newest_published_at": newest,
                            "filtered_by": dict(filtered_by)}
                entries = list(selected.values())
            limit = min(source.get("max_items_per_run",self.settings["max_items_per_source"]),
                        self.settings["max_items_per_source"])
            batch = []
            for entry in entries[:limit]:
                stored = self.collector._existing_entry(destination, entry)
                # Archive entries are metadata only. Preserve any richer copy already collected via RSS.
                if stored and (archive or stored["last_collected_at"] > payload["fetched"]):
                    counts["duplicates"] += 1
                    if archive:
                        counts["items_read"] += 1
                    continue
                if (stored and source.get("format") == "official_news_index"
                        and not entry["source_published_at"] and stored["source_published_at"]
                        and entry.get("published_date") == stored["published_date"]):
                    entry["source_published_at"] = stored["source_published_at"]
                batch.append(entry)
            for key, value in self.collector._store_entries(destination,batch,payload["fetched"]).items():
                counts[key] += value
            left = entries[limit:]
            latest = max((entry["source_published_at"] for entry in batch if entry["source_published_at"]),default="")
            payload["latest"] = max(payload.get("latest",""),latest)
        totals = {key: totals[key] + counts[key] for key in totals}
        if left:
            payload.update(entries=left,visible=visible,totals=totals,snapshot=snapshot)
            self.db.execute("""UPDATE dispatch_jobs SET status='pending',staged=?,due=?,window_start=?,window_end=?,
              token=NULL,lease_until=NULL WHERE id=?""",(json.dumps(payload,ensure_ascii=False),now,start,end,job["id"]))
            return {"job_id":job["id"],"status":"batch_saved","remaining":len(left)}
        identity = self.identity(source)
        if mode != "push" and not direct:
            visible = state["visible_from"] if entries is None else visible
            required = start if mode in ("baseline","backfill") else max(start,coverage or start)
            if not visible or visible > required:
                reason = ("rss_history_not_visible" if source.get("format", "rss") == "rss"
                          else "snapshot_history_not_visible")
                self._gap(source["source_id"], required, min(visible or end, end), reason, now)
            if mode in ("live","baseline"):
                self.db.execute("""UPDATE dispatch_state SET next_due=?, coverage_end=MAX(COALESCE(coverage_end,''),?),
                  visible_from=?,etag=?,modified=?,cooldown=NULL,rate_streak=0 WHERE project=? AND source=?""",
                  (shift(now,self._window(source)),end,visible,state["etag"] if entries is None else payload["etag"],
                   state["modified"] if entries is None else payload["modified"],*identity))
                self.db.execute("""INSERT INTO source_state(project_id,source_id,cursor_published_at)
                  VALUES(?,?,?) ON CONFLICT(project_id,source_id) DO UPDATE SET cursor_published_at=
                  MAX(COALESCE(source_state.cursor_published_at,''),COALESCE(excluded.cursor_published_at,''))
                  """,(*identity,payload.get("latest") or None))
            if visible and visible < end:
                self.db.execute("""UPDATE dispatch_gaps SET resolved=? WHERE project=? AND source=? AND resolved IS NULL
                  AND start>=? AND end<=?""",(now,*identity,max(visible,start),end))
        if direct:
            self.db.execute("""UPDATE dispatch_state SET next_due=?,cooldown=NULL,rate_streak=0,etag=?,modified=?
              WHERE project=? AND source=?""", (shift(now,self._window(source)),
                state["etag"] if entries is None else payload["etag"],
                state["modified"] if entries is None else payload["modified"],*identity))
        run_id = self.collector._store_run(source,job["created"],now,totals,"success",feed_bytes=payload["bytes"])
        self.db.execute("UPDATE source_runs SET window_start=?,window_end=? WHERE id=?",(start,end,run_id))
        result = {"job_id":job["id"],"source_id":source["source_id"],"status":"success","run_id":run_id,
                  "not_modified":entries is None,"attempts":job["attempts"],**totals}
        if snapshot is not None:
            result["snapshot"] = snapshot
        self._finish(job,source,result,now)
        for kind in ("task_failed","source_rate_limited"):
            if mode == "live":
                self._alert(source["source_id"],kind,None,now)
        return result

    def _execute(self, source, job_id):
        token = uuid.uuid4().hex
        now = rss.utc_now()
        with self.transaction():
            job = self._claim(source,job_id,token,now)
            if not job:
                return {"job_id":job_id,"status":"waiting"}
            if not self._live_config(source):
                self._finish(job,source,{"error":"configuration_changed"},now,"blocked")
                return {"job_id":job_id,"status":"blocked"}
            if not job["staged"]:
                if source.get("format") == "official_news_index" and job["target_url"]:
                    row = self._news_record(source, job["target_url"])
                    if (not row or row["source_published_at"]
                            or row["published_date"] < shift(now, -36 * 3600)[:10]):
                        result = {"job_id":job_id,"status":"skipped","reason":"date_record_expired_or_resolved"}
                        self._finish(job, source, result, now)
                        return result
                if job["attempts"] >= self.settings["max_attempts"]:
                    self._finish(job,source,{"error":"attempts_exhausted"},now,"failed")
                    self._alert(source["source_id"],"task_failed","重启后已达到请求尝试上限",now)
                    return {"job_id":job_id,"status":"failed"}
                if not self._reserve(source,job,now):
                    return {"job_id":job_id,"status":"waiting"}
                state = self._state(source,now)
                validators = {header: state[field] for header,field in
                    (("If-None-Match","etag"),("If-Modified-Since","modified")) if state[field] and job["mode"] == "live"}
        if not job["staged"]:
            try:
                payload = self._stage(source,job,validators,now)
            except (OSError, rss.http.client.HTTPException, rss.CollectionError) as exc:
                with self.transaction():
                    current = self._owned(job_id,token,rss.utc_now())
                    self._failure(source,current,exc,rss.utc_now())
                if isinstance(exc,urllib.error.HTTPError) and exc.fp is not None:
                    exc.close()
                return {"job_id":job_id,"status":"fetch_failed"}
            with self.transaction():
                self._owned(job_id,token,rss.utc_now())
                self.db.execute("UPDATE dispatch_jobs SET staged=? WHERE id=?",
                                (json.dumps(payload,ensure_ascii=False),job_id))
        with self.transaction():
            now = rss.utc_now()
            current = self._owned(job_id,token,now)
            if not self._live_config(source):
                self._finish(current,source,{"error":"configuration_changed"},now,"blocked")
                return {"job_id":job_id,"status":"blocked"}
            return self._save_batch(source,current,now)

    def tick(self, *, startup=False):
        with rss.project_control.managed_work(self.collector.gate) as allowed:
            if not allowed:
                return {"status": "paused"}
            return self._tick(startup=startup)

    def _reset_discovery_yield(self, now):
        gate = self.collector.gate
        reset = gate.state().get("lastResetAt") if gate else None
        if not reset or reset > now or reset <= shift(now, -RESET_DISCOVERY_SECONDS):
            return {}
        return dict(self.db.execute("""SELECT s.source_id,
                AVG(CASE WHEN s.status='success' THEN MIN(s.inserted,5) ELSE 0 END)
            FROM source_runs s
            WHERE s.project_id=? AND s.finished_at>=? AND s.finished_at<?
              AND NOT EXISTS (SELECT 1 FROM source_requests r WHERE r.project_id=s.project_id
                  AND r.source_id=s.source_id AND r.requested_at>=?)
            GROUP BY s.source_id HAVING SUM(s.inserted)>0""", (self.project, shift(reset, -3 * DAY), reset, reset)))

    def _tick(self, *, startup=False):
        lock_path = self.collector.db_path.with_suffix(".scheduler.lock")
        with lock_path.open("a") as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"status":"busy"}
            now = rss.utc_now()
            self._review_if_due(now)
            pressure = self._prepare(now, startup=startup)
            jobs = self.db.execute("""SELECT j.id,j.source,j.mode,j.reason,j.staged,j.attempts,j.poll_due,j.created,
                     j.window_start,j.window_end,j.target_url
              FROM dispatch_jobs j JOIN dispatch_state s ON s.project=j.project AND s.source=j.source
              WHERE j.project=? AND j.status IN ('pending','waiting') AND j.due<=? AND s.blocked IS NULL
              ORDER BY j.created,j.id""", (self.project,now)).fetchall()
            extra_active = self._extra_active(now)
            deprioritized = self.trial["deprioritized_sources"] if self.trial else ()

            def order(job):
                source = self.sources.get(job["source"], {})
                due = job["poll_due"] or job["created"]
                if job["staged"] is not None:
                    return (0,)
                poll_priority = source.get("poll_priority", 0)
                lane = self._budget_lane(source, job, now) if source and extra_active else "routine"
                if lane == "hotspot":
                    return (1, due)
                region = self._source_region_rank(source)
                live = job["mode"] == "live"
                if (poll_priority >= OFFICIAL_LAUNCH_POLL_PRIORITY
                        and source.get("intelligence", {}).get("role") == "primary"
                        and job["mode"] in ("live", "baseline")):
                    return (2, region, 0, -poll_priority, not live)
                if lane == "priority":
                    return (2, region, 1, source["source_id"] not in self.trial["priority_sources"], due)
                if due <= shift(now, -6 * 3600):
                    return (2, region, 2, due, -poll_priority, not live)
                return (2, region, 3, 1 if job["source"] in deprioritized else -poll_priority, not live)


            jobs.sort(key=order)
            batch = {}
            scopes = set()
            capacity = min(self.policy["project_concurrency"], self.policy["global_concurrency"])
            # Give one slot to discovery after reset while retaining the first normal
            # poll and all staged and targeted work ahead of it.
            recent_yield = self._reset_discovery_yield(now) if capacity > 1 else {}
            if recent_yield:
                first = next((index for index, job in enumerate(jobs) if order(job)[0] == 2), len(jobs))
                if first + 1 < min(capacity, len(jobs)):
                    scope = self.scope(self.sources[jobs[first]["source"]])
                    candidates = (index for index in range(first + 1, len(jobs))
                                  if jobs[index]["source"] in recent_yield
                                  and jobs[index]["reason"] == "scheduled" and jobs[index]["mode"] == "live"
                                  and not jobs[index]["attempts"]
                                  and self.sources[jobs[index]["source"]].get("format", "rss") in ("rss", "json")
                                  and self.scope(self.sources[jobs[index]["source"]]) != scope)
                    best = max(candidates, key=lambda index: recent_yield[jobs[index]["source"]], default=None)
                    if best is not None:
                        jobs.insert(first + 1, jobs.pop(best))
            realtime = [job for job in jobs if job["mode"] in ("live", "push") or job["staged"] is not None]
            initial = None
            prefer_initial = False
            if pressure and realtime and capacity > 1:
                # Keep received and hotspot work ahead, and reserve one available slot for
                # an overdue initial poll so sustained live traffic cannot starve new sources.
                urgent = [job for job in jobs if job["staged"] is not None or
                          (job["reason"] in TARGETED_CHECKS and order(job)[0] == 1)]
                protected = urgent or realtime[:1]
                if len(protected) < capacity:
                    protected_scopes = {self.scope(self.sources[job["source"]]) for job in protected}
                    cutoff = shift(now, -self.policy["queue_age_seconds"])
                    initial = next((job for job in jobs
                                    if job["mode"] == "baseline" and job["reason"] in ("scheduled", "recovery")
                                    and job["attempts"] < self.settings["max_attempts"] and job["created"] <= cutoff
                                    and not (job["window_start"] or job["window_end"] or job["target_url"])
                                    and job["staged"] is None
                                    and self.scope(self.sources[job["source"]]) not in protected_scopes), None)
                    if initial is not None and any(
                            self._source_region_rank(self.sources[job["source"]])
                            < self._source_region_rank(self.sources[initial["source"]])
                            for job in realtime):
                        initial = None
                    if initial is not None:
                        # Give an initial check the next routine request after ordinary work.
                        # This prevents a live worker from consuming the only newly freed request.
                        last = self.db.execute("""SELECT j.mode,j.reason FROM source_requests r
                          LEFT JOIN dispatch_requests d ON d.request_id=r.id
                          LEFT JOIN dispatch_jobs j ON j.id=d.job_id
                          WHERE r.project_id=? AND COALESCE(d.budget_lane,'routine')='routine'
                          ORDER BY r.requested_at DESC,r.id DESC LIMIT 1""", (self.project,)).fetchone()
                        routine_initial = self._budget_lane(self.sources[initial["source"]], initial, now) == "routine"
                        routine_live = any(job["staged"] is None and
                                           self._budget_lane(self.sources[job["source"]], job, now) == "routine"
                                           for job in realtime)
                        if (routine_initial and routine_live and last is not None and last["mode"] == "baseline"
                                and last["reason"] in ("scheduled", "recovery")):
                            initial = None
                        else:
                            prefer_initial = routine_initial and routine_live
                            leading = urgent if prefer_initial else protected
                            jobs = leading + [initial] + [job for job in jobs if job not in leading and job != initial]
            for job in jobs:
                source = self.sources.get(job["source"])
                if not source:
                    continue
                scope = self.scope(source)
                if source["source_id"] in batch or scope in scopes:
                    continue
                if (prefer_initial and job != initial and job["staged"] is None
                        and self._budget_lane(source, job, now) == "routine"):
                    continue
                if (pressure and realtime and not job["staged"] and job["mode"] in ("backfill","baseline")
                        and job != initial
                        and not (extra_active and (self._priority_check(source,job) or job["reason"] in TARGETED_CHECKS))):
                    continue
                batch[source["source_id"]] = job["id"]
                scopes.add(scope)
                if len(batch) == capacity:
                    break
            with ThreadPoolExecutor(max_workers=self.policy["project_concurrency"]) as pool:
                futures = [pool.submit(self._worker,source_id,job_id) for source_id,job_id in batch.items()]
                return {"status":"ok","heartbeat":now,"results":[future.result() for future in futures]}

    def _worker(self, source_id, job_id):
        collector = rss.Collector(self.collector.config_path,self.collector.db_path)
        try:
            scheduler = Scheduler(collector)
            if collector.gate and collector.gate.state()["mode"] != "running":
                return {"job_id": job_id, "status": "paused"}
            return scheduler._execute(scheduler.sources[source_id],job_id)
        finally:
            collector.close()

    def _close_recovered_source_alerts(self, source, now):
        # A later successful check of the current source configuration is recovery
        # evidence. A source that is still blocked must remain visible.
        self.db.execute("""UPDATE dispatch_alerts SET closed=?,updated=?
          WHERE project=? AND source=? AND closed IS NULL
          AND kind IN ('task_failed','source_invalid','authorization_blocked')
          AND NOT EXISTS (SELECT 1 FROM dispatch_state s WHERE s.project=dispatch_alerts.project
              AND s.source=dispatch_alerts.source AND s.blocked IS NOT NULL)
          AND EXISTS (SELECT 1 FROM source_runs r WHERE r.project_id=dispatch_alerts.project
              AND r.source_id=dispatch_alerts.source AND r.status='success'
              AND r.source_config_version=? AND r.finished_at>dispatch_alerts.updated AND r.finished_at<=?)""",
          (now, now, *self.identity(source), source["config_version"], now))

    def watch(self):
        now = rss.utc_now()
        self._review_if_due(now)
        try:
            components = rss.components.execute("status")
        except rss.components.ComponentError as error:
            components = {"ready": False, "error": str(error)}
        with self.transaction():
            for budget in self.request_budgets(now) + self.source_scope_budgets(now):
                self._alert("", budget["scope"] + "_request_budget",
                            "滚动 24 小时请求次数 %s/%s，下次可用 %s" %
                            (budget["used"], budget["limit"], budget["next_capacity_at"])
                            if budget["exhausted"] else None, now)
            lanes = {budget["scope"]: budget for budget in self.lane_budgets(now)}
            for lane in ("routine", "priority", "hotspot"):
                budget = lanes.get(lane)
                self._alert("", lane + "_request_budget",
                            "滚动 24 小时请求次数 %s/%s，下次可用 %s" %
                            (budget["used"], budget["limit"], budget["next_capacity_at"])
                            if budget and budget["exhausted"] else None, now)
            if self._extra_active(now):
                for detail in self._overdue_priority(now):
                    self._alert(detail["source"], "priority_poll_late",
                                "重点来源检查已超过时效目标，应检查时间 " + detail["poll_due"], now)
                self.db.execute("""UPDATE dispatch_alerts SET closed=?,updated=? WHERE project=?
                  AND kind='priority_poll_late' AND closed IS NULL AND NOT EXISTS (
                    SELECT 1 FROM dispatch_jobs j WHERE j.project=dispatch_alerts.project
                    AND j.source=dispatch_alerts.source AND j.status IN ('pending','waiting')
                    AND j.attempts=0 AND j.poll_due<=?)""",
                    (now, now, self.project, shift(now, -self.trial["due_sla_seconds"])))
            else:
                self.db.execute("""UPDATE dispatch_alerts SET closed=?,updated=? WHERE project=?
                  AND kind='priority_poll_late' AND closed IS NULL""", (now, now, self.project))
            self._alert("", "component_unavailable", components.get("error", "解析组件版本不符或未安装")
                        if not components["ready"] else None, now)
            # Disabled or removed sources no longer participate in active monitoring.
            for row in self.db.execute("""SELECT DISTINCT source FROM dispatch_alerts
              WHERE project=? AND source<>'' AND closed IS NULL""", (self.project,)).fetchall():
                configured = self.sources.get(row["source"])
                if not configured or not configured.get("enabled"):
                    self.db.execute("""UPDATE dispatch_alerts SET closed=?,updated=?
                      WHERE project=? AND source=? AND closed IS NULL""",
                      (now, now, self.project, row["source"]))
            maintenance = [component["warning"] for component in components.get("platform_components", [])
                           if component.get("warning")]
            runtime = self.db.execute("SELECT heartbeat FROM dispatch_runtime WHERE project=?",(self.project,)).fetchone()
            late = not runtime or not runtime[0] or runtime[0] <= shift(now,-self.policy["heartbeat_timeout_seconds"])
            self._alert("","heartbeat_missing","调度心跳超过阈值" if late else None,now)
            for source in self.sources.values():
                if not source.get("enabled"):
                    continue
                identity = self.identity(source)
                self._close_recovered_source_alerts(source, now)
                if "platform_components" in components:
                    warning = "；".join(maintenance) if source.get("format") == "xhs_search" else None
                    self._alert(source["source_id"], "component_maintenance", warning or None, now)
                active = (self._allowed(source, now) and source.get("poll_enabled", True)
                          and source["source_id"] not in self.catalogue_managers)
                row = self.db.execute("""SELECT last_success_at,consecutive_failures FROM source_health
                  WHERE project_id=? AND source_id=?""",identity).fetchone()
                silent = (row and row[0] and row[0] <= shift(now,-source.get("max_silence_seconds",self._window(source)*3)))
                failed = row and row[1] >= self.policy["failure_alert_count"]
                self._alert(source["source_id"],"source_stale","已超过来源检查阈值或失败次数" if active and (silent or failed) else None,now)
                requests = self.db.execute("""SELECT COUNT(*) FROM quota_source_requests WHERE project_id=?
                  AND source_id=? AND requested_at>?""",(*identity,shift(now,-86400))).fetchone()[0]
                budget = requests * 100 >= self._request_limit(source) * self.policy["budget_warning_percent"]
                self._alert(source["source_id"],"request_budget","滚动 24 小时请求次数 " + str(requests) if budget else None,now)
                gaps = self.db.execute("""SELECT COUNT(*) FROM dispatch_gaps WHERE project=? AND source=? AND resolved IS NULL""",
                                       identity).fetchone()[0]
                self._alert(source["source_id"],"coverage_gap","未复核覆盖区间 " + str(gaps) if gaps else None,now)
        return self.status()

    def platform_status(self, source_catalog):
        if not self.collector.config.get("platform_scope"):
            return []
        health = {row["source_id"]: row for row in self.db.execute("""
            SELECT h.source_id,h.status,r.source_config_version,
                   MAX(CASE WHEN evidence.feed_bytes>0 THEN 1 ELSE 0 END) AS observed,
                   MAX(CASE WHEN evidence.feed_bytes=0 THEN 1 ELSE 0 END) AS delivered
            FROM source_health h JOIN source_runs r ON r.id=h.latest_run_id
            LEFT JOIN source_runs evidence ON evidence.project_id=h.project_id AND evidence.source_id=h.source_id
              AND evidence.source_config_version=r.source_config_version
              AND evidence.status='success' AND evidence.items_read>0
            WHERE h.project_id=? GROUP BY h.source_id,h.status,r.source_config_version
            """, (self.project,))}
        counts = {row[0]: row[1] for row in self.db.execute(
            "SELECT source_id, COUNT(*) FROM raw_signals WHERE project_id=? GROUP BY source_id", (self.project,))}
        result = []
        for platform in self.collector.config["platform_scope"]:
            sources = [source for source in source_catalog if source["platform_id"] == platform["platform_id"]]
            active = [source["source_id"] for source in sources if source["active"]]
            total = sum(counts.get(source["source_id"], 0) for source in sources)
            observed = [source_id for source_id in active if source_id in health
                        and health[source_id]["status"] == "success"
                        and health[source_id]["source_config_version"] == self.sources[source_id]["config_version"]
                        and counts.get(source_id, 0)]
            catalogs = [source_id for source_id in observed if health[source_id]["observed"]
                        and self.sources[source_id].get("format") in ("publisher_catalogue", "publisher_links")]
            headlines = [source_id for source_id in observed if health[source_id]["observed"]
                         and self.sources[source_id].get("format") == "browser_headlines"]
            ready = [source_id for source_id in observed if health[source_id]["observed"]
                     and self.sources[source_id].get("json_shape") != "authorized_delivery"
                     and source_id not in catalogs and source_id not in headlines]
            delivered = [source_id for source_id in observed if health[source_id]["delivered"]
                         and self.sources[source_id].get("json_shape") == "authorized_delivery"]
            state = "enabled_unverified" if active else "pending"
            if ready:
                state = "verified"
            elif headlines:
                state = "headlines_verified"
            elif catalogs:
                state = "catalogue_verified"
            elif delivered:
                state = "delivery_received"
            result.append(dict(platform, state=state, records=total,
                               source_ids=[source["source_id"] for source in sources],
                               verified_sources=ready, headline_sources=headlines,
                               delivery_sources=delivered, catalogue_sources=catalogs))
        return result

    def _total_caps(self, now):
        extra = self.trial["priority_requests"] + self.trial["hotspot_requests"] if self._extra_active(now) else 0
        return self.policy["project_request_limit"] + extra, self.policy["global_request_limit"] + extra

    def _lane_cap(self, lane):
        return self.policy["global_request_limit"] if lane == "routine" else self.trial[lane + "_requests"]

    @staticmethod
    def _lane_condition(lane):
        if lane == "routine":
            return "NOT EXISTS (SELECT 1 FROM dispatch_requests d WHERE d.request_id=r.id AND d.budget_lane<>'routine')"
        return "EXISTS (SELECT 1 FROM dispatch_requests d WHERE d.request_id=r.id AND d.budget_lane='" + lane + "')"

    def _budget_release(self, condition, values, cap, now, window=DAY):
        row = self.db.execute(f"""SELECT r.requested_at FROM quota_source_requests r WHERE {condition}
          AND r.requested_at>? ORDER BY r.requested_at DESC,r.id DESC LIMIT 1 OFFSET ?""",
          (*values, shift(now, -window), cap - 1)).fetchone()
        return shift(row[0], window) if row else None

    def _budget_status(self, scope, condition, values, limit, now, window=DAY):
        count = self.db.execute(f"""SELECT COUNT(*) FROM quota_source_requests r WHERE {condition}
          AND r.requested_at>?""", (*values, shift(now, -window))).fetchone()[0]
        return {"scope": scope, "used": count, "limit": limit, "exhausted": count >= limit,
                "next_capacity_at": self._budget_release(condition, values, limit, now, window)}

    def routine_pacing(self, now):
        hours = self.policy.get("routine_pacing_window_hours", 0)
        if not hours:
            return None
        daily_cap = min(self.policy["project_request_limit"], self.policy["global_request_limit"])
        limit = (daily_cap * hours + 23) // 24
        condition = "r.project_id=? AND " + self._lane_condition("routine")
        return {"window_hours": hours, **self._budget_status("routine", condition, (self.project,), limit,
                                                              now, hours * 3600)}

    def request_budgets(self, now):
        project_limit, global_limit = self._total_caps(now)
        return [self._budget_status("project", "r.project_id=?", (self.project,), project_limit, now),
                self._budget_status("global", "1=1", (), global_limit, now)]

    def source_scope_budgets(self, now):
        return [self._budget_status(scope, "r.id IN (SELECT request_id FROM dispatch_requests WHERE scope=?)",
                                    (scope,), cap, now)
                for scope, cap in self.policy.get("scope_request_limits", {}).items()]

    def lane_budgets(self, now):
        if not self._extra_active(now):
            return []
        return [self._budget_status(lane, self._lane_condition(lane), (), self._lane_cap(lane), now)
                for lane in ("routine", "priority", "hotspot")]

    def _overdue_priority(self, now):
        cutoff = shift(now, -self.trial["due_sla_seconds"])
        return self.db.execute("""SELECT source,MIN(poll_due) AS poll_due FROM dispatch_jobs
          WHERE project=? AND status IN ('pending','waiting') AND attempts=0 AND poll_due<=?
          GROUP BY source""", (self.project, cutoff))

    def _priority_timeliness(self, start, end):
        sources = self.trial["priority_sources"]
        placeholders = ",".join("?" for _ in sources)
        cutoff = shift(end, -self.trial["due_sla_seconds"])
        counts = {sid: {"due": 0, "on_time": 0} for sid in sources}
        for row in self.db.execute(f"""SELECT j.source,j.poll_due,MIN(r.requested_at) AS checked
          FROM dispatch_jobs j LEFT JOIN dispatch_requests d ON d.job_id=j.id
          LEFT JOIN source_requests r ON r.id=d.request_id
          WHERE j.project=? AND j.source IN ({placeholders}) AND j.poll_due>=? AND j.poll_due<=?
          AND j.status NOT IN ('superseded','blocked') GROUP BY j.id""", (self.project,*sources,start,cutoff)):
            counts[row["source"]]["due"] += 1
            if row["checked"] and row["checked"] <= shift(row["poll_due"], self.trial["due_sla_seconds"]):
                counts[row["source"]]["on_time"] += 1
        return counts

    def _review_if_due(self, now):
        if not self.trial:
            return
        start, end = self._trial_window()
        if now < end or self._trial_review():
            return
        days = self.trial["duration_hours"] // 24
        baseline = [coverage_snapshot(self.collector, shift(start, -DAY * offset))
                    for offset in range(days - 1, -1, -1)]
        treatment = [coverage_snapshot(self.collector, shift(start, DAY * day)) for day in range(1, days + 1)]
        timeliness = self._priority_timeliness(start, end)
        due = sum(row["due"] for row in timeliness.values())
        on_time = sum(row["on_time"] for row in timeliness.values())
        old_fresh = sum(day["fresh"] for day in baseline)
        new_fresh = sum(day["fresh"] for day in treatment)
        publisher_growth = (sum(day["independent_publishers"] for day in treatment)
                            - sum(day["independent_publishers"] for day in baseline))
        checks = {
            "priority_timeliness": all(row["due"] for row in timeliness.values())
                                   and on_time * 100 >= due * self.trial["due_sla_percent"],
            "fresh_signals": new_fresh - old_fresh >= days
                             and (new_fresh - old_fresh) * 100 >= old_fresh * self.trial["min_fresh_growth_percent"],
            "independent_publishers": publisher_growth >= days * self.trial["min_publishers_per_day"],
        }
        report = {"starts_at": start, "ends_at": end, "reviewed_at": now, "baseline": baseline,
                  "trial": treatment, "priority": timeliness, "due": due, "on_time": on_time,
                  "checks": checks, "retain_extra": all(checks.values())}
        with self.transaction():
            written = self.db.execute("INSERT OR IGNORE INTO dispatch_trial_review VALUES(?,?,?,?)",
                                      (self.project, start, now, json.dumps(report,ensure_ascii=False)))
            if written.rowcount:
                self._alert("", "coverage_trial_review", f"{self.trial['duration_hours']} 小时试运行验收完成，"
                            + ("保留额外额度" if report["retain_extra"] else "恢复常规额度"), now)

    def status(self):
        result = self.collector.status()
        try:
            result["components"] = rss.components.execute("status")
        except rss.components.ComponentError as error:
            result["components"] = {"ready": False, "error": str(error)}
        now = rss.utc_now()
        result["source_catalog"] = [
            {"source_id": source["source_id"], "name": source["name"],
             "platform_id": source.get("platform_id", source["source_id"]),
             "format": source.get("format", "rss"), "active": self._allowed(source, now),
             "parser": "feedparser" if source.get("format", "rss") == "rss" else "trafilatura" if source.get("format") == "html_article" else "platform_adapter",
             "body_extractor": source.get("body_extractor"),
             "request_unit": "browser_workflow" if source.get("format") == "xhs_search" else "page_navigation" if source.get("format") in ("browser_headlines", "browser_profile", "browser_article") else "http_request",
             "local_delivery": source.get("json_shape") == "authorized_delivery",
             "refresh_interval_seconds": self._window(source), "max_requests_per_day": self._request_limit(source),
             "license_status": source["license_status"],
             "poll_enabled": source.get("poll_enabled", True),
             "intelligence": source.get("intelligence")}
            for source in self.sources.values()
        ]
        result["platform_scope"] = self.platform_status(result["source_catalog"])
        result["scheduler"] = {
            "prefer_international_sources": self.policy.get("prefer_international_sources", False),
            "request_budgets": self.request_budgets(now),
            "routine_pacing": self.routine_pacing(now),
            "source_scope_budgets": self.source_scope_budgets(now),
            "runtime": [dict(row) for row in self.db.execute("SELECT * FROM dispatch_runtime WHERE project=?",(self.project,))],
            "sources": [dict(row) for row in self.db.execute("""SELECT s.source,s.next_due,s.blocked,s.cooldown,
                s.visible_from,s.coverage_end AS last_snapshot_through,
                (SELECT MIN(g.start) FROM dispatch_gaps g WHERE g.project=s.project AND g.source=s.source
                  AND g.resolved IS NULL) AS earliest_open_gap,
                (SELECT COUNT(*) FROM quota_source_requests r WHERE r.project_id=s.project AND r.source_id=s.source
                  AND r.requested_at>?) AS requests_last_24h
                FROM dispatch_state s WHERE s.project=? ORDER BY s.source""",
                (shift(rss.utc_now(),-86400),self.project))],
            "jobs": [dict(row) for row in self.db.execute("""SELECT id,source,mode,reason,status,due,attempts,error,finished,result,target_url
                FROM dispatch_jobs WHERE project=? ORDER BY created DESC,id LIMIT 20""",(self.project,))],
            "alerts": [dict(row) for row in self.db.execute("""SELECT * FROM dispatch_alerts WHERE project=? AND closed IS NULL
                ORDER BY source,kind""",(self.project,))],
            "gaps": [dict(row) for row in self.db.execute("""SELECT * FROM dispatch_gaps WHERE project=? AND resolved IS NULL
                ORDER BY recorded DESC LIMIT 20""",(self.project,))],
        }
        if self.trial:
            start, end = self._trial_window()
            result["scheduler"]["coverage_trial"] = {
                "starts_at": start, "ends_at": end, "extra_active": self._extra_active(now),
                "lanes": self.lane_budgets(now), "priority_sources": self.trial["priority_sources"],
                "first_run_priority_sources": self.trial.get("first_run_priority_sources", []),
                "review": self._trial_review(),
            }
        for source in result["scheduler"]["sources"]:
            through = source["last_snapshot_through"]
            gap = source["earliest_open_gap"]
            source["coverage_through_before_gap"] = min(through, gap) if through and gap else through
        return result


def cli(scheduler, args, parser):
    action = args.action
    if action == "status":
        return scheduler.status()
    if action == "tick":
        return scheduler.tick()
    if action == "watch":
        status = scheduler.watch()
        return {"alerts": status["scheduler"]["alerts"]}
    if action == "notify":
        return scheduler.notify(args.source_id,args.event_id,args.file)
    if action == "retry":
        row = scheduler.db.execute("""SELECT * FROM dispatch_jobs WHERE id=? AND project=?
          AND status IN ('failed','blocked')""",(args.job_id,scheduler.project)).fetchone()
        if not row or row["mode"] == "push":
            parser.error("需要本项目可重跑的来源任务。完整推送须由来源重投。")
        return scheduler.enqueue(row["source"],"recovery","retry:" + args.request_id,row["mode"],
                                 row["window_start"],row["window_end"],args.reason,target_url=row["target_url"])

    selected = [args.source_id] if action in ("source","request") else [
        sid for sid, source in scheduler.sources.items() if source.get("enabled")
        and source.get("json_shape") != "authorized_delivery" and sid not in scheduler.catalogue_managers]
    key = "manual:" + (args.request_id if action == "request" else uuid.uuid4().hex)
    mode = args.mode if action == "request" else "live"
    windows = [(None,None)]
    if mode != "live":
        try:
            start = datetime.fromisoformat(args.start)
            end = datetime.fromisoformat(args.end)
            if start.tzinfo is None or end.tzinfo is None or start >= end:
                raise ValueError()
            if end > datetime.fromisoformat(rss.utc_now()) or start < end - timedelta(days=scheduler.settings["lookback_days"]):
                raise ValueError()
        except (TypeError, ValueError):
            parser.error("需提供带时区的合法起止时间，窗口不能超出项目设定或延伸到未来")
        windows = [(stamp(start),stamp(end))]
        if mode == "backfill":
            windows = []
            while start < end:
                through = min(start + timedelta(days=1),end)
                windows.append((stamp(start),stamp(through)))
                start = through
    reason = ("targeted_check" if action == "request" and mode == "live"
              and scheduler._extra_active(rss.utc_now()) else "manual")
    results = [scheduler.enqueue(sid,reason,key + ":" + (start or ""),mode,start,end,
                                args.reason if action == "request" else "Harness 手动检查")
               for sid in selected for start,end in windows]
    return {"tasks":results}


def serve(config_path, db_path):
    """Reload project policy for each pass so pause and config changes take effect."""
    startup = True
    while True:
        try:
            collector = rss.Collector(config_path, db_path)
            try:
                result = Scheduler(collector).tick(startup=startup)
                if result["status"] == "ok":
                    startup = False
                if result.get("results"):
                    print(json.dumps(result,ensure_ascii=False),flush=True)
            finally:
                collector.close()
        except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
            print(rss.utc_now() + " collection scheduler: " + str(exc),file=sys.stderr,flush=True)
        time.sleep(15)
