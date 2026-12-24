"""Queue corrections when a post's cited article issues a correction or retraction."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from . import publish_archive, selection
from .project_control import LIVE_ROOT, ProjectGate, file_lock, read_json, write_json

REGISTER = Path("data/publication-corrections.json")
CORRECTION = re.compile(
    r"^\s*(?:[【\[]\s*)?(?:更正(?:声明|说明)?|勘误|撤稿(?:声明)?|撤回(?:声明|公告)|"
    r"correction|retraction|corrigendum)\s*(?:[】\]]|[:：]|$)"
    r"|^\s*(?:本文(?:已|现)撤回|this (?:article|story|paper) (?:has been|is) retracted\b)",
    re.IGNORECASE,
)


def correction_text(*fields):
    for field in fields:
        for line in (field or "")[:3000].splitlines()[:12]:
            if CORRECTION.search(line):
                return line.strip()[:280]
    return None


def pending(root):
    records = read_json(root / REGISTER, {})
    return sorted((record for record in records.values() if record["status"] == "pending"),
                  key=lambda record: record["observed_at"], reverse=True)


def scan(root, collector_db, archive_roots, now):
    """Bind a later notice on the exact cited URL to its verified published post."""
    if not collector_db.is_file():
        raise FileNotFoundError(collector_db)
    found = {}
    seen = set()
    address = collector_db.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(address, uri=True, timeout=3)) as db:
        for archive_root in archive_roots:
            for entry, variant, _ in publish_archive.archive_entries(archive_root):
                if entry["id"] in seen or entry["receipt"]["platform"] != "xiaohongshu":
                    continue
                seen.add(entry["id"])
                published = entry["receipt"]
                at = publish_archive.aware_time(published["published_at"] or published["verified_at"])
                folder = archive_root / publish_archive.ARCHIVE / entry["id"] / "成品"
                manifest, digest = publish_archive.read_json(
                    publish_archive.confined(folder, folder / entry["manifestFile"]))
                if digest != entry["packageSha256"]:
                    continue
                for citation in manifest.get("citation_map", {}).get("note", []):
                    url = citation.get("source_url")
                    if not url:
                        continue
                    records = db.execute("""
                        SELECT v.title, v.summary, v.body, v.observed_at
                        FROM raw_signal_versions v JOIN raw_signals r ON r.id=v.raw_signal_id
                        WHERE r.project_id=? AND r.canonical_url=? AND v.canonical_url=?
                          AND v.content_version>1 AND v.observed_at>? AND v.observed_at<=?
                        ORDER BY v.observed_at DESC, v.id DESC
                    """, (selection.PROJECT, url, url, at.astimezone(timezone.utc).isoformat(), now.astimezone(timezone.utc).isoformat()))
                    for title, summary, body, observed in records:
                        excerpt = correction_text(title, summary, body)
                        if not excerpt:
                            continue
                        key = sha256(f"{entry['id']}\n{url}\n{excerpt}".encode()).hexdigest()
                        found[key] = {"id": key, "status": "pending", "job": published["publish_job_id"],
                                      "title": variant["title"], "post_url": published["public_url"],
                                      "source_url": url, "notice": excerpt, "observed_at": observed}
                        break
    register = root / REGISTER
    with file_lock(register.with_suffix(".lock"), fcntl.LOCK_EX) as acquired:
        if not acquired:
            raise RuntimeError("更正账本暂不可写")
        records = read_json(register, {})
        additions = {key: value for key, value in found.items() if key not in records}
        if additions:
            write_json(register, {**records, **additions})
    return pending(root)


def resolve(root, identifier, disposition, url):
    public = urlsplit(url)
    if public.scheme != "https" or not public.hostname or public.username is not None:
        raise ValueError("请提供更正稿或平台处置的可核对链接")
    register = root / REGISTER
    with file_lock(register.with_suffix(".lock"), fcntl.LOCK_EX) as acquired:
        if not acquired:
            raise RuntimeError("更正账本暂不可写")
        records = read_json(register, {})
        record = records.get(identifier)
        if record is None:
            raise ValueError("更正任务不存在")
        if record["status"] != "pending":
            return record
        record.update(status=disposition, evidence=url, resolved_at=datetime.now(timezone.utc).isoformat())
        write_json(register, records)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    close = commands.add_parser("resolve", help="记录已核对的平台处置回执")
    close.add_argument("identifier")
    close.add_argument("--disposition", choices=("corrected", "hidden", "not_applicable"), required=True)
    close.add_argument("--evidence", required=True)
    args = parser.parse_args()
    root = selection.store_root(LIVE_ROOT)
    if args.action == "status":
        result = pending(root)
    else:
        with ProjectGate(LIVE_ROOT).work() as allowed:
            if not allowed:
                parser.exit(2, "项目暂停，更正任务待处理\n")
            result = resolve(root, args.identifier, args.disposition, args.evidence)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
