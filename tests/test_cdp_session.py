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


class CDPSessionTest(unittest.TestCase):
    def test_read_only_session_can_navigate_but_not_fill(self):
        session = cdp.session_for(FakePage(), scope="read_only", site="x.com")
        self.assertTrue(cdp.guarded_goto(session, "https://x.com/explore"))
        with self.assertRaises(Exception):
            cdp.guarded_fill(session, "textarea", "hello")

    def test_write_session_requires_authorization(self):
        with self.assertRaises(Exception):
            cdp.session_for(FakePage(), scope="write_authorized", site="x.com")
        session = cdp.session_for(
            FakePage(), scope="write_authorized", site="x.com",
            authorization_token="owner-approved")
        cdp.guarded_fill(session, "textarea", "hello")
        cdp.guarded_click(session, "button")
        self.assertTrue(session.audit.verify())


if __name__ == "__main__":
    unittest.main()
