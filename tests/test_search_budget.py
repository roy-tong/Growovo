#!/usr/bin/env python3
"""X 只读搜索的预算与冷却：搜索也会触发 429。"""
import tempfile
import unittest
from datetime import datetime, timedelta

from core import search_budget


class SearchBudgetTest(unittest.TestCase):
    def test_fresh_state_allows_and_consumes(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime.now().astimezone()
            self.assertTrue(search_budget.check(tmp, now=now)["ok"])
            for _ in range(3):
                search_budget.consume(tmp, now=now)
            got = search_budget.check(tmp, now=now + timedelta(seconds=11))
            self.assertEqual(3, got["used"])
            self.assertTrue(got["ok"])

    def test_hourly_limit_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime.now().astimezone()
            for _ in range(12):
                search_budget.consume(tmp, now=now)
            got = search_budget.check(tmp, now=now + timedelta(seconds=11))
            self.assertFalse(got["ok"])
            self.assertEqual("search_budget_exhausted", got["reason"])

    def test_window_resets_after_hour(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime.now().astimezone()
            for _ in range(12):
                search_budget.consume(tmp, now=now)
            got = search_budget.check(tmp, now=now + timedelta(hours=1, seconds=1))
            self.assertTrue(got["ok"])
            self.assertEqual(0, got["used"])

    def test_cooldown_blocks_then_expires(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime.now().astimezone()
            search_budget.cooldown(tmp, now=now, seconds=1800)
            got = search_budget.check(tmp, now=now + timedelta(minutes=5))
            self.assertFalse(got["ok"])
            self.assertEqual("search_cooldown", got["reason"])
            got = search_budget.check(tmp, now=now + timedelta(minutes=31))
            self.assertTrue(got["ok"])

    def test_rate_limit_markers(self):
        self.assertTrue(search_budget.is_rate_limited_text("Rate limit exceeded"))
        self.assertTrue(search_budget.is_rate_limited_text("出错了。请稍后重试。"))
        self.assertFalse(search_budget.is_rate_limited_text("normal timeline"))


if __name__ == "__main__":
    unittest.main()
