"""Run the B03 analysis role through the installed Harness headless profile."""
import argparse
import fcntl
import json
import sqlite3
import subprocess
import sys
import time
import uuid
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

if __package__:
    from . import launch_priority, project_control, publication
    from .relevance import is_ai
else:
    import launch_priority
    import project_control
    import publication
    from relevance import is_ai

PROJECT = "ai-b2b-pilot"
LICENSE = "metadata_internal_only; publication_and_media_reuse_require_review"
SOURCES = ("openai-official-rss", "google-ai-official-rss", "chinanews-finance-rss")
BASE = Path.home() / "Library/Application Support/ContentAnalyzer"
HARNESS = Path("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh")
BATCH_SIZE = 6
MAIN_WINDOW = timedelta(hours=24)
BACKUP_WINDOW = timedelta(hours=36)
MAX_CONSECUTIVE_FAILURES = 8
RECOVERY_INTERVAL = 1800
BEIJING = timezone(timedelta(hours=8))
BLOCKED_PREFIX = "连续失败达到上限"
SCHEMA_EXAMPLE = {
    "clusters": [{
        "topic": "事件摘要",
        "members": [1],
        "origins": [[1]],
        "facts": [{"signal_id": 1, "claim": "可归因陈述或待核问题", "quote": "标题或摘要原文",
                   "status": "attributed"}],
        "angle": "目标角色和内部决策问题",
        "screening_findings": [{"rule_id": "CN_COMMERCIAL", "signal_ids": [1],
                                "detail": "可能适用的规则、证据线索或待确认条件"}],
    }],
}
LIVE_INPUTS = """
    SELECT e.event_id, r.id, r.content_version AS version, r.source_id,
           r.source_published_at, r.first_discovered_at, v.title, v.summary, v.canonical_url,
           r.license_status, r.source_config_version, e.occurred_at, r.content_hash
      FROM collection_events e
      JOIN raw_signals r ON e.raw_signal_id = r.id AND e.project_id = r.project_id
                        AND e.source_id = r.source_id AND e.content_version = r.content_version
                        AND e.config_version = r.source_config_version
      JOIN raw_signal_versions v ON v.raw_signal_id = r.id AND v.content_version = r.content_version
                                AND v.content_hash = r.content_hash
     WHERE r.project_id = ? AND r.license_status = ? AND r.source_id IN ({sources})
       AND e.schema_version = '1.0' AND e.event_type IN ('RawSignalCreated', 'RawSignalUpdated')
"""


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def as_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def analysis_sources(config):
    manifest = config.get("collector_sources")
    if not manifest:
        return SOURCES
    registry = json.loads(Path(manifest).read_text(encoding="utf-8"))
    if registry["project"]["project_id"] != PROJECT:
        raise ValueError("采集来源清单的项目不符")
    allowed = set(SOURCES) | set(config.get("additional_public_sources", []))
    return tuple(source["source_id"] for source in registry["sources"]
                 if source["source_id"] in allowed
                 and source.get("enabled") is True
                 and source.get("license_status") == LICENSE
                 and (source.get("format", "rss") in {"rss", "html_article", "official_news_index"}
                      or (source.get("format") == "json" and not source.get("credential")
                          and (source.get("platform_id") == "hugging-face"
                               or source.get("json_shape") in {"hn_search", "github_releases"}))))


def load_inputs(config, ids=None):
    sources = analysis_sources(config)
    if not sources or (ids is not None and not ids):
        return []
    query = LIVE_INPUTS.format(sources=",".join("?" * len(sources)))
    params = (PROJECT, LICENSE, *sources)
    if ids is not None:
        query += " AND r.id IN ({})".format(",".join("?" * len(ids)))
        params += tuple(ids)
    query += " ORDER BY e.occurred_at DESC, r.id, e.event_id"
    mixed_feeds = set(config.get("require_ai_relevance", []))
    with closing(sqlite3.connect(Path(config["collector_db"]).resolve().as_uri() + "?mode=ro",
                                 uri=True, timeout=5)) as conn:
        conn.row_factory = sqlite3.Row
        inputs = {}
        for row in conn.execute(query, params):
            if row["source_id"] in mixed_feeds and not is_ai(row, {}):
                continue
            inputs.setdefault(row["id"], dict(row))
        return list(inputs.values())


