from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from opsloop import audit_handoff


class AuditHandoffTest(unittest.TestCase):
    def test_delivered_audit_withdraws_only_the_current_member_version(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "harness"
            home.mkdir()
            now = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
            created = int(now.timestamp() * 1000) - 1000
            flow = "FLOW-20261227-1234567890123456"
            card = {"angle_ref": "event-angle-a@1", "member_angle_refs": ["rss-angle-a@1", "rss-angle-b@2"]}
            source_url = "https://issuer.example.test/original"
            receipt = {"flow": flow, "angle_ref": card["angle_ref"], "withdraw": [
                {"angle_id": key, "version": 1, "reason": "原发超期", "source_url": source_url}
                for key in ("rss-angle-a", "a", "rss-angle-b", "rss-angle-other")]}
            ledger = {key: [{"version": version, "status": "approved", "angle": {
                "angle_ref": f"rss-angle-{key}@{version}"}}] for key, version in (("a", 1), ("b", 2), ("other", 1))}
            with sqlite3.connect(home / "coordination.sqlite") as db:
                db.executescript("""
                    CREATE TABLE works (work_id, work_ref, bot_id, status, title, workspace_dir,
                        parent_work_id, visibility, privacy_scoped INTEGER, created_at INTEGER);
                    CREATE TABLE calls (child_work_id, parent_work_id, caller_bot_id,
                        callee_bot_id, status, delivery_status, visible_scope, result_summary);
                """)
                db.execute("INSERT INTO works VALUES ('parent',NULL,'control','idle',NULL,?,NULL,'direct',0,?)",
                           (str(root), created))
                for ref, delivery in (("W1", "delivered"), ("W2", "delivered"), ("W3", "pending")):
                    db.execute("INSERT INTO works VALUES (?,?,'analysis','done',?,?,'parent','direct',0,?)",
                               (ref, ref, f"[{flow} 原发证据核验] audit", str(root), created))
                    db.execute("INSERT INTO calls VALUES (?,'parent','control','analysis','done',?,'direct',?)",
                               (ref, delivery, audit_handoff.PREFIX + json.dumps(receipt)))
            with patch.object(audit_handoff.planning_handoff, "harness_roles", return_value={
                    "control": ("control",), "analysis": ("analysis",)}), \
                    patch.object(audit_handoff.planning_handoff, "live_pool", return_value=(1, [{"angles": [card]}])), \
                    patch.object(audit_handoff.planning_handoff, "flow_for", return_value=flow), \
                    patch.object(audit_handoff.candidate_review, "load_ledger", return_value=ledger), \
                    patch.object(audit_handoff.auto_topic_review, "editorial_command") as revoke:
                self.assertEqual(audit_handoff.sync(root, home, now, None), 1)
                revoke.assert_called_once_with(audit_handoff.analyzer.BASE, "review-revoke", "a",
                    "--expected-version", "1", "--reviewer", "B03 原发核验 W1", "--reason", f"原发超期 原文 {source_url}")
                self.assertEqual(audit_handoff.sync(root, home, now, (now-timedelta(milliseconds=500)).isoformat()), 0)
