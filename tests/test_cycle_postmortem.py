"""收尾复盘：逐波回执、失败分类、业务读数、未决项与优化项。

锁四件事：
* 复盘数字来自波次文件，不重算、不美化；
* 未登记的原因码不猜类别，进未决项；
* 业务读数缺失时明说 not_included，不拿 committed 顶替；
* 复盘文件不覆盖：同 digest 幂等，不同 digest 要 --force 并记 supersedes。
"""
import json
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from core import cycle_postmortem


def write_wave(root: Path, night: str, name: str, **payload) -> Path:
    folder = root / "state" / ("engagement-%s" % night)
    folder.mkdir(parents=True, exist_ok=True)
    # 不写 wave 字段：wave id 由文件名派生，和真实波次文件一致
    body = {"night": night}
    body.update(payload)
    path = folder / name
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return path


class PostmortemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="postmortem-"))
        self.now = datetime(2026, 12, 1, 12, 0, 0)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed(self):
        write_wave(
            self.tmp, "2026-11-30", "wave-01.json", planned=4, ok=True,
            supply={"x/reply": {"configured": 4, "scheduled": 4}},
            results=[
                {"channel": "x", "action": "reply", "result": "committed"},
                {"channel": "x", "action": "reply", "result": "committed"},
                {"channel": "x", "action": "reply", "result": "failed",
                 "reason": "permission_denied", "error": "403"},
                {"channel": "x", "action": "reply", "result": "blocked",
                 "reason": "brand_new_rule"},
            ],
            inbox={"collected": 3, "pending_text": 0, "errors": {}},
            content={"actions": 4, "focus_floor_met": False})
        # 收件读数取最后一波：pending_text 放在这里才不会被当成 0
        write_wave(
            self.tmp, "2026-11-30", "wave-02.json", planned=2, ok=False,
            inbox={"collected": 1, "pending_text": 2, "errors": {}},
            results=[{"channel": "github", "action": "reply", "result": "indeterminate",
                      "reason": ""}])

    def test_receipts_come_from_wave_files(self):
        self._seed()
        payload = cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        rows = {row["wave"]: row for row in payload["receipts"]}
        self.assertEqual(2, len(rows))
        self.assertEqual(4, rows["01"]["planned"])
        self.assertEqual(2, rows["01"]["committed"])
        self.assertEqual({"committed": 2, "failed": 1, "blocked": 1},
                         rows["01"]["results"])
        self.assertEqual(2, payload["totals"]["committed"])

    def test_failure_classification_uses_the_shared_catalog(self):
        self._seed()
        payload = cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        rows = {row["reason"]: row for row in payload["failures"]["rows"]}
        self.assertEqual("platform", rows["permission_denied"]["category"])
        self.assertTrue(rows["permission_denied"]["classified"])
        # 运行时状态兜底分类：没有原因码时不当成已登记
        self.assertEqual("unknown", rows["result:indeterminate"]["category"])
        self.assertFalse(rows["result:indeterminate"]["classified"])

    def test_engine_result_states_are_registered(self):
        """引擎真实产出的结果状态必须能归因；否则整晚的缺口读不出来。"""
        self.assertEqual("candidate", cycle_postmortem.RESULT_CATEGORY["target_rejected"]["category"])
        self.assertEqual("platform",
                         cycle_postmortem.RESULT_CATEGORY["unavailable_or_unrenderable"]["category"])
        declared = set(cycle_postmortem.RESULT_CATEGORY)
        write_wave(self.tmp, "2026-11-30", "wave-01.json", planned=2, ok=True,
                   results=[{"channel": "x", "action": "reply", "result": state}
                            for state in sorted(declared)])
        write_wave(self.tmp, "2026-11-30", "wave-02.json", planned=1, ok=True,
                   results=[{"channel": "x", "action": "reply", "result": "brand_new_state"}])
        payload = cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        unregistered = payload["failures"]["unregistered"]
        # 只有真正没见过的状态才进未决项
        self.assertEqual(["result:brand_new_state"], unregistered)

    def test_unregistered_reason_becomes_an_open_item(self):
        self._seed()
        payload = cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        self.assertIn("brand_new_rule", payload["failures"]["unregistered"])
        items = {item["id"]: item for item in payload["open_items"]}
        self.assertIn("unregistered-reason-codes", items)
        self.assertIn("brand_new_rule", items["unregistered-reason-codes"]["detail"])
        proposals = {row["id"]: row for row in payload["optimizations"]}
        self.assertIn("register-reason-codes", proposals)
        self.assertFalse(proposals["register-reason-codes"]["auto_apply"])

    def test_business_readings_are_not_invented(self):
        self._seed()
        payload = cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        self.assertEqual("not_included", payload["business"]["status"])
        self.assertEqual("not_claimed", payload["business"]["attribution"])
        self.assertTrue(payload["business"]["readings_gap"])
        items = {item["id"] for item in payload["open_items"]}
        self.assertIn("business-readings", items)

    def test_engine_error_and_queue_gaps_are_listed(self):
        self._seed()
        payload = cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        items = {item["id"]: item for item in payload["open_items"]}
        self.assertIn("engine-errors", items)
        self.assertIn("02", items["engine-errors"]["detail"])
        self.assertIn("inbox-pending-text", items)
        self.assertIn("content-gate-misses", items)
        self.assertEqual("attention", payload["status"])

    def test_build_is_read_only(self):
        self._seed()
        wave = self.tmp / "state" / "engagement-2026-11-30" / "wave-01.json"
        before = wave.read_bytes()
        cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        self.assertEqual(before, wave.read_bytes())
        self.assertFalse((self.tmp / "state" / "postmortem").exists())

    def test_digest_is_stable_across_timestamps(self):
        self._seed()
        first = cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        later = cycle_postmortem.build(self.tmp, "2026-11-30",
                                       now=datetime(2026, 12, 2, 9, 0, 0))
        self.assertEqual(first["digest"], later["digest"])
        self.assertNotEqual(first["generated_at"], later["generated_at"])

    def test_write_is_idempotent_but_refuses_to_overwrite(self):
        self._seed()
        payload = cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        first = cycle_postmortem.write(self.tmp, payload)
        target = Path(first["path"])
        self.assertTrue(target.is_file())
        second = cycle_postmortem.write(self.tmp, payload)
        self.assertEqual(first["digest"], second["digest"])
        changed = dict(payload, case_id="case-x")
        with self.assertRaises(ValueError):
            cycle_postmortem.write(self.tmp, changed)
        forced = cycle_postmortem.write(self.tmp, changed, overwrite=True)
        record = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual("case-x", record["case_id"])
        self.assertNotEqual(payload["digest"], forced["digest"])
        self.assertEqual(forced["digest"], record["digest"])
        self.assertEqual(payload["digest"], record["supersedes"]["digest"])

    def test_missing_waves_is_a_clear_error(self):
        with self.assertRaises(ValueError):
            cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)

    def test_render_states_the_boundary(self):
        self._seed()
        payload = cycle_postmortem.build(self.tmp, "2026-11-30", now=self.now)
        text = cycle_postmortem.render(payload)
        self.assertIn("业务读数：not_included", text)
        self.assertIn("未决项", text)
        self.assertIn("边界", text)


class RealWavePostmortemTests(unittest.TestCase):
    """仓库内有真实波次时跑一遍；没有就跳过（产品可单独取用）。"""

    def test_latest_night_builds_from_real_waves(self):
        root = Path(__file__).resolve().parents[1] / "data"
        if not any((root / "state").glob("engagement-*")):
            self.skipTest("no persisted waves in this checkout")
        payload = cycle_postmortem.build(root)
        self.assertTrue(payload["receipts"])
        self.assertEqual(payload["night"], payload["night"].strip())
        self.assertIn(payload["business"]["status"],
                      {"not_included", "unknown", "valid", "invalid", "INSUFFICIENT_EVIDENCE"})


if __name__ == "__main__":
    unittest.main()
