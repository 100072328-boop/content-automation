from contextlib import closing
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import tempfile
import time
import unittest

from opsloop import analyzer, selection, project_control
from opsloop.collector import Collector

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("project_actions", ROOT / "实时总看板/project_actions.py")
actions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(actions)


class ProjectControlsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / "data").mkdir()
        config = self.root / "collector.json"
        manifest = {"project": {"project_id": "ai-b2b-pilot"}, "settings": {}, "sources": []}
        config.write_text(json.dumps(manifest))
        self.analysis = self.root / "analysis.sqlite"
        self.service = actions.ProjectActions(self.root, self.analysis, lambda: False)
        # Initialize the real data schemas with fixture stores, without network access.
        from unittest.mock import patch
        with patch.object(Collector, "_validate_config"):
            collector = Collector(config, self.service.collector_db)
        self.addCleanup(collector.close)
        self.collector = collector
        with collector.conn:
            collector.conn.execute("""CREATE TABLE dispatch_jobs (
                id TEXT, project TEXT, status TEXT, error TEXT, finished TEXT, token TEXT,
                lease_until TEXT, staged TEXT)""")
            collector.conn.execute("""CREATE TABLE dispatch_state (
                project TEXT, etag TEXT, modified TEXT, visible_from TEXT, coverage_end TEXT, next_due TEXT)""")
            collector.conn.execute("INSERT INTO dispatch_jobs VALUES ('old','ai-b2b-pilot','pending',NULL,NULL,NULL,NULL,'[1]')")
            collector.conn.execute("INSERT INTO dispatch_jobs VALUES ('other','other','pending',NULL,NULL,NULL,NULL,'[2]')")
        fresh = datetime.now(timezone.utc).isoformat()
        self.source = {"source_id": "example", "name": "Example", "config_version": "1",
                       "access_basis": "test", "license_status": "internal"}
        self.signal = {"source_object_id": "123", "canonical_url": "https://example.org/item",
                       "title": "Example", "summary": "", "language": "en", "source_published_at": fresh}
        with collector.conn:
            collector.conn.executemany("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                                       [("ai-b2b-pilot", "example", fresh), ("other", "example", fresh)])
            collector._store_entries(self.source, [self.signal])
            collector.project = {"project_id": "other"}
            collector._store_entries(self.source, [self.signal])
            collector.project = manifest["project"]
        with closing(analyzer.open_results(self.analysis)) as db, db:
            for project in ("ai-b2b-pilot", "other"):
                db.execute("INSERT INTO batches VALUES(?,?,?)", (project, fresh, json.dumps({"project_id": project})))
                db.execute("INSERT INTO analyzed VALUES(?,1,1,?)", (project, project))
            db.execute("INSERT INTO calls VALUES('quota',?,'committed')", (fresh,))
        with closing(selection.connect(self.service.pool_db)) as db, db:
            db.execute("INSERT INTO snapshots VALUES(9,3,'hash',?,?)", (fresh, json.dumps({
                "active": [{"title": "Official"}], "waiting": [{"title": "Backup"}], "capacity": 15})))
        project_control.write_json(self.service.handoff, {"angles": [{}]})
        (self.root / "data/metric-observation").mkdir()
        (self.root / "data/metric-observation/observation.db").write_bytes(b"platform data")
        (self.root / "published-record").write_text("Keep this")
        (self.root / "config-record").write_text("Keep this")

    def test_password_pause_drain_reset_resume_and_isolation(self):
        service = self.service
        service.gate.set_password("fixture-pass")
        self.assertEqual(service.authenticate("incorrect"), 403)
        self.assertEqual(service.authenticate("fixture-pass"), 200)
        with service.gate.work() as allowed:
            self.assertTrue(allowed)
            self.assertEqual(service.request("pause")["mode"], "pausing")
            with service.gate.work() as second:
                self.assertFalse(second)
            with self.assertRaises(ValueError):
                service.request("resume")
            self.assertEqual(service.preview()["officialTopics"], 1)
            self.assertEqual(service.request("reset")["mode"], "resetting")
            self.assertEqual(service.preview()["signals"], 1)
        for _ in range(100):
            if service.status()["mode"] != "resetting":
                break
            time.sleep(.03)
        self.assertEqual(service.status()["mode"], "paused")
        self.assertIsNotNone(service.status()["lastResetAt"])
        self.assertEqual(service.status()["cleared"]["officialTopics"], 1)
        self.assertTrue(all(value == 0 for value in service.preview().values()))
        with closing(selection.connect(service.pool_db)) as db:
            self.assertEqual(selection.latest(db)[:3], (10, 0, ""))
        with closing(analyzer.open_results(self.analysis)) as db:
            self.assertEqual(db.execute("SELECT batch_id FROM batches").fetchall(), [("other",)])
            self.assertEqual(db.execute("SELECT call_id FROM calls").fetchall(), [("quota",)])
            self.assertEqual(analyzer.usage_status(db, datetime.now(timezone.utc))["attempts"], 0)
            db.execute("INSERT INTO calls VALUES('new',?,'committed')", (datetime.now(timezone.utc).isoformat(timespec="seconds"),))
            self.assertEqual(analyzer.usage_status(db, datetime.now(timezone.utc))["attempts"], 1)
        db = self.collector.conn
        self.assertEqual(db.execute("SELECT COUNT(*) FROM source_requests").fetchone()[0], 2)
        self.assertEqual([tuple(row) for row in db.execute("SELECT project_id FROM quota_source_requests")], [("other",)])
        with db:
            db.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                       ("ai-b2b-pilot", "example", datetime.now(timezone.utc).isoformat()))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM quota_source_requests WHERE project_id='ai-b2b-pilot'").fetchone()[0], 1)
        self.assertEqual([tuple(row) for row in db.execute("SELECT project_id FROM raw_signals")], [("other",)])
        self.assertEqual([tuple(row) for row in db.execute("SELECT id,status,staged FROM dispatch_jobs ORDER BY id")],
                         [("old", "cancelled", None), ("other", "pending", "[2]")])
        self.assertEqual((self.root / "data/metric-observation/observation.db").read_bytes(), b"platform data")
        self.assertTrue((self.root / "published-record").is_file())
        self.assertTrue((self.root / "config-record").is_file())
        self.assertEqual(service.request("resume")["mode"], "running")
        self.collector.gate = service.gate
        aged = (datetime.now(timezone.utc) - timedelta(hours=37)).isoformat()
        with db:
            result = self.collector._store_entries(self.source, [dict(self.signal, source_published_at=aged)])
            self.assertEqual(result["filtered"], 1)
            result = self.collector._store_entries(self.source, [self.signal])
            self.assertEqual(result["inserted"], 1)
            self.assertGreater(db.execute("SELECT id FROM raw_signals WHERE project_id='ai-b2b-pilot'").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
