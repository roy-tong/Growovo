"""The shared scoped session wraps Growovo's CDP page without changing legacy callers."""
from __future__ import annotations

import unittest

from core import cdp


class FakePage:
    def __init__(self):
        self.url = "https://x.com/home"

    def title(self):
        return "X"

    def inner_text(self, selector):
        return "timeline"

    def goto(self, url, **kwargs):
        self.url = url

    def screenshot(self, path):
        return None

    def fill(self, selector, text):
        return None

    def click(self, selector):
        return None

    class Keyboard:
        def press(self, keys):
            return None

    keyboard = Keyboard()

    class Mouse:
        def wheel(self, x, y):
            return None

    mouse = Mouse()

    def wait_for_selector(self, selector, timeout=20000):
        return None

    def evaluate(self, script):
        return [{"title": "demo"}]


class CDPSessionTest(unittest.TestCase):
    def test_read_only_session_can_navigate_with_timeout_evaluate_scroll_but_not_fill(self):
        session = cdp.session_for(FakePage(), scope="read_only", site="x.com",
                                  read_scripts=("() => []",))
        self.assertTrue(cdp.guarded_goto(session, "https://x.com/explore", timeout_ms=15000))
        self.assertEqual([{"title": "demo"}], cdp.guarded_evaluate(session, "() => []"))
        self.assertEqual(4000, cdp.guarded_scroll(session, 4000)["delta_y"])
        with self.assertRaises(Exception):
            cdp.guarded_fill(session, "textarea", "hello")
        with self.assertRaises(Exception):
            cdp.guarded_evaluate(session, "document.click()", mutating=True)

    def test_read_only_session_refuses_unpinned_scripts(self):
        session = cdp.session_for(FakePage(), scope="read_only", site="x.com")
        with self.assertRaises(Exception):
            cdp.guarded_evaluate(session, "() => []")

    def test_write_session_requires_authorization(self):
        with self.assertRaises(Exception):
            cdp.session_for(FakePage(), scope="write_authorized", site="x.com")
        session = cdp.session_for(
            FakePage(), scope="write_authorized", site="x.com",
            authorization_token="owner-approved")
        cdp.guarded_fill(session, "textarea", "hello")
        cdp.guarded_click(session, "button")
        self.assertTrue(session.audit.verify())

    def test_webbridge_and_channel_runtime_integration(self):
        import io
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock

        from channels import hn
        from core import browser_write, x_read_bridge
        from core.bridge import wb

        session = wb.session_for(scope="read_only", site="x.com")
        with self.assertRaises(Exception):
            session.fill("textarea", "nope")

        class FakeAttach:
            def read_page(self, tab, max_chars=3000):
                return "Please verify you are human to continue"

        with self.assertRaises(Exception):
            x_read_bridge.assert_ready(FakeAttach(), 1)

        self.assertTrue(browser_write._hit_stop_word("x", "Checking your browser before accessing"))

        acq = cdp.runtime_module("acquisition")
        fake_records = [{
            "url": "https://example.org/hn",
            "metadata": {"object_id": "123", "title": "Show HN: Test", "points": 42,
                         "num_comments": 7, "created_at": "2026-12-10T00:00:00Z"},
        }]
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "hn.json"
            with mock.patch.object(acq, "fetch_hn_search", return_value=fake_records) as patched:
                rows = hn.search("test", limit=5, out=out_path, log=lambda *a, **k: None)
            patched.assert_called_once()
            self.assertEqual(1, len(rows))
            self.assertEqual("Show HN: Test", rows[0]["title"])
            self.assertEqual(42, rows[0]["points"])
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(1, len(saved["results"]))


if __name__ == "__main__":
    unittest.main()
