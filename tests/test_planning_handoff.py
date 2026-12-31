"""Planning slots are reclaimed only from expired, unsuccessful handoffs."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from opsloop import planning_handoff as planning, selection

NOW = datetime(2026, 12, 20, 1, 30, tzinfo=timezone.utc)


def stamp(hours=0):
    return (NOW + timedelta(hours=hours)).isoformat()


def millis(hours=0):
    return int((NOW + timedelta(hours=hours)).timestamp() * 1000)


class PlanningQuotaTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / 'harness'
        self.home.mkdir()
        self.db = self.home / 'coordination.sqlite'
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript('''
                CREATE TABLE works (work_id,bot_id,parent_work_id,workspace_dir,visibility,privacy_scoped,
                                    work_ref,status,title,created_at,result_ref,result_summary);
                CREATE TABLE calls (call_id,parent_work_id,child_work_id,caller_bot_id,callee_bot_id,
                                    visible_scope,status,delivery_status,delivered_at,result_summary,created_at,result_ref);
            ''')
        self.pool = self.root / 'data/selection' / f'{planning.PROJECT}.sqlite'
        self.cards = []
        self.number = 0
        bots = {'control': 'control', 'topics': 'topics', 'planning': 'planning'}
        patcher = patch.object(planning, 'harness_ids', return_value=bots)
        patcher.start()
        self.addCleanup(patcher.stop)

    def card(self, name, age, priority='standard'):
        original = stamp(-age)
        card = {'title': name, 'angle_ref': name + '@1', 'score': 75,
                'score_detail': {'freshness': {'basis': original}, 'business_value': {'grade': 4},
                                 'evidence_quality': {'grade': 4}}, 'valid_until': stamp(48),
                'precheck': {'reviewed_at': stamp(-1), 'review_ref': 'review@1'},
                'evidence': [{'claim_ref': 'claim@1', 'source_published_at': original}],
                'editorial_priority': priority, 'audience': '读者', 'business_question': '问题',
                'angle': '说明', 'formats': ['image_note']}
        self.cards.append(card)
        return card

    def flow(self, card):
        return planning.flow_for(card, None)

    def save_pool(self):
        with closing(selection.connect(self.pool)) as db, db:
            state = {'active': [{'angles': [card]} for card in self.cards], 'backups': []}
            db.execute('INSERT INTO snapshots VALUES (?,?,?,?,?)', (1, 1, 'test', stamp(-7), json.dumps(state)))

    def assign(self, card, role='topics', work='stopped', call=None, delivered=-2, receipt=None, created=-5):
        self.number += 1
        n = self.number
        sender, tag = ('control', '自动选题交接') if role == 'topics' else ('topics', '策划直交]【真实内部策划】')
        title = f'[{self.flow(card)} {tag}' + (']' if role == 'topics' else '')
        p, c = f'p{n}', f'c{n}'
        call = work if call is None else call
        delivery = 'delivered' if delivered is not None else 'pending'
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO works VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL)',
                       (p, sender, None, str(self.root), 'direct', 0, None, 'done', 'parent', millis(-5)))
            db.execute('INSERT INTO works VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL)',
                       (c, role, p, str(self.root), 'direct', 0, f'W{n}', work, title, millis(created)))
            db.execute('INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)',
                       (n, p, c, sender, role, 'direct', call, delivery,
                        millis(delivered) if delivered is not None else None, receipt, millis(created)))

    def accepted(self, card, delivered, decision='接单'):
        self.assign(card, 'planning', 'done', delivered=delivered,
                    receipt='策划回执 ' + json.dumps({'decision': decision, 'title': card['title'],
                                                    'brief': ['受众', '结构', '风险']}, ensure_ascii=False))

    def run_bridge(self, active):
        with patch.object(planning, 'live_pool', return_value=(1, [{'angles': [card]} for card in active])):
            return planning.run(self.root, self.home, NOW, batch=True)

    def occupy_ordinary_slots(self, count):
        for i in range(count):
            card = self.card(f"已完成普通题{i}", 25)
            self.accepted(card, delivered=-2)

    def test_three_expired_attempts_release_and_allow_three_new_topics(self):
        self.occupy_ordinary_slots(36)
        stale = [self.card('失败', 25), self.card('超时', 26), self.card('迟到简报', 27)]
        for card in stale:
            self.assign(card)
        self.assign(stale[2], work='done')  # A retry uses the same flow.
        self.accepted(stale[2], delivered=-2)  # Deadline was three hours ago.
        active = [self.card(f'新题{i}', 5+i) for i in range(4)]
        self.save_pool()
        result = self.run_bridge(active)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['attempted_today'], 39)
        self.assertEqual(result['started_today'], 36)
        self.assertEqual(set(result['released_flows']), {self.flow(c) for c in stale})
        self.assertEqual(len(result['items']), 3)  # Reserve one place for a verified launch.
        self.assertTrue(all(item['attempt'] == 1 for item in result['items']))
        self.assign(active[0], work='running', call='open', delivered=None)
        second = self.run_bridge(active)
        self.assertEqual(second['started_today'], 37)
        self.assertEqual(second['status'], 'handoff_in_progress')

    def test_timely_receipt_and_unfinished_work_keep_slots(self):
        self.occupy_ordinary_slots(36)
        timely = self.card('按时完成', 26)
        active_old = self.card('尚未结束', 27)
        rejected = self.card('已退回', 25)
        unknown = self.card('不明历史', 26)
        self.assign(timely, work='done')
        self.accepted(timely, delivered=-3)  # Before the deadline two hours ago.
        self.assign(active_old, work='running', call='open', delivered=None)
        self.assign(rejected, work='done')
        self.accepted(rejected, delivered=-2, decision='退回')
        self.assign(unknown)
        self.cards.remove(unknown)  # No verified expiry: keep quota occupied.
        active = [self.card('新首发', 5, 'major_launch'), self.card('普通新题', 5)]
        self.save_pool()
        result = self.run_bridge(active)
        self.assertEqual(result['attempted_today'], 40)
        self.assertEqual(result['started_today'], 39)
        self.assertEqual(result['released_flows'], [self.flow(rejected)])
        self.assertEqual([x['topic']['flow'] for x in result['items']], [self.flow(active[0])])

    def test_daily_limit_is_forty_and_each_batch_is_at_most_five(self):
        active = [self.card(f"新题{i}", 5) for i in range(8)]
        launch = self.card("重要首发", 5, "major_launch")
        self.occupy_ordinary_slots(34)
        self.save_pool()
        result = self.run_bridge(active)
        self.assertEqual(result["daily_limit"], 40)
        self.assertEqual(result["batch_size"], 5)
        self.assertEqual(len(result["items"]), 5)
        for item in result["items"]:
            card = next(card for card in active if self.flow(card) == item["topic"]["flow"])
            self.accepted(card, delivered=-1)
        self.assertEqual(self.run_bridge(active)["status"], "no_eligible_topic")
        result = self.run_bridge(active + [launch])
        self.assertEqual(result["started_today"], 39)
        self.assertEqual([item["topic"]["flow"] for item in result["items"]], [self.flow(launch)])
        self.accepted(launch, delivered=-1)
        result = self.run_bridge(active + [launch])
        self.assertEqual(result["started_today"], 40)
        self.assertEqual(result["status"], "no_eligible_topic")

    def test_unexpired_stop_can_retry_without_freeing_or_double_counting(self):
        stopped = self.card('仍有效', 10)
        self.assign(stopped)
        self.save_pool()
        result = self.run_bridge([stopped])
        self.assertEqual(result['released_today'], 0)
        self.assertEqual(result['started_today'], 1)
        self.assertEqual(result['items'][0]['attempt'], 2)

    def test_technical_planning_failure_retries_same_flow_only_once(self):
        failed = self.card('程序失败', 5)
        self.assign(failed, work='done')
        self.assign(failed, 'planning', 'done', receipt='W669 未正式提交。专业评分缺少逐维分值或具体依据，未生成简报。')
        self.save_pool()
        result = self.run_bridge([failed])
        item = result['items'][0]
        self.assertEqual(result['started_today'], 1)
        self.assertTrue(item['planning_retry'])
        self.assertFalse(item['already_delivered'])
        self.assertEqual(item['request_id'], self.flow(failed) + '-B04-2')
        self.assertEqual(item['planning_request_id'], self.flow(failed) + '-C02-2')
        self.assign(failed, work='done', created=-1)
        self.assertEqual(self.run_bridge([failed])['status'], 'no_eligible_topic')
        self.accepted(failed, delivered=-0.5)
        self.assertEqual(self.run_bridge([failed])['status'], 'no_eligible_topic')

    def test_structured_failure_can_retry_but_defer_cannot(self):
        failed = self.card('格式失败', 5)
        deferred = self.card('业务阻断', 5)
        for card in (failed, deferred):
            self.assign(card, work='done')
        self.assign(failed, 'planning', 'done', receipt=planning.RETRY_PREFIX + json.dumps(
            {'flow': self.flow(failed), 'reason': '连续校验失败'}, ensure_ascii=False))
        self.accepted(deferred, delivered=-1, decision='暂缓')
        self.save_pool()
        result = self.run_bridge([failed, deferred])
        self.assertEqual([item['topic']['flow'] for item in result['items']], [self.flow(failed)])


if __name__ == '__main__':
    unittest.main()