def publication_time(signal):
    value = signal.get("source_published_at")
    if isinstance(value, str):
        try:
            published = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
            if published.tzinfo is not None:
                return published.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    return None


def freshness(published, now):
    if published is None or published > now:
        return "unverified"
    age = now - published
    if age <= MAIN_WINDOW:
        return "fresh"
    if age <= BACKUP_WINDOW:
        return "backup"
    return "expired"


def queue_state(db, signals, now):
    completed = {row[0] for row in db.execute("SELECT event_id FROM analyzed")}
    counts = dict(fresh_pending=0, backup_available=0, expired_pending=0, unverified_pending=0)
    fresh, backups = [], []
    for signal in signals:
        published = publication_time(signal)
        tier = freshness(published, now)
        if tier == "backup":
            counts["backup_available"] += 1
            backups.append((published, signal))
        elif signal["event_id"] not in completed:
            counts[tier + "_pending"] += 1
            if tier == "fresh":
                fresh.append((published, signal))
    fresh.sort(key=lambda item: (
        launch_priority.lead_hint(item[1].get("title"), item[1].get("summary")), item[0]), reverse=True)
    backups.sort(key=lambda item: item[0], reverse=True)
    return counts, [signal for _, signal in fresh], [signal for _, signal in backups]


def scope_report(report, active, now, *, include_backup):
    """Recheck each complete topic against the current versions and publication times."""
    current = {signal["event_id"]: signal for signal in active}
    inputs = {signal["id"]: signal for signal in report["input_refs"]}
    tiers = {
        key: freshness(publication_time(current[signal["event_id"]]), now)
        for key, signal in inputs.items() if signal["event_id"] in current
    }
    used = set()
    clusters = []
    for cluster in report["topic_clusters"]:
        members = cluster["members"]
        member_tiers = {tiers.get(key) for key in members}
        if member_tiers == {"fresh"}:
            clusters.append(cluster)
        elif include_backup and "backup" in member_tiers and member_tiers <= {"fresh", "backup"}:
            clusters.append(dict(cluster, freshness="backup"))
        else:
            continue
        used.update(members)
    return dict(report, topic_clusters=clusters, input_refs=[inputs[key] for key in inputs if key in used])


def display_cluster(project, cluster, signals, reviews):
    checked = publication.current_cluster(project, cluster, signals, reviews)
    if checked is None:
        return dict(cluster, handoff_status="blocked", reason="CN_PUBLICATION_RECHECK_REQUIRED")
    if cluster.get("freshness") == "backup" and checked["handoff_status"] == "eligible":
        return dict(checked, handoff_status="watch_only", reason="BACKUP_ONLY")
    return checked


def review_clusters(clusters):
    """Keep distinct original materials reviewable even when B03 links one event."""
    for cluster in clusters:
        for origin in cluster.get("origins", [cluster["members"]]):
            group = set(origin)
            findings = [dict(item, signal_ids=[key for key in item["signal_ids"] if key in group])
                        for item in cluster.get("screening_findings", []) if group.intersection(item["signal_ids"])]
            yield dict(cluster, members=origin, origins=[origin],
                       facts=[fact for fact in cluster["facts"] if fact["signal_id"] in group],
                       screening_findings=findings)


