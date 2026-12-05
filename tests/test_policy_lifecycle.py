"""策略生命周期只读报告：按原因码统计、分类、样本与会话边界。"""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from core import policy_lifecycle


def write_wave(root: Path, night: str, name: str, *, planned: int = 10,
               skipped=None, results=None) -> Path:
    folder = root / "state" / ("engagement-%s" % night)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(json.dumps({
        "night": night, "wave": name, "planned": planned,
        "skipped": skipped or [], "results": results or [],
    }, ensure_ascii=False), encoding="utf-8")
    return path


class PolicyLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lifecycle-"))
        self.now = datetime(2026, 12, 1, 12, 0, 0)

    def tearDown(self) -> None:
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed(self):
        write_wave(self.tmp, "2026-11-30", "wave-01.json", planned=4,
                   skipped=[
                       {"channel": "x", "action": "reply", "reason": "hour_quota_exhausted"},
                       {"channel": "x", "action": "reply", "reason": "hour_quota_exhausted"},
                       {"channel": "github", "action": "reply", "reason": "actor_cap"},
                       {"channel": "github", "action": "publish", "reason": "already_done"},
                       {"channel": "x", "action": "reply", "reason": "brand_new_rule"},
                   ],
                   results=[{"result": "committed"}, {"result": "failed"}])
        write_wave(self.tmp, "2026-11-29", "wave-02.json", planned=6,
                   skipped=[{"channel": "x", "action": "reply", "reason": "actor_cap"}])
        # 窗口外的旧夜：不能被算进来
        write_wave(self.tmp, "2026-09-01", "wave-99.json", planned=100,
                   skipped=[{"channel": "x", "action": "reply", "reason": "actor_cap"}] * 50)

    def test_window_only_counts_nights_inside_the_window(self):
        self._seed()
        payload = policy_lifecycle.report(self.tmp, days=7, now=self.now)
        self.assertEqual(2, payload["window"]["waves"])
        self.assertEqual(10, payload["window"]["planned"])
        self.assertEqual(6, payload["window"]["skipped"])
        self.assertEqual("2026-11-29", payload["window"]["from_night"])
        self.assertEqual("2026-11-30", payload["window"]["to_night"])

    def test_reasons_are_counted_and_classified(self):
        self._seed()
        payload = policy_lifecycle.report(self.tmp, days=7, now=self.now)
        rows = {row["reason"]: row for row in payload["rules"]}
        self.assertEqual(2, rows["hour_quota_exhausted"]["hits"])
        self.assertEqual("quota", rows["hour_quota_exhausted"]["stage"])
        self.assertEqual("policy", rows["hour_quota_exhausted"]["category"])
        self.assertEqual(2, rows["actor_cap"]["hits"])
        self.assertEqual(2, rows["actor_cap"]["waves"])
        self.assertEqual("candidate", rows["already_done"]["category"])
        # 占比是描述性的，不当作结论
        self.assertAlmostEqual(0.3333, rows["hour_quota_exhausted"]["share_of_skips"], places=3)

    def test_unknown_reason_is_reported_not_swallowed(self):
        self._seed()
        payload = policy_lifecycle.report(self.tmp, days=7, now=self.now)
        unregistered = [row["reason"] for row in payload["unregistered_reasons"]]
        self.assertEqual(["brand_new_rule"], unregistered)
        self.assertIn("brand_new_rule", policy_lifecycle.render(payload))

    def test_never_hit_rules_are_a_review_hint_not_a_verdict(self):
        self._seed()
        payload = policy_lifecycle.report(self.tmp, days=7, now=self.now)
        never = {row["reason"] for row in payload["never_hit_policy_rules"]}
        self.assertIn("approval_missing", never)
        self.assertNotIn("actor_cap", never)
        # 只收产品自己的规则；候选/容量/平台事实不进这张表
        self.assertNotIn("already_done", never)
        self.assertIn("不等于无效", policy_lifecycle.render(payload))

    def test_small_sample_keeps_the_conclusion_open(self):
        self._seed()
        payload = policy_lifecycle.report(self.tmp, days=7, now=self.now)
        self.assertFalse(payload["sample"]["sufficient"])
        self.assertIn("样本不足", payload["sample"]["wording"])
        self.assertIn("样本不足", policy_lifecycle.render(payload))

    def test_unmeasured_dimensions_are_named(self):
        self._seed()
        payload = policy_lifecycle.report(self.tmp, days=7, now=self.now)
        for key in ("conflicts", "business_contribution", "negative_impact"):
            self.assertIn(key, payload["not_measured"])
        self.assertIn("不是业务贡献", payload["boundary"])

    def test_report_is_read_only_and_survives_broken_files(self):
        self._seed()
        broken = self.tmp / "state" / "engagement-2026-11-30" / "wave-bad.json"
        broken.write_text("{not json", encoding="utf-8")
        before = {str(p): p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
        payload = policy_lifecycle.report(self.tmp, days=7, now=self.now)
        after = {str(p): p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual([str(broken)], payload["window"]["unreadable"])

    def test_missing_state_dir_is_empty_not_an_error(self):
        payload = policy_lifecycle.report(self.tmp, days=7, now=self.now)
        self.assertEqual(0, payload["window"]["waves"])
        self.assertEqual([], payload["rules"])
        self.assertFalse(payload["sample"]["sufficient"])
        self.assertIn("样本不足", policy_lifecycle.render(payload))

    def test_concentration_is_exposed(self):
        self._seed()
        write_wave(self.tmp, "2026-11-22", "wave-a.json", planned=1,
                   skipped=[{"channel": "x", "action": "reply", "reason": "wave_target_met"}] * 20)
        payload = policy_lifecycle.report(self.tmp, days=14, now=self.now)
        self.assertEqual("2026-11-22", payload["window"]["busiest_night"])
        self.assertGreater(payload["window"]["busiest_night_share"], 0.5)


    def test_scheduled_account_mismatch_is_classified_as_identity_policy(self):
        self.assertEqual({"stage": "identity", "category": "policy"},
                         policy_lifecycle._classify("scheduled_account_mismatch"))


if __name__ == "__main__":
    unittest.main()
