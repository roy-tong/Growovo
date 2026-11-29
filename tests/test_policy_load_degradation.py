#!/usr/bin/env python3
"""策略读取的降级必须留痕：读坏了不能照常跑完还说"一切正常"。

这是"策略静默降级"那一类问题的守卫。原来的形态是：

    except (OSError, json.JSONDecodeError):
        got = {}          # 然后回落 DEFAULT_POLICY
                          # 输出里没有任何痕迹

于是一份写坏的 `policies/engagement-cycle.json` 会让定时任务用**默认节奏**
跑完一整波，报告、manifest、`effective_policy.sha256` 全都正常——
`sha256` 甚至会给这次降级盖一个"确定性"的章。更糟的是同一个文件在
`mkt.py` 里是裸 `json.loads`，手工命令当场崩，定时链路安静跑完：
同一份配置两套失败模式。

这里锁四件事：

1. 文件在但解析不了 → `status` 是 invalid，`defaults` 为真，结构化报告里带原因。
2. 这种情况**必须**向 stderr 告警（一次），不能沉默。
3. 文件不存在 → `status` 是 missing，报告里能查到，但**不**告警
   （新装或刻意不配置是正常状态，对它告警会把真正的坏文件淹掉）。
4. `plan()` 把这份报告带进计划结果，`write_manifest()` 把它写进持久 manifest，
   所以一次降级在事后可查。
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import engagement_cycle as cycle
from core import run_manifest
from core.ledger import Ledger

CASES = (
    ("truncated", '{"window": {"start_hour": 22'),
    ("wrong_type", '[1, 2, 3]'),
    ("empty", ''),
)


class PolicyLoadReportTest(unittest.TestCase):
    def setUp(self):
        cycle._WARNED_POLICY_LOADS.clear()  # noqa: SLF001

    def _data(self, tmp, text=None):
        data = Path(tmp)
        (data / "policies").mkdir(exist_ok=True)
        if text is not None:
            (data / "policies" / "engagement-cycle.json").write_text(text, encoding="utf-8")
        return data

    def test_a_broken_file_is_reported_as_invalid_not_as_nothing(self):
        for name, text in CASES:
            with tempfile.TemporaryDirectory() as tmp:
                report = cycle.policy_load_report(self._data(tmp, text))
            self.assertIn(report["status"],
                          (cycle.POLICY_LOAD_INVALID, cycle.POLICY_LOAD_UNREADABLE), name)
            self.assertTrue(report["defaults"], name)
            self.assertTrue(str(report["error"]).strip(), name)

    def test_a_missing_file_is_reported_but_does_not_warn(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = cycle.policy_load_report(self._data(tmp))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                policy = cycle.load_policy(self._data(tmp))
        self.assertEqual(cycle.POLICY_LOAD_MISSING, report["status"])
        self.assertEqual("", err.getvalue(), "文件不存在不该告警")
        self.assertEqual(cycle.DEFAULT_POLICY["interleave"]["priority"],
                         policy["interleave"]["priority"])

    def test_a_good_file_is_reported_as_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = cycle.policy_load_report(
                self._data(tmp, json.dumps({"bridge": {"session": "ovo-night-run"}})))
        self.assertEqual(cycle.POLICY_LOAD_OK, report["status"])
        self.assertFalse(report["defaults"])
        self.assertEqual("", report["error"])

    def test_loading_a_broken_file_warns_loudly(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self._data(tmp, CASES[0][1])
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                cycle.load_policy(data)
        text = err.getvalue()
        self.assertIn("策略文件不可用", text)
        self.assertIn("engagement-cycle.json", text)

    def test_the_warning_fires_once_per_file_not_once_per_wave(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self._data(tmp, CASES[0][1])
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                for _ in range(5):
                    cycle.load_policy(data)
        self.assertEqual(1, err.getvalue().count("策略文件不可用"))


class DegradationReachesTheReportTest(unittest.TestCase):
    """降级要能到达用户看得到的地方：计划结果与持久 manifest。"""

    def setUp(self):
        cycle._WARNED_POLICY_LOADS.clear()  # noqa: SLF001

    def test_plan_carries_the_load_report(self):
        policy = json.loads(json.dumps(cycle.DEFAULT_POLICY))
        now = cycle._now()  # noqa: SLF001
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "policies").mkdir()
            (data / "policies" / "engagement-cycle.json").write_text(
                CASES[0][1], encoding="utf-8")
            report = cycle.policy_load_report(data)
            with contextlib.redirect_stderr(io.StringIO()):
                got = cycle.plan([], policy, ledger=Ledger(data / "ledger.jsonl"), now=now,
                                 data_dir=data, policy_load=report)
        self.assertEqual(cycle.POLICY_LOAD_INVALID, got["policy_load"]["status"])
        self.assertTrue(got["policy_load"]["defaults"])

    def test_plan_without_a_report_says_injected(self):
        policy = json.loads(json.dumps(cycle.DEFAULT_POLICY))
        with tempfile.TemporaryDirectory() as tmp:
            got = cycle.plan([], policy, ledger=Ledger(Path(tmp) / "ledger.jsonl"),
                             now=cycle._now())  # noqa: SLF001
        self.assertEqual("injected", got["policy_load"]["status"])
        self.assertFalse(got["policy_load"]["defaults"])

    def test_manifest_records_whether_defaults_were_used(self):
        policy = json.loads(json.dumps(cycle.DEFAULT_POLICY))
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "policies").mkdir()
            (data / "policies" / "engagement-cycle.json").write_text(
                CASES[0][1], encoding="utf-8")
            manifest = run_manifest.write_manifest(
                data, source_dir=Path(__file__).resolve().parents[1],
                queue_path=data / "queue.json", policy=policy, night="2026-11-29",
                wave="2205", campaign="night-2026-11-29-w2205", session="growovo",
                preflight={}, policy_load=cycle.policy_load_report(data))
            written = json.loads(Path(manifest["manifest_path"]).read_text(encoding="utf-8"))
        self.assertEqual(cycle.POLICY_LOAD_INVALID, written["policy_load"]["status"])
        self.assertTrue(written["policy_load"]["defaults"])
        self.assertTrue(str(written["policy_load"]["error"]).strip())


if __name__ == "__main__":
    unittest.main()
