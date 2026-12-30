import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from opsloop import content_evolution as evolution


class ContentEvolutionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / 'config').mkdir()
        (self.root / 'config/content-evolution-knowledge.json').write_text('[]')
        self.db = evolution.open_db(self.root)
        self.addCleanup(self.db.close)
        evolution.initialize(self.root, self.db)

    def test_persistence_and_role_boundaries(self):
        card = {'tags': ['叙事'], 'principle': '先交代冲突', 'status': 'pending_validation'}
        self.assertEqual(evolution.append_record(self.db, 'C03', 'case', card), 1)
        self.assertEqual(evolution.append_record(self.db, 'C03', 'case', card), 0)
        self.db.commit()
        self.assertEqual(evolution.retrieve(self.root, 'C03', '中文叙事')['hypotheses'], [card])
        self.assertEqual(evolution.retrieve(self.root, 'C02', '中文叙事')['hypotheses'], [])

    def test_budget_and_period_dedup(self):
        self.assertTrue(evolution.start_run(self.db, 'test', 'daily'))
        self.assertFalse(evolution.start_run(self.db, 'test', 'daily'))
        with patch.object(evolution, 'model', return_value=({}, {})) as model:
            evolution.call_budgeted(self.db, self.root, 'test', 'daily', 1, 'learn', {})
            with self.assertRaisesRegex(ValueError, '预算'):
                evolution.call_budgeted(self.db, self.root, 'test', 'daily', 1, 'learn', {})
            self.assertEqual(model.call_count, 1)

    def test_rejected_method_cannot_be_retrieved(self):
        method = {'tags': ['叙事'], 'method': '从冲突写起'}
        self.db.execute('INSERT INTO methods VALUES (?,?,?,?,?,?)',
                        ('rejected', 'C03', 'base-v1', evolution.now().isoformat(),
                         json.dumps(method), '{"promoted":false}'))
        self.db.execute("UPDATE active SET version='rejected' WHERE role='C03'")
        self.db.commit()
        self.assertEqual(evolution.retrieve(self.root, 'C03', '叙事')['validated_methods'], [])
        self.db.execute('UPDATE methods SET assessment=? WHERE version=?', ('{"promoted":true}', 'rejected'))
        self.db.commit()
        self.assertEqual(evolution.retrieve(self.root, 'C03', '叙事')['validated_methods'], [method])

    def test_screened_source_does_not_starve_unreviewed_sources(self):
        specs = [{'id': value, 'url': 'https://example.org/' + value, 'roles': ['C02']}
                 for value in ('old', 'new')]
        (self.root / 'config/content-evolution-sources.json').write_text(json.dumps({
            'seed': specs, 'feeds': [], 'daily_source_limit': 1, 'daily_fetch_limit': 1, 'daily_model_calls': 1}))
        evolution.append_record(self.db, 'shared', 'source_review', {'source': specs[0]['url']}, 'screen:old')
        self.db.commit()
        with patch.object(evolution, 'extract', side_effect=ValueError('no article')) as extract:
            evolution.learn_daily(self.root, self.db, 'test')
        extract.assert_called_once_with(specs[1])
        self.assertEqual(self.db.execute("SELECT status FROM runs").fetchone()[0], 'skipped')


if __name__ == '__main__':
    unittest.main()
