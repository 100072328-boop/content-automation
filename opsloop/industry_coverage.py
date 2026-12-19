"""Audit an industry's collection list against the running collector ledger."""

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def coverage(manifest, registry, db_path):
    sources = {source["source_id"]: source for source in registry["sources"]}
    project = registry["project"]["project_id"]
    result = []
    address = Path(db_path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(address, uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        for item in manifest["items"]:
            routes = []
            for route in item["routes"]:
                sid = route["source_id"]
                source = sources.get(sid)
                if source is None:
                    raise ValueError(f"{item['id']} 引用了不存在的来源 {sid}")
                run_query = """SELECT id,status,finished_at,items_read,inserted,updated,duplicates,
                                      filtered,error_code FROM source_runs
                               WHERE project_id=? AND source_id=? AND source_config_version=?"""
                key = (project, sid, source["config_version"])
                runs = db.execute(run_query + " ORDER BY id DESC LIMIT 1", key).fetchone()
                successful_run = runs
                if runs is not None and runs["status"] != "success":
                    successful_run = db.execute(
                        run_query + " AND status='success' ORDER BY id DESC LIMIT 1", key,
                    ).fetchone()
                raw = db.execute(
                    """SELECT id,title,canonical_url,source_published_at,published_date,last_collected_at
                       FROM raw_signals WHERE project_id=? AND source_id=?
                           AND source_config_version=?
                       ORDER BY COALESCE(source_published_at,published_date) DESC,id DESC LIMIT 1""",
                    (project, sid, source["config_version"]),
                ).fetchone()
                if not source["enabled"]:
                    state = ("authorization_pending" if source.get("credential") else "disabled")
                elif not source.get("poll_enabled", True):
                    state = "manual_only"
                elif runs is None:
                    state = "awaiting_run"
                elif runs["status"] != "success":
                    state = "run_failed"
                elif raw is None:
                    state = "read_without_stored_signal"
                else:
                    state = "production_signal"
                acceptance = state
                if state == "run_failed" and successful_run is not None:
                    acceptance = "production_signal" if raw else "read_without_stored_signal"
                routes.append({
                    **route, "state": state, "acceptance_state": acceptance, "url": source["url"],
                    "poll_interval_seconds": source.get("refresh_interval_seconds",
                                                        registry["settings"]["refresh_interval_seconds"]),
                    "latest_run": dict(runs) if runs else None,
                    "last_successful_run": dict(successful_run) if successful_run else None,
                    "latest_signal": dict(raw) if raw else None,
                })
            counts = Counter(route["state"] for route in routes)
            acceptance_counts = Counter(route["acceptance_state"] for route in routes)
            acceptance = next((state for state in ("production_signal", "read_without_stored_signal",
                                                    "awaiting_run", "run_failed")
                               if acceptance_counts[state]), "no_automatic_route")
            result.append({**item, "routes": routes, "route_states": dict(counts),
                           "route_acceptance_states": dict(acceptance_counts), "acceptance_state": acceptance})
    return {
        "industry_id": manifest["industry_id"],
        "version": manifest["version"],
        "items": result,
        "item_count": len(result),
        "items_with_production_signal": sum(
            item["acceptance_state"] == "production_signal" for item in result),
        "items_with_healthy_production_signal": sum(
            "production_signal" in item["route_states"] for item in result),
        "items_without_route": sum(not item["routes"] for item in result),
        "item_acceptance_states": dict(Counter(item["acceptance_state"] for item in result)),
        "route_states": dict(Counter(route["state"] for item in result for route in item["routes"])),
        "route_acceptance_states": dict(Counter(route["acceptance_state"]
                                                  for item in result for route in item["routes"])),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default="config/ai-industry-sources.json")
    parser.add_argument("--registry", default="config/collector-sources.json")
    parser.add_argument("--db", default="data/collector.db")
    args = parser.parse_args()
    print(json.dumps(coverage(read_json(args.manifest), read_json(args.registry), args.db),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
