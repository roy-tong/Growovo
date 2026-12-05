from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core import policy_lint

ROOT = Path(__file__).resolve().parents[1]
ATTESTATION = ROOT / "data/policies/owner-attested-discord.json"


def _attestation_moment(offset_hours=1):
    """装运的 owner 授权窗口里的一点。

    `test_shipped_policy_is_clean` 曾用墙上时钟跑 `lint()`，而装运的
    `owner-attested-discord.json` 窗口是有期限的（`window_end`）。到期那天起
    这条测试自己就红了——不是配置改了，是日历翻了。授权窗口到期在 lint 里是
    **warning**（写入方据此停手），不是配置冲突，所以这条测试要比的是「这份
    配置自相矛盾吗」，不是「今天几号」。时间点从装运文件本身读，窗口续期后
    不用改测试。
    """
    document = json.loads(ATTESTATION.read_text(encoding="utf-8"))
    start = datetime.fromisoformat(document["window_start"])
    return start + timedelta(hours=offset_hours)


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
        result = policy_lint.lint(ROOT / "data", now=_attestation_moment())
        self.assertEqual("PASS", result["status"], result)
        self.assertEqual([], result["errors"])
        self.assertEqual([], result["warnings"])

    def test_an_elapsed_attestation_warns_and_does_not_fail(self):
        """窗口到期是「该停手了」，不是「配置写错了」。

        `EXPIRED_OWNER_ATTESTATION` 落在 warnings 里，状态是
        `PASS_WITH_GAP`：写入方读到就停 Discord 渠道。若哪天有人把它挪进
        errors，装运策略会在到期次日起让家族 CI 硬红——而那时候真正该发生的是
        停手，不是改代码。
        """
        document = json.loads(ATTESTATION.read_text(encoding="utf-8"))
        after = datetime.fromisoformat(document["window_end"]) + timedelta(hours=1)
        result = policy_lint.lint(ROOT / "data", now=after)
        self.assertEqual("PASS_WITH_GAP", result["status"], result)
        self.assertEqual([], result["errors"], result)
        self.assertIn("EXPIRED_OWNER_ATTESTATION",
                      [row["code"] for row in result["warnings"]])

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