def internal_candidates(db, config, now):
    """Supply fresh, attributed observations for B04 to screen for internal planning."""
    cutoff = (now - MAIN_WINDOW).isoformat(timespec="seconds")
    reports = [json.loads(row[0]) for row in db.execute(
        "SELECT report FROM batches WHERE finished_at >= ? ORDER BY finished_at DESC, rowid DESC",
        (cutoff,))]
    active = load_inputs(config, {item["id"] for report in reports for item in report["input_refs"]})
    reviews = publication.load_reviews(config.get("publication_reviews"))
    fields = ("id", "version", "event_id", "source_id", "title", "source_published_at", "canonical_url")
    candidates, seen = [], set()
    for report in reports:
        report = dict(report, topic_clusters=list(review_clusters(report["topic_clusters"])))
        report = scope_report(report, active, now, include_backup=False)
        inputs = {item["id"]: item for item in report["input_refs"]}
        for cluster in report["topic_clusters"]:
            signals = [inputs[key] for key in cluster["members"]]
            checked = publication.current_cluster(PROJECT, cluster, signals, reviews)
            facts = [fact for fact in cluster["facts"] if fact["status"] == "attributed"]
            if (checked is None or checked["publication_precheck"]["status"] == publication.PROHIBITED
                    or {fact["signal_id"] for fact in facts} != set(cluster["members"])):
                continue
            identity = tuple(sorted(item["event_id"] for item in signals))
            if identity in seen:
                continue
            seen.add(identity)
            candidates.append({"batch_id": report["run_id"], "title": cluster["topic"], "angle": cluster["angle"],
                               "sources": [{key: item[key] for key in fields} for item in signals],
                               "attributed_facts": facts,
                               "publication_precheck": checked["publication_precheck"]["status"]})
    return {"project_id": PROJECT, "usage": "internal_planning_only", "candidates": candidates}


def open_results(path):
    conn = sqlite3.connect(path, timeout=5)
    conn.executescript("""
        PRAGMA journal_mode = WAL;
        CREATE TABLE IF NOT EXISTS batches (
          batch_id TEXT PRIMARY KEY, finished_at TEXT NOT NULL, report TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS analyzed (
          event_id TEXT PRIMARY KEY, raw_id INTEGER NOT NULL, version INTEGER NOT NULL,
          batch_id TEXT NOT NULL REFERENCES batches(batch_id));
        CREATE TABLE IF NOT EXISTS calls (
          call_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS analysis_quota_reset (
          singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_call_rowid INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS runtime (
          singleton INTEGER PRIMARY KEY CHECK (singleton = 1), heartbeat TEXT NOT NULL,
          status TEXT NOT NULL, pending INTEGER, next_attempt REAL, message TEXT);
    """)
    return conn


