"""Read-only period aggregation for the content operations data dashboard."""
from datetime import date, datetime, time, timedelta, timezone
import sqlite3
import json
import re

CST = timezone(timedelta(hours=8))
MAX_DAYS = 366


def bounds(start, end, now):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if first > last or (last - first).days >= MAX_DAYS or last > now.astimezone(CST).date():
        raise ValueError("日期范围须为过去至今，最多366天")
    a = datetime.combine(first, time.min, CST)
    b = min(datetime.combine(last + timedelta(days=1), time.min, CST), now.astimezone(CST))
    return a, b


def period(start, end, now, compare):
    a, b = bounds(start, end, now)
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    if compare == "yoy":
        try:
            c = a.replace(year=a.year - 1)
        except ValueError:
            c = a.replace(year=a.year - 1, day=28)
    elif compare == "previous":
        c = a - timedelta(days=days)
    else:
        raise ValueError("无效对比方式")
    return (a, b), (c, c + (b - a))


def label_day(value):
    return datetime.fromisoformat(value).astimezone(CST).date().isoformat()


def collection_data(db, project, a, b):
    args = (project, a.isoformat(), b.isoformat())
    earliest = db.execute("SELECT MIN(finished_at) FROM source_runs WHERE project_id=?", (project,)).fetchone()[0]
    rows = db.execute("""
        SELECT date(finished_at, '+8 hours') AS day, status, COUNT(*) AS count
        FROM source_runs WHERE project_id=? AND julianday(finished_at)>=julianday(?)
          AND julianday(finished_at)<julianday(?) GROUP BY day,status ORDER BY day
        """, args).fetchall()
    return {"earliest": label_day(earliest) if earliest else None,
            "daily": [dict(row) for row in rows]}


def work_scope(matches, root):
    ids = tuple(item[0] for item in matches.values())
    if not ids:
        raise ValueError("暂无已匹配的Bot")
    sql = f"""workspace_dir=? AND bot_id IN ({','.join('?' for _ in ids)})
      AND visibility='direct' AND COALESCE(privacy_scoped,0)=0
      AND COALESCE(origin_kind,'')!='request_dedup' AND kind!='idle'"""
    return sql, (str(root), *ids)


def work_data(db, matches, root, a, b):
    scope, args = work_scope(matches, root)
    earliest = db.execute(f"SELECT MIN(created_at) FROM works WHERE {scope} AND status!='idle'", args).fetchone()[0]
    rows = db.execute(f"""
        SELECT date(finished_at/1000.0,'unixepoch','+8 hours') AS day, bot_id, status, COUNT(*) AS count,
            SUM(CASE WHEN started_at IS NOT NULL AND finished_at>=started_at THEN finished_at-started_at ELSE 0 END) AS elapsed_ms,
            SUM(CASE WHEN started_at IS NOT NULL AND finished_at>=started_at THEN 1 ELSE 0 END) AS elapsed_count
        FROM works WHERE {scope} AND status IN ('done','failed','stopped')
        AND finished_at>=? AND finished_at<? GROUP BY day,bot_id,status ORDER BY day
        """, (*args, int(a.timestamp()*1000), int(b.timestamp()*1000))).fetchall()
    roles = {v[0]: k for k, v in matches.items()}
    return {"earliest": datetime.fromtimestamp(earliest/1000, CST).date().isoformat() if earliest else None,
            "daily": [{"day": r["day"], "role": roles[r["bot_id"]], "status": r["status"], "count": r["count"],
                       "elapsedMs": r["elapsed_ms"], "elapsedCount": r["elapsed_count"]} for r in rows]}


def aggregates(root, home, project, matches, db_context, ranges):
    result = []
    for a, b in ranges:
        record = {"start": a.isoformat(), "endExclusive": b.isoformat(), "collection": None, "works": None}
        try:
            with db_context(root / "data/collector.db") as db:
                record["collection"] = collection_data(db, project, a, b)
        except (OSError, sqlite3.Error, ValueError):
            pass
        try:
            with db_context(home / "coordination.sqlite") as db:
                record["works"] = work_data(db, matches, root, a, b)
        except (OSError, sqlite3.Error, ValueError):
            pass
        result.append(record)
    return {"current": result[0], "comparison": result[1]}


