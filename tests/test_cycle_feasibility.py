#!/usr/bin/env python3
"""Large scheduled jobs must pass feasibility before approval (AGENTS.md)."""
import json
import tempfile
import unittest
from pathlib import Path

from core import cycle_feasibility, policy_source


def queue_row(index: int) -> dict:
    return {"channel": "x", "action": "reply",
            "target": "https://x.com/a/status/%d" % index,
            "text": "peer context reply", "actor": "a"}


class CycleFeasibilityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        (self.data / "policies").mkdir()
        for index in range(5):
            (self.data / ("q%d.json" % index)).write_text(
                json.dumps([queue_row(index)]), encoding="utf-8")
        jobs = [{"id": "w%d" % index, "kind": "wave",
                 "at": "2026-12-01T22:%02d:00+08:00" % index,
                 "queue": "q%d.json" % index} for index in range(5)]
        self.config = self.data / "jobs.json"
        self.config.write_text(json.dumps({"version": 1, "jobs": jobs}),
                               encoding="utf-8")

    def write_policy(self, policy):
        (self.data / "policies" / "engagement-cycle.json").write_text(
            json.dumps(policy), encoding="utf-8")

    def test_large_feasible_job_gets_a_receipt(self):
        receipt, path = cycle_feasibility.evaluate(self.data, self.config)
        self.assertEqual("FEASIBLE", receipt["status"])
        self.assertEqual(5, receipt["waves"])
        self.assertEqual(5, receipt["actions"])
        self.assertTrue(path.is_file())

    def test_infeasible_large_job_cannot_be_signed(self):
        policy = json.loads(json.dumps(policy_source.DEFAULT_POLICY))
        policy["platforms"]["x"]["reply"]["per_hour"] = 1
        policy["supply"]["wave_targets"] = {"x/reply": 41}
        self.write_policy(policy)
        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)
        self.assertEqual("INFEASIBLE", receipt["status"])
        with self.assertRaises(cycle_feasibility.FeasibilityError):
            cycle_feasibility.require_feasible(self.data, self.config)

    def test_unreadable_queue_is_indeterminate_not_feasible(self):
        (self.data / "q0.json").write_text("not json", encoding="utf-8")
        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)
        self.assertEqual("INDETERMINATE", receipt["status"])
        self.assertFalse(receipt["feasible"])
        with self.assertRaisesRegex(cycle_feasibility.FeasibilityError, "INDETERMINATE"):
            cycle_feasibility.require_feasible(self.data, self.config)

    def test_unreadable_small_job_cannot_skip_the_gate(self):
        self.config.write_text(json.dumps({
            "version": 1, "jobs": [{"id": "w1", "kind": "wave",
                                    "at": "2026-12-01T22:00:00+08:00", "queue": "q0.json"}],
        }), encoding="utf-8")
        (self.data / "q0.json").write_text("not json", encoding="utf-8")
        with self.assertRaisesRegex(cycle_feasibility.FeasibilityError, "INDETERMINATE"):
            cycle_feasibility.require_feasible(self.data, self.config)

    def test_small_job_does_not_require_a_receipt(self):
        self.config.write_text(json.dumps({
            "version": 1,
            "jobs": [{"id": "w1", "kind": "wave",
                      "at": "2026-12-01T22:00:00+08:00", "queue": "q0.json"}],
        }), encoding="utf-8")
        got = cycle_feasibility.require_feasible(self.data, self.config)
        self.assertEqual("NOT_REQUIRED", got["status"])


if __name__ == "__main__":
    unittest.main()