def approve_output(reply, signals, reviews=None, *, keep_unlocated_pending=False):
    inputs = {item["id"]: item for item in signals}
    if not isinstance(reply, dict) or set(reply) != {"clusters"}:
        raise ValueError("输出须含 clusters")
    clusters = reply["clusters"]
    if not isinstance(clusters, list) or not 1 <= len(clusters) <= len(inputs):
        raise ValueError("主题簇数量无效")

    def text(value, limit):
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
            raise ValueError("输出文本不符合约束")
        return value

    def members(value, allowed):
        if not isinstance(value, list) or not value or any(type(item) is not int or item not in allowed
                                                            for item in value):
            raise ValueError("引用了未提供的线索")
        if len(value) != len(set(value)):
            raise ValueError("同一线索出现多次")
        return value

    all_members = []
    screened = []
    for cluster in clusters:
        fields = {"topic", "members", "origins", "facts", "angle", "screening_findings"}
        if not isinstance(cluster, dict) or set(cluster) != fields:
            raise ValueError("主题簇字段无效")
        scoped = members(cluster["members"], inputs)
        all_members.extend(scoped)
        text(cluster["topic"], 180)
        text(cluster["angle"], 280)
        origins = cluster["origins"]
        if not isinstance(origins, list) or Counter(item for group in origins for item in members(group, scoped)) != Counter(scoped):
            raise ValueError("出处组和成员不一致")
        facts = cluster["facts"]
        if not isinstance(facts, list) or len(facts) > 3 * len(scoped):
            raise ValueError("事实条数无效")
        covered = set()
        accepted = []
        for fact in facts:
            if not isinstance(fact, dict) or set(fact) != {"signal_id", "claim", "quote", "status"}:
                raise ValueError("事实字段无效")
            source, = members([fact["signal_id"]], scoped)
            covered.add(source)
            text(fact["claim"], 300)
            quote = text(fact["quote"], 500)
            if fact["status"] not in ("attributed", "pending"):
                raise ValueError("当前材料只支持归因或待核实")
            if quote not in inputs[source]["title"] and quote not in inputs[source]["summary"]:
                if not keep_unlocated_pending:
                    raise ValueError("引用未能精确定位至原材料")
                continue
            accepted.append(dict(fact, use_scope="internal_only", raw_signal_version=inputs[source]["version"]))
        if covered != set(scoped):
            raise ValueError("存在没有核验记录的线索")
        located = {fact["signal_id"] for fact in accepted}
        for source in scoped:
            if source in located:
                continue
            original = inputs[source]
            quote = (original["title"].strip() or original["summary"].strip())[:250]
            accepted.append({"signal_id": source, "claim": "原始线索待重新核对：" + quote, "quote": quote,
                             "status": "pending", "use_scope": "internal_only",
                             "raw_signal_version": original["version"]})
        # A bad quotation carries no editorial claim into the next stage.
        if not located:
            cluster = dict(cluster, topic=accepted[0]["quote"][:180],
                           angle="原材料仍可回查，暂留内部核验。")
        cluster = dict(cluster, facts=accepted)
        findings = cluster["screening_findings"]
        if not isinstance(findings, list) or len(findings) > len(publication.RULES):
            raise ValueError("发布预审线索数量无效")
        seen = set()
        for finding in findings:
            if not isinstance(finding, dict) or set(finding) != {"rule_id", "signal_ids", "detail"}:
                raise ValueError("发布预审线索字段无效")
            rule = finding["rule_id"]
            if not isinstance(rule, str) or rule not in publication.RULES or rule in seen:
                raise ValueError("发布预审规则无效或重复")
            seen.add(rule)
            members(finding["signal_ids"], scoped)
            text(finding["detail"], 180)
        screened.append(publication.apply_gate(PROJECT, cluster, [inputs[key] for key in scoped], reviews or {}))
    if Counter(all_members) != Counter(inputs.keys()):
        raise ValueError("线索未恰好归入一个簇")
    return screened


def analyze(config, signals):
    policy = Path(config["role_file"]).read_text()
    metadata = [{key: item[key] for key in ("id", "version", "source_id", "source_published_at", "title", "summary")}
                for item in signals]
    if any(len(item["title"]) + len(item["summary"]) > 8000 for item in metadata):
        raise ValueError("线索文本超出运行上限")
    rules = as_json({"policy_version": publication.POLICY_VERSION, "scene": publication.SCENE,
                     "screening_rules": publication.RULES})
    policy += "\n同一核心事件的多个独立官方公告、研发案例或公开实测应分别保留为 origins 原始材料组；同一原文转载归同一组。B04 分组核验事实后再汇总为综合选题。"
    prompt = f"{policy}\n{as_json(SCHEMA_EXAMPLE)}\n\n预审规则\n{rules}\n\nRawSignal JSON\n{as_json(metadata)}"
    completed = subprocess.run([str(HARNESS), "--profile", "headless", "--patch", config["profile_patch"],
                                "--permission-mode", "read-only", "--approval-policy", "never", "-"],
                               input=prompt, capture_output=True,
                               text=True, timeout=150, cwd=Path(config["role_file"]).parent)
    if completed.returncode:
        if "MISSING_CREDENTIAL" in completed.stderr:
            raise RuntimeError("Harness 凭证不可用")
        raise RuntimeError(f"Harness exited with code {completed.returncode}")
    reply = completed.stdout.strip()
    if reply.startswith("```json\n") and reply.endswith("\n```"):
        reply = reply[8:-4]
    if len(reply) > 45000:
        raise ValueError("输出超出运行上限")
    try:
        try:
            payload = json.loads(reply)
        except json.JSONDecodeError as error:
            # Harness can emit a duplicated final array/object close after the full result.
            if error.msg != "Extra data" or reply[error.pos:].strip() != "]}":
                raise
            payload = json.loads(reply[:error.pos])
        return approve_output(payload, signals, publication.load_reviews(config.get("publication_reviews")),
                              keep_unlocated_pending=True)
    except ValueError:
        debug = Path(config["role_file"]).with_name("last-model-reply.json")
        try:
            debug.write_text(reply, encoding="utf-8")
            debug.chmod(0o600)
        except OSError:
            pass
        raise


