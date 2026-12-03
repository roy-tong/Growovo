from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from core import policy_lint

ROOT = Path(__file__).resolve().parents[1]


class PolicyLintTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        shutil.copytree(ROOT / "data" / "policies", self.data / "policies")

    def mutate(self, name, change):
        path = self.data / "policies" / name
        document = json.loads(path.read_text(encoding="utf-8"))
        change(document)
        path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_shipped_policy_is_clean(self):
        result = policy_lint.lint(ROOT / "data")
        self.assertEqual("PASS", result["status"], result)
        self.assertEqual([], result["errors"])
        self.assertEqual([], result["warnings"])

    def test_expired_channel_hold_is_an_error(self):
        self.mutate("engagement-cycle.json",
                    lambda doc: doc.update({"channel_holds": {
                        "discord": "2026-11-25T23:59:00+08:00"}}))
        result = policy_lint.lint(
            self.data, now=datetime(2026, 12, 3, tzinfo=timezone.utc))
        self.assertEqual("FAIL", result["status"])
        self.assertIn("EXPIRED_CHANNEL_HOLD", [row["code"] for row in result["errors"]])

    def test_unknown_target_is_an_error(self):
        self.mutate("engagement-cycle.json",
                    lambda doc: doc["supply"].setdefault("wave_targets", {}).update(
                        {"ghost/reply": 1}))
        result = policy_lint.lint(self.data)
        self.assertEqual("FAIL", result["status"])
        self.assertIn("UNKNOWN_TARGET", [row["code"] for row in result["errors"]])

    def test_target_above_account_daily_cap_is_an_error(self):
        self.mutate("account-quotas.json",
                    lambda doc: doc["accounts"][0].update(
                        {"daily_caps": {"publish": 1}}))
        result = policy_lint.lint(self.data)
        self.assertEqual("FAIL", result["status"])
        self.assertIn("TARGET_EXCEEDS_DAILY_CAP",
                      [row["code"] for row in result["errors"]])

    def test_usage_aggregates_decision_traces(self):
        policy_lint.append_trace(self.data, {
            "policy_sha256": "sha256:a",
            "approved_targets": {"x/reply": 2},
            "planned": {"x/reply": 1},
            "shortfalls": {"x/reply": 1},
            "skipped_reasons": {"hour_quota_exhausted": 1},
        }, night="n1", wave="w1")
        policy_lint.append_trace(self.data, {
            "policy_sha256": "sha256:a",
            "approved_targets": {"x/reply": 2},
            "planned": {"x/reply": 2},
            "shortfalls": {},
            "skipped_reasons": {},
        }, night="n2", wave="w1")
        got = policy_lint.usage(self.data)
        self.assertEqual(2, got["runs"])
        self.assertEqual(3, got["by_action"]["x/reply"]["planned"])
        self.assertEqual(1, got["by_action"]["x/reply"]["shortfall"])
        self.assertEqual("hour_quota_exhausted", got["top_skips"][0]["reason"])

    def test_strategy_source_drift_is_an_error(self):
        strategy = json.loads((ROOT / "data/policies/supply-strategy.json")
                              .read_text(encoding="utf-8"))
        strategy["default"] = "definitely-not-the-packaged-default"
        (self.data / "policies/supply-strategy.json").write_text(
            json.dumps(strategy, ensure_ascii=False), encoding="utf-8")
        result = policy_lint.lint(self.data)
        self.assertEqual("FAIL", result["status"])
        self.assertIn("STRATEGY_SOURCE_DRIFT",
                      [row["code"] for row in result["errors"]])


if __name__ == "__main__":
    unittest.main()