def work_reason(raw, status):
    if status == "done":
        return None
    try:
        code = json.loads(raw or "{}").get("code")
        if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", code):
            return "Harness 错误码 " + code
    except (ValueError, AttributeError):
        pass
    return "任务终止，详细原因待核对监控回执"


def details(root, home, project, matches, names, db_context, interval, category, status, role,
            search, order, page, page_size):
    a, b = interval
    pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    direction = "ASC" if order == "asc" else "DESC"
    if category == "collection":
        with db_context(root / "data/collector.db") as db:
            scope = "project_id=? AND julianday(finished_at)>=julianday(?) AND julianday(finished_at)<julianday(?)"
            args = [project, a.isoformat(), b.isoformat()]
            if status:
                scope += " AND status=?"
                args.append(status)
            if search:
                matching = [key for key, val in names.items() if search.casefold() in val.casefold()]
                scope += " AND (source_id LIKE ? ESCAPE '\\' OR CAST(id AS TEXT) LIKE ? ESCAPE '\\'"
                args.extend((pattern, pattern))
                if matching:
                    scope += f" OR source_id IN ({','.join('?' for _ in matching)})"
                    args.extend(matching)
                scope += ")"
            total = db.execute(f"SELECT COUNT(*) FROM source_runs WHERE {scope}", args).fetchone()[0]
            rows = db.execute(f"""SELECT id, source_id, status, finished_at, inserted, updated, duplicates, filtered,
                error_code FROM source_runs WHERE {scope} ORDER BY julianday(finished_at) {direction},id {direction}
                LIMIT ? OFFSET ?""", (*args, page_size, (page-1)*page_size)).fetchall()
            items = [{"id": str(r["id"]), "category": names.get(r["source_id"], r["source_id"]),
                      "at": r["finished_at"], "status": r["status"],
                      "detail": f"新增 {r['inserted']} · 更新 {r['updated']} · 重复 {r['duplicates']} · 筛除 {r['filtered']}",
                      "reason": r["error_code"]} for r in rows]
    elif category == "works":
        scope, base = work_scope(matches, root)
        scope += " AND status IN ('done','failed','stopped') AND finished_at>=? AND finished_at<?"
        args = [*base, int(a.timestamp()*1000), int(b.timestamp()*1000)]
        if status:
            scope += " AND status=?"
            args.append(status)
        if role:
            scope += " AND bot_id=?"
            args.append(matches.get(role, ("",))[0])
        if search:
            scope += " AND (COALESCE(work_ref,'') LIKE ? ESCAPE '\\' OR COALESCE(title,'') LIKE ? ESCAPE '\\')"
            args.extend((pattern, pattern))
        with db_context(home / "coordination.sqlite") as db:
            total = db.execute(f"SELECT COUNT(*) FROM works WHERE {scope}", args).fetchone()[0]
            rows = db.execute(f"""SELECT work_ref,bot_id,status,finished_at,title,error_json FROM works WHERE {scope}
                ORDER BY finished_at {direction},work_id {direction} LIMIT ? OFFSET ?""",
                (*args, page_size, (page-1)*page_size)).fetchall()
        roles = {v[0]: k for k, v in matches.items()}
        items = [{"id": str(r["work_ref"] or "—"), "category": roles[r["bot_id"]],
                  "at": datetime.fromtimestamp(r["finished_at"]/1000, timezone.utc).isoformat(),
                  "status": r["status"], "detail": r["title"] or "未命名工单",
                  "reason": work_reason(r["error_json"], r["status"])} for r in rows]
    else:
        raise ValueError("未知记录类型")
    return {"total":total,"items":items,"page":page,"pageSize":page_size}
