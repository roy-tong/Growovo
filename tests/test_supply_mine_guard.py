#!/usr/bin/env python3
"""挖矿与写窗口互斥：2026-11-29 480 任务里挖矿抢 X 标签页导致波次空转。"""
import ast
import fcntl
import json
import tempfile
import unittest

from tests.support_supply_fixture import write_family_facts
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from core import engagement_cycle, supply_mine


class WriteWindowGuardTest(unittest.TestCase):
    def test_recent_x_write_blocks_mining(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            write_family_facts(data)
            now = datetime.now().astimezone()
            row = {"ts": (now - timedelta(seconds=30)).isoformat(timespec="seconds"),
                   "channel": "x", "action": "reply", "result": "committed"}
            (data / "ledger.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
            self.assertEqual("recent_x_write", supply_mine.write_window_active(data, now=now))
            self.assertIsNone(supply_mine.write_window_active(data, now=now, quiet_sec=10))

    def test_wave_lock_held_blocks_mining(self):
        """真信号是波次执行锁本身，不是作业状态表。

        旧版本这里手写 `cycle-jobs-state.json` 里 `status: running` 当 fixture，
        而生产代码从不写这个值（作业只在结算后落盘），于是测试通过、分支永久
        死掉。现在用 `engagement_cycle.lock_path()` 拿真实那把锁来测。
        """
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            path = engagement_cycle.lock_path(data)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab") as held:
                fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    self.assertTrue(supply_mine.wave_lock_held(data))
                    self.assertEqual("wave_running", supply_mine.write_window_active(data))
                finally:
                    fcntl.flock(held.fileno(), fcntl.LOCK_UN)
            self.assertFalse(supply_mine.wave_lock_held(data))

    def test_job_state_is_not_a_wave_signal(self):
        """作业状态表里出现 running/started 也不能让挖掘停下——那不是活锁。"""
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "state").mkdir()
            (data / "state" / "cycle-jobs-state.json").write_text(
                json.dumps({"jobs": {"j1": {"status": "running"},
                                     "j2": {"status": "started"}}}), encoding="utf-8")
            self.assertIsNone(supply_mine.write_window_active(data))

    def test_guard_does_not_read_job_state_file(self):
        """静态守卫：守卫实现里不许再出现作业状态路径，声明与执行必须一致。

        只扫代码、不扫 docstring——docstring 里写"这里曾经读什么"是记录，不是行为。
        """
        tree = ast.parse(Path(supply_mine.__file__).read_text(encoding="utf-8"))
        func = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name == "wave_lock_held")
        body = [node for node in func.body
                if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                        and isinstance(node.value.value, str))]
        literals = {node.value for chunk in body for node in ast.walk(chunk)
                    if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        self.assertNotIn("cycle-jobs-state", literals)
        self.assertNotIn("running", literals)
        self.assertNotIn("started", literals)

    def test_quiet_state_allows_mining(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(supply_mine.write_window_active(Path(tmp)))

    def test_mine_x_skips_without_navigation_when_wave_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            write_family_facts(data)
            now = datetime.now().astimezone()
            row = {"ts": now.isoformat(timespec="seconds"), "channel": "x"}
            (data / "ledger.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
            attach = mock.Mock()
            attach.attach_site.return_value = 11
            attach.observe_identity.return_value = {"screen_name": "elliwoodtong"}
            got = supply_mine.mine_x(data, queries=["q"], attach=attach, now=now)
            self.assertFalse(got["ok"])
            # 判决必须能被调用方读出来：没有 skipped，调度器会把"按策略等待"
            # 记成失败的挖掘，任务落 blocked 再也回不来。
            self.assertTrue(got["skipped"])
            self.assertEqual("wave_active", got["reason"])
            self.assertEqual("recent_x_write", got["detail"])
            attach.route_spa.assert_not_called()

    def test_mine_x_returns_to_home_after_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            write_family_facts(data)
            attach = mock.Mock()
            attach.attach_site.return_value = 11
            attach.observe_identity.return_value = {"screen_name": "elliwoodtong"}
            attach.eval.return_value = []
            got = supply_mine.mine_x(data, queries=["q"], attach=attach, sleep=lambda *_: None)
            calls = [call.args for call in attach.route_spa.call_args_list]
            self.assertIn((11, "https://x.com/home"), calls)
            # 回落失败也不能静默：账本里要能看到这一轮到底有没有把标签页还回去。
            self.assertEqual("ok", got.get("tab_reset"))


if __name__ == "__main__":
    unittest.main()


class SearchBudgetIntegrationTest(unittest.TestCase):
    """搜索也会触发 429：预算耗尽/限流页必须停止，而不是继续翻页。"""

    def _attach(self):
        attach = mock.Mock()
        attach.attach_site.return_value = 11
        attach.observe_identity.return_value = {"screen_name": "elliwoodtong"}
        attach.route_spa.return_value = "spa"
        return attach

    def test_exhausted_budget_skips_without_navigation(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            write_family_facts(data)
            now = datetime.now().astimezone()
            (data / "state").mkdir()
            (data / "state" / "search-budget-x.json").write_text(json.dumps({
                "window_start": now.isoformat(timespec="seconds"),
                "count": 12,
                "last_query_at": now.isoformat(timespec="seconds"),
            }), encoding="utf-8")
            attach = self._attach()
            got = supply_mine.mine_x(data, queries=["q"], attach=attach, now=now)
            self.assertTrue(got.get("skipped"))
            self.assertEqual("search_budget_exhausted", got["reason"])
            attach.route_spa.assert_not_called()

    def test_rate_limited_page_sets_cooldown_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            write_family_facts(data)
            now = datetime.now().astimezone()
            attach = self._attach()

            def dispatch(*args):
                code = args[-1] if args else ""
                if "document.body" in str(code):
                    return "Rate limit exceeded. Please try again later."
                return []

            attach.eval.side_effect = dispatch
            got = supply_mine.mine_x(data, queries=["q1", "q2"], attach=attach,
                                     now=now, sleep=lambda *_: None)
            self.assertEqual("rate_limited", got.get("stop_reason"))
            state = json.loads((data / "state" / "search-budget-x.json").read_text())
            self.assertIn("cooldown_until", state)

            attach.route_spa.reset_mock()
            blocked = supply_mine.mine_x(data, queries=["q3"], attach=attach,
                                         now=now + timedelta(minutes=5),
                                         sleep=lambda *_: None)
            self.assertTrue(blocked.get("skipped"))
            self.assertEqual("search_cooldown", blocked["reason"])
            attach.route_spa.assert_not_called()
