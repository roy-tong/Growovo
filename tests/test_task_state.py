#!/usr/bin/env python3
"""G-05：统一任务状态契约只做投影，未知状态不猜。"""
import unittest

from core import task_state


class TaskStateTest(unittest.TestCase):
    def test_every_layer_status_maps_into_the_canonical_states(self):
        contract = task_state.contract()
        self.assertEqual("growovo.task-state/1", contract["schema"])
        for layer, mapping in contract["layers"].items():
            for raw, state in mapping.items():
                self.assertIn(state, contract["states"], (layer, raw, state))

    def test_known_status_projects_and_unknown_stays_unknown(self):
        got = task_state.normalize("growth_service", "waiting_verification")
        self.assertEqual("waiting_external", got["state"])
        self.assertTrue(got["known"])
        unknown = task_state.normalize("growth_service", "teleported")
        self.assertEqual("unknown", unknown["state"])
        self.assertFalse(unknown["known"])

    def test_unregistered_layer_never_guesses(self):
        got = task_state.normalize("future_layer", "active")
        self.assertEqual("unknown", got["state"])
        self.assertFalse(got["known"])
        self.assertIn("不推断", got["boundary"])

    def test_runtime_context_shares_workspace_and_separates_runs(self):
        import tempfile
        from core.runtime import RunContext
        with tempfile.TemporaryDirectory() as tmp:
            one = RunContext.create(tmp, "wave-a", "1")
            two = RunContext.create(tmp, "wave-b", "1")
            self.assertEqual(one.workspace_id, two.workspace_id)
            self.assertNotEqual(one.run_id, two.run_id)
            self.assertTrue(one.attempt_id.startswith("attempt:"))


if __name__ == "__main__":
    unittest.main()