def usage_status(db, now):
    start = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    counts = dict(db.execute(
        """SELECT state,count(*) FROM calls WHERE started_at >= ? AND started_at < ?
           AND rowid > COALESCE((SELECT last_call_rowid FROM analysis_quota_reset WHERE singleton=1),0)
           GROUP BY state""",
        (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")),
    ))
    return {
        "daily_limit": None,
        "attempts": sum(counts.values()),
        "attempts_by_state": counts,
        "batch_size": BATCH_SIZE,
        "window_starts_at": start.astimezone(BEIJING).isoformat(),
        "window_ends_at": end.astimezone(BEIJING).isoformat(),
    }


def operational_status(db, now):
    cursor = db.execute("SELECT * FROM runtime")
    row = cursor.fetchone()
    runtime = dict(zip((column[0] for column in cursor.description), row)) if row else None
    online = runtime is not None and (
        now - datetime.fromisoformat(runtime["heartbeat"])
    ).total_seconds() < (180 if runtime["status"] == "analyzing" else 45)
    latest = db.execute(
        "SELECT batch_id,finished_at FROM batches ORDER BY finished_at DESC,rowid DESC LIMIT 1"
    ).fetchone()
    return {
        "heartbeat_online": online,
        "runtime": runtime,
        "usage": usage_status(db, now),
        "analyzed_versions": db.execute("SELECT count(*) FROM analyzed").fetchone()[0],
        "batches": db.execute("SELECT count(*) FROM batches").fetchone()[0],
        "latest_success": {"batch_id": latest[0], "finished_at": latest[1]} if latest else None,
    }


def publish_status(db, config):
    destination = config.get("status_snapshot")
    if not destination:
        return
    path = Path(destination)
    temporary = None
    try:
        with NamedTemporaryFile("w", dir=path.parent, prefix=".b03-status-", encoding="utf-8",
                                delete=False) as out:
            temporary = Path(out.name)
            now = datetime.now(timezone.utc)
            print(as_json({"updated_at": now.isoformat(timespec="seconds"), **operational_status(db, now)}),
                  file=out)
        temporary.replace(path)
    except (OSError, sqlite3.Error) as exc:
        print(f"分析状态快照更新失败：{type(exc).__name__}", file=sys.stderr)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def mark_runtime(db, status, pending=None, next_attempt=None, message=None):
    with db:
        db.execute("INSERT OR REPLACE INTO runtime VALUES(1,?,?,?,?,?)",
                   (stamp(), status, pending, next_attempt, message))


def attempt(db, config, signals, pending):
    now = datetime.now(timezone.utc)
    if any(freshness(publication_time(signal), now) != "fresh" for signal in signals):
        return None
    call_id = uuid.uuid4().hex
    with db:
        db.execute("INSERT INTO calls VALUES(?,?,'running')", (call_id, now.isoformat(timespec="seconds")))
    mark_runtime(db, "analyzing", pending)
    publish_status(db, config)
    try:
        clusters = analyze(config, signals)
        expected = {row["event_id"]: (row["id"], row["version"]) for row in signals}
        current = {row["event_id"]: (row["id"], row["version"])
                   for row in load_inputs(config, {item["id"] for item in signals})}
        if expected != current:
            raise ValueError("采集版本或许可已变化，使用当前线索重新分派")
    except Exception:
        with db:
            db.execute("UPDATE calls SET state = 'retry' WHERE call_id = ?", (call_id,))
        raise
    report = {
        "run_id": call_id, "project_id": PROJECT, "finished_at": stamp(),
        "input_refs": signals, "topic_clusters": clusters,
        "domestic": {"state": None, "coverage": "missing", "count": None, "reason": "NO_AUTHORIZED_CHANNEL"},
        "trend": {"status": "insufficient_comparable_windows"},
    }
    with db:
        db.execute("INSERT INTO batches VALUES(?,?,?)", (call_id, report["finished_at"], as_json(report)))
        db.executemany("INSERT INTO analyzed VALUES(?,?,?,?)",
                       [(item["event_id"], item["id"], item["version"], call_id) for item in signals])
        db.execute("UPDATE calls SET state = 'committed' WHERE call_id = ?", (call_id,))
    mark_runtime(db, "ready", pending - len(signals))
    return report


def work(config, state_dir, continuous, ids, config_path=None):
    gate = project_control.for_collector(PROJECT, config["collector_db"]) if config.get("collector_db") else None
    last_reset = gate.state()["lastResetAt"] if gate else None
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state_dir / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(open_results(state_dir / "analysis.sqlite")) as db:
            with db:
                db.execute("UPDATE calls SET state = 'interrupted' WHERE state = 'running'")
            previous = db.execute("SELECT status,next_attempt,pending FROM runtime").fetchone()
            retrying = previous and previous[0] in {"blocked", "retry_wait"}
            failures = MAX_CONSECUTIVE_FAILURES - 1 if previous and previous[0] == "blocked" else 0
            due = (previous[1] or 0) if retrying else 0
            batch_size = max(1, BATCH_SIZE // 2) if continuous and retrying else BATCH_SIZE
            pending_count = previous[2] if previous else None
            while True:
                with project_control.managed_work(gate) as allowed:
                    if not allowed:
                        if not continuous:
                            print(as_json({"status": "project_paused"}))
                            return 2
                    else:
                        reset = gate.state()["lastResetAt"] if gate else None
                        if reset != last_reset:
                            last_reset = reset
                            pending_count = None
                            due = failures = 0
                            batch_size = BATCH_SIZE
                        attempted = False
                        try:
                            if continuous and config_path:
                                refreshed = json.loads(config_path.read_text())
                                if refreshed.get("collector_db") != config.get("collector_db"):
                                    raise ValueError("采集数据库地址变更须重启分析服务")
                                config = refreshed
                            if time.time() < due:
                                status, pending_count, next_attempt, message = db.execute(
                                    "SELECT status,pending,next_attempt,message FROM runtime").fetchone()
                                if status == "waiting_for_input" and next_attempt is None and message is None and failures:
                                    failures = 0
                                    due = 0
                                mark_runtime(db, status, pending_count, next_attempt, message)
                                if not continuous and status in {"blocked", "retry_wait"}:
                                    print(message or status, file=sys.stderr)
                                    return 2
                            else:
                                signals = load_inputs(config, ids)
                                if ids is not None and {row["id"] for row in signals} != ids:
                                    raise ValueError("指定样本并非全部存在于当前获准输入")
                                counts, pending, _ = queue_state(db, signals, datetime.now(timezone.utc))
                                pending_count = len(pending)
                                if not pending:
                                    mark_runtime(db, "waiting_for_input", 0)
                                    due = time.time() + 60
                                    if ids is not None:
                                        print(as_json({"status": "no_fresh_input", **counts}))
                                else:
                                    attempted = True
                                    report = attempt(db, config, pending[:batch_size], pending_count)
                                    if report:
                                        if continuous:
                                            batch_size = min(BATCH_SIZE, batch_size + 1)
                                        else:
                                            print(as_json(report))
                                failures = 0
                        except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError,
                                TypeError, KeyError) as exc:
                            failures += 1
                            if continuous and attempted:
                                batch_size = max(1, batch_size // 2)
                            delay = (RECOVERY_INTERVAL if failures >= MAX_CONSECUTIVE_FAILURES
                                     else min(RECOVERY_INTERVAL, 60 * 2 ** min(failures - 1, 5)))
                            due = time.time() + delay
                            message = type(exc).__name__
                            if isinstance(exc, (ValueError, RuntimeError, sqlite3.Error)):
                                message += ": " + str(exc)[:240]
                            if failures >= MAX_CONSECUTIVE_FAILURES:
                                message = f"{BLOCKED_PREFIX}（{MAX_CONSECUTIVE_FAILURES} 次），等待自动探测：{message[:180]}"
                                status = "blocked"
                            else:
                                status = "retry_wait"
                            mark_runtime(db, status, pending_count, due, message)
                            if not continuous:
                                print(message, file=sys.stderr)
                                return 2 if status == "blocked" else 1
                        publish_status(db, config)
                if not continuous:
                    return 0
                time.sleep(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("once", "serve", "status", "latest", "handoff",
                                           "internal-candidates", "backups", "reset"))
    parser.add_argument("--config", type=Path, default=BASE / "config.json")
    parser.add_argument("--state-dir", type=Path, default=BASE)
    parser.add_argument("--ids", type=int, nargs="+")
    args = parser.parse_args()
    if args.ids and (args.action != "once" or len(set(args.ids)) > BATCH_SIZE):
        parser.error("指定样本仅用于一次运行，每轮最多六条")
    if args.action == "reset":
        with closing(open_results(args.state_dir / "analysis.sqlite")) as db:
            with db:
                changed = db.execute(
                    "UPDATE runtime SET status='waiting_for_input', message=NULL, next_attempt=NULL "
                    "WHERE singleton=1 AND status='blocked'").rowcount
        print(as_json({"status": "reset" if changed else "not_blocked"}))
        return 0
    if args.action in ("status", "latest", "handoff", "internal-candidates", "backups"):
        config = json.loads(args.config.read_text())
        status_file = args.state_dir / "analysis.sqlite"
        with closing(sqlite3.connect(status_file.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            if args.action == "internal-candidates":
                print(as_json(internal_candidates(db, config, datetime.now(timezone.utc))))
                return 0
            latest = db.execute("SELECT * FROM batches ORDER BY finished_at DESC, rowid DESC LIMIT 1").fetchone()
            if args.action in ("latest", "handoff"):
                if latest is None:
                    print(as_json({"status": "no_successful_batch"}))
                    return 0
                report = json.loads(latest["report"])
                active = load_inputs(config, {item["id"] for item in report["input_refs"]})
                report = scope_report(report, active, datetime.now(timezone.utc),
                                      include_backup=args.action == "latest")
                reviews = publication.load_reviews(config.get("publication_reviews"))
                if args.action == "handoff":
                    print(as_json(publication.handoff_projection(report, reviews)))
                    return 0
                inputs = {item["id"]: item for item in report["input_refs"]}
                report["topic_clusters"] = [
                    display_cluster(report["project_id"], cluster,
                                    [inputs[key] for key in cluster["members"]], reviews)
                    for cluster in report["topic_clusters"]
                ]
                print(as_json(report))
                return 0
            queue, fresh, backups = queue_state(db, load_inputs(config), datetime.now(timezone.utc))
            if args.action == "backups":
                fields = ("id", "version", "source_id", "source_published_at", "title", "canonical_url")
                print(as_json({"freshness": "backup", "signals": [
                    {key: item[key] for key in fields} for item in backups
                ]}))
                return 0
            print(as_json({**operational_status(db, datetime.now(timezone.utc)), "queue": queue,
                           "admitted_sources": analysis_sources(config),
                           "fresh_pending_by_source": dict(Counter(item["source_id"] for item in fresh)),
                           "next_fresh_inputs": [
                               {key: item[key] for key in ("id", "version", "source_id", "source_published_at")}
                               for item in fresh[:BATCH_SIZE]
                           ]}))
        return 0
    config = json.loads(args.config.read_text())
    return work(config, args.state_dir, args.action == "serve", set(args.ids) if args.ids else None, args.config)


if __name__ == "__main__":
    sys.exit(main())
