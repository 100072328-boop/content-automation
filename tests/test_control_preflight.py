import unittest
from contextlib import ExitStack
from unittest.mock import patch

from opsloop import control_preflight as preflight


class ControlPreflightTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.state = {"mode": "running", "lastResetAt": None}
        self.gate = stack.enter_context(patch.object(preflight, "ProjectGate")).return_value
        self.gate.state.return_value = self.state
        self.audit = stack.enter_context(patch.object(preflight.audit_handoff, "sync", return_value=0))
        self.recovery = stack.enter_context(patch.object(preflight.resilience, "Resilience")).return_value
        self.recovery.claim.return_value = {"status": "idle", "count": 0}
        self.db = self.recovery.connect.return_value.__enter__.return_value
        self.db.execute.return_value.fetchone.return_value = None
        self.quality = stack.enter_context(patch.object(preflight.quality_handoff, "batch", return_value={"status": "waiting", "items": []}))
        self.graphic = stack.enter_context(patch.object(preflight.graphic_handoff, "run", return_value={"status": "waiting", "items": []}))
        self.planning = stack.enter_context(patch.object(preflight.planning_handoff, "run", return_value={"status": "no_eligible_topic"}))
        self.publication = stack.enter_context(patch.object(preflight.xhs_publish, "daily_pick", return_value={"status": "waiting_for_fallback"}))

    def test_idle_checks_all_stages(self):
        self.assertFalse(preflight.check_cycle()["wake"])
        self.assertEqual(self.recovery.claim.call_args.kwargs["preview"], True)
        self.assertEqual(self.publication.call_args.kwargs["nonblocking"], True)
        for stage in (self.quality, self.graphic, self.planning, self.publication):
            stage.assert_called_once()

    def test_paused_does_not_run_business(self):
        self.gate.state.return_value = {"mode": "paused"}
        self.assertFalse(preflight.check_cycle()["wake"])
        self.recovery.claim.assert_not_called()
        self.publication.assert_not_called()
        self.audit.assert_not_called()

    def test_completed_source_audit_precedes_selection(self):
        self.audit.return_value = 1
        self.publication.side_effect = lambda *a, **kw: (
            {"status": "no_qualified_draft"} if self.audit.called else self.fail("source audit not applied"))
        self.assertEqual(preflight.check_cycle()["checks"]["source_audits_applied"], 1)

    def test_recovery_or_expired_work_wakes(self):
        self.recovery.claim.return_value = {"status": "ready", "count": 1}
        self.assertEqual(preflight.check_cycle()["reason"], "recovery")
        self.recovery.claim.return_value = {"status": "idle", "count": 0}
        self.db.execute.return_value.fetchone.return_value = (1,)
        self.assertEqual(preflight.check_cycle()["reason"], "expired_work")

    def test_each_stage_wakes_on_action(self):
        for stage, name in ((self.quality, "quality"), (self.graphic, "graphic"),
                            (self.planning, "planning"), (self.publication, "publication")):
            with self.subTest(stage=name):
                original = stage.return_value
                stage.return_value = {"status": "registration_blocked" if name == "publication" else "ready"}
                result = preflight.check_cycle()
                self.assertTrue(result["wake"])
                self.assertEqual(result["reason"], name)
                stage.return_value = original

    def test_uncertainty_fails_open(self):
        self.recovery.claim.return_value = {"status": "already_running", "count": 0}
        self.assertTrue(preflight.check_cycle()["wake"])
        self.recovery.claim.side_effect = OSError("unavailable")
        self.assertEqual(preflight.check_safely(), {"wake": True, "reason": "check_failed", "error_type": "OSError"})

    def test_concurrent_reset_wakes(self):
        self.gate.state.side_effect = [self.state, {"mode": "running", "lastResetAt": "later"}]
        self.assertEqual(preflight.check_cycle()["reason"], "project_changed")
        self.recovery.claim.assert_not_called()

    def test_daily_timer_can_run_just_the_publication_check(self):
        self.publication.return_value = {"status": "no_qualified_draft"}
        result = preflight.check_cycle(publication_only=True)
        self.assertEqual({"wake": False, "reason": "publication",
                          "checks": {"publication": "no_qualified_draft"}}, result)
        self.recovery.claim.assert_not_called()

    def test_due_publication_is_registered_independently_of_other_work(self):
        self.publication.return_value = {"status": "registered"}
        self.recovery.claim.return_value = {"status": "ready", "count": 1}
        result = preflight.check_cycle()
        self.assertEqual("recovery", result["reason"])
        self.assertEqual("registered", result["checks"]["publication"])
        self.publication.assert_called_once()


if __name__ == "__main__":
    unittest.main()
