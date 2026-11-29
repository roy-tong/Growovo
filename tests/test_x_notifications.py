#!/usr/bin/env python3
"""X 互动回读：通知分类、滚动去重与并发跳过。

只做纯解析和 mock 浏览器调用；不发真实消息。
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from channels.x import read_notifications


class ParseItemsTest(unittest.TestCase):
    def test_classifies_follows_replies_likes(self):
        rows = [
            "Em Bambi 🦌 关注了你· 11月28日",
            "Cobus Greyling followed you",
            "Tarik 喜欢了你的回复· 11月27日",
            "@elliwoodtong agreed on retries especially. they look like normal calls",
        ]
        got = read_notifications.parse_items(rows)
        self.assertIn("Em Bambi 🦌", got["follows"])
        self.assertIn("Cobus Greyling", got["follows"])
        self.assertIn("Tarik", got["likes"])
        self.assertEqual(1, len(got["replies"]))

    def test_empty_rows_are_ignored(self):
        got = read_notifications.parse_items(["", "   ", None])
        self.assertEqual({"follows": [], "replies": [], "likes": []}, got)


class ReadNotificationsTest(unittest.TestCase):
    def _fake(self):
        fake = mock.Mock()
        fake.ensure_managed_tab.return_value = 11
        fake.observe_identity.return_value = {"handle": "elliwoodtong"}
        fake.read_page.return_value = "通知\nNotifications"
        return fake

    def test_read_dedupes_across_scrolls_and_saves(self):
        def payload(data):
            return json.dumps(data, ensure_ascii=False)
        first = {"follows": ["A 关注了你"], "replies": ["@elliwoodtong hi"],
                 "likes": ["B 喜欢了你的回复"]}
        second = {"follows": ["A 关注了你", "C 关注了你"],
                  "replies": ["@elliwoodtong hi", "@elliwoodtong again"], "likes": []}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(read_notifications, "BrowserAttach", return_value=self._fake()), \
                    mock.patch.object(read_notifications.wb, "nav"), \
                    mock.patch.object(read_notifications.wb, "js",
                                      side_effect=[payload(first), "ok", payload(second)]), \
                    mock.patch.object(read_notifications.wb.time, "sleep"):
                got = read_notifications.read(tmp, data_dir=tmp, scrolls=2)
            self.assertEqual(2, got["counts"]["follows"])
            self.assertEqual(2, got["counts"]["replies"])
            self.assertEqual(1, got["counts"]["likes"])
            self.assertEqual("webmonitor_observed", got["login_status"])
            self.assertTrue(Path(got["saved"]).is_file())

    def test_second_read_skips_while_lock_is_held(self):
        import re
        from core.storage import FileLock
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            state.mkdir(parents=True, exist_ok=True)
            session = re.sub(r"[^A-Za-z0-9_.-]+", "_",
                             str(read_notifications.wb.SESSION or "default"))
            held = FileLock(state / ("x-notifications-%s.lock" % session))
            self.assertTrue(held.acquire())
            try:
                with mock.patch.object(read_notifications, "BrowserAttach") as attach:
                    got = read_notifications.read(Path(tmp) / "shots", data_dir=tmp)
                attach.assert_not_called()
                self.assertEqual("read_in_progress", got["login_status"])
            finally:
                held.release()


if __name__ == "__main__":
    unittest.main()
