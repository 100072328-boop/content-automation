import sqlite3
import tempfile
import unittest
from pathlib import Path

from opsloop.industry_coverage import coverage


class IndustryCoverageTests(unittest.TestCase):
    def test_production_acceptance_survives_latest_run_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "collector.db"
            sources = [
                {"source_id": source, "config_version": "v2", "enabled": source != "disabled",
                 "url": "https://example.com/" + source}
                for source in ("stored", "read_only", "failed", "old_version", "disabled")
            ]
            sources[-1]["credential"] = {"env": "API_TOKEN"}
            registry = {"sources": sources, "project": {"project_id": "ai"},
                        "settings": {"refresh_interval_seconds": 86400}}
            manifest = {"industry_id": "ai", "version": "1.0", "items": [
                {"id": source["source_id"], "routes": [{"source_id": source["source_id"]}]}
                for source in sources
            ]}
            with sqlite3.connect(database) as db:
                db.executescript("""
                    CREATE TABLE source_runs (
                      id INTEGER PRIMARY KEY, project_id TEXT, source_id TEXT,
                      source_config_version TEXT, status TEXT, finished_at TEXT,
                      items_read INTEGER, inserted INTEGER, updated INTEGER, duplicates INTEGER,
                      filtered INTEGER, error_code TEXT
                    );
                    CREATE TABLE raw_signals (
                      id INTEGER PRIMARY KEY, project_id TEXT, source_id TEXT,
                      source_config_version TEXT, title TEXT, canonical_url TEXT, source_published_at TEXT,
                      published_date TEXT, last_collected_at TEXT
                    );
                    INSERT INTO source_runs(id,project_id,source_id,source_config_version,status,inserted) VALUES
                      (1,'ai','stored','v2','success',1),
                      (2,'ai','stored','v2','failed',0),
                      (3,'ai','read_only','v2','success',0),
                      (4,'ai','read_only','v2','failed',0),
                      (5,'ai','failed','v2','failed',0),
                      (6,'ai','old_version','v1','success',1),
                      (7,'ai','disabled','v2','success',1);
                    INSERT INTO raw_signals(id,project_id,source_id,source_config_version,title) VALUES
                      (101,'ai','stored','v2','Stored signal'),
                      (102,'ai','old_version','v1','Old signal'),
                      (103,'ai','disabled','v2','Disabled signal');
                """)
            audit = coverage(manifest, registry, database)
            stored, read_only, failed, old_version, disabled = audit["items"]
            self.assertEqual(stored["acceptance_state"], "production_signal")
            self.assertEqual(stored["routes"][0]["state"], "run_failed")
            self.assertEqual(stored["routes"][0]["last_successful_run"]["id"], 1)
            self.assertEqual(stored["routes"][0]["latest_run"]["id"], 2)
            self.assertEqual(stored["routes"][0]["latest_signal"]["id"], 101)
            self.assertEqual(read_only["acceptance_state"], "read_without_stored_signal")
            self.assertEqual(failed["acceptance_state"], "run_failed")
            self.assertEqual(old_version["acceptance_state"], "awaiting_run")
            self.assertEqual(disabled["acceptance_state"], "no_automatic_route")
            self.assertEqual(audit["items_with_production_signal"], 1)
            self.assertEqual(audit["items_with_healthy_production_signal"], 0)
            self.assertEqual(audit["item_acceptance_states"], {
                "production_signal": 1, "read_without_stored_signal": 1, "run_failed": 1,
                "awaiting_run": 1, "no_automatic_route": 1,
            })
