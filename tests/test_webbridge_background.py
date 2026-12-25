#!/usr/bin/env python3
"""Non-intrusive background WebBridge behavior & channel migration regression tests.

All tests are offline (mocked WebBridge transport), zero real browser calls, zero real sends.
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core import browser_attach, browser_write, cdp, webbridge_page
from core.bridge import wb, x_engine


class BackgroundTabIsolationTest(unittest.TestCase):
    def test_ensure_managed_tab_never_hijacks_users_active_tab(self):
        attach = browser_attach.BrowserAttach("bg-test")
        browser_tabs = [
            {"tabId": 101, "url": "https://x.com/home", "active": True},
        ]
        session_tabs = []
        calls = []

        def fake_call(tool, _timeout=180, **kwargs):
            calls.append((tool, kwargs))
            if tool == "list_tabs":
                return {"ok": True, "data": {"tabs": list(session_tabs)}}
            if tool == "list_browser_tabs":
                return {"ok": True, "data": {"tabs": list(browser_tabs)}}
            if tool == "attach_tab":
                raise AssertionError("should never attach user's active foreground tab")
            return {"ok": True, "data": {}}

        def fake_nav(_tab, url, new_tab=False, group_title=None):
            session_tabs.append({"tabId": 202, "url": url, "active": False, "borrowed": False})
            return {"success": True, "tabId": 202, "url": url}

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(wb, "call", side_effect=fake_call), \
                mock.patch.object(wb, "nav", side_effect=fake_nav) as nav:
            got = attach.ensure_managed_tab(
                tmp, "x", "https://x.com/home", "OVO engagement cycle")

        self.assertEqual(202, got)
        nav.assert_called_once_with(
            None, "https://x.com/home", new_tab=True, group_title="OVO engagement cycle")

    def test_ensure_managed_tab_reuses_inactive_user_tab_over_active(self):
        attach = browser_attach.BrowserAttach("bg-test")
        browser_tabs = [
            {"tabId": 101, "url": "https://x.com/home", "active": True},
            {"tabId": 102, "url": "https://x.com/notifications", "active": False},
        ]
        session_tabs = []
        attached = []

        def fake_call(tool, _timeout=180, **kwargs):
            if tool == "list_tabs":
                return {"ok": True, "data": {"tabs": list(session_tabs)}}
            if tool == "list_browser_tabs":
                return {"ok": True, "data": {"tabs": list(browser_tabs)}}
            if tool == "attach_tab":
                attached.append(kwargs.get("tabId"))
                session_tabs.append(browser_tabs[1])
                return {"ok": True}
            return {"ok": True, "data": {}}

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(wb, "call", side_effect=fake_call), \
                mock.patch.object(wb, "nav") as nav:
            got = attach.ensure_managed_tab(
                tmp, "x", "https://x.com/home", "OVO engagement cycle")

        self.assertEqual(102, got)
        self.assertEqual([102], attached)
        nav.assert_not_called()

    def test_background_focus_enables_and_cleans_up_on_exception(self):
        attach = browser_attach.BrowserAttach("bg-test")
        emulation_calls = []

        def fake_emulate(tab, enabled):
            emulation_calls.append((tab, enabled))
            return {"ok": True}

        with mock.patch.object(attach, "probe_visibility", side_effect=["hidden", "visible"]), \
                mock.patch.object(attach, "focus_emulation", side_effect=fake_emulate):
            with self.assertRaises(RuntimeError):
                with attach.background_focus(55) as state:
                    self.assertTrue(state["used"])
                    self.assertEqual("hidden", state["before"])
                    self.assertEqual("visible", state["after"])
                    raise RuntimeError("boom")

        self.assertEqual([(55, True), (55, False)], emulation_calls)


class WebBridgeChannelMigrationTest(unittest.TestCase):
    def test_email_reddit_hn_linkedin_default_to_webbridge_and_release_focus(self):
        from channels import email_cdp, hn, linkedin, reddit

        fake_page = mock.Mock(spec=webbridge_page.WebBridgePage)
        fake_page.url = "https://mail.google.com/mail/u/0/#search/test"
        fake_page.title.return_value = "Gmail"
        fake_page.evaluate.return_value = ["row-1"]
        fake_page.mouse = mock.Mock()
        fake_page.locator.return_value.count.return_value = 1

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(webbridge_page, "connect", return_value=(mock.Mock(), fake_page)) as wb_conn, \
                mock.patch("core.cdp.connect", side_effect=AssertionError("should not use legacy 9222 CDP")), \
                mock.patch("channels.email_cdp.time.sleep"):
            got = email_cdp.scan("test", out=Path(tmp) / "inbox.json", log=lambda *_: None, data_dir=tmp)
        self.assertEqual(1, got["count"])
        wb_conn.assert_called_once()
        fake_page.release_background_focus.assert_called_once()

        fake_page.reset_mock()
        fake_page.url = "https://old.reddit.com/search?q=test&sort=new"
        fake_page.evaluate.return_value = [{"title": "t1", "link": "https://old.reddit.com/r/x/1", "sub": "r/x", "meta": ""}]
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(webbridge_page, "connect", return_value=(mock.Mock(), fake_page)) as wb_conn, \
                mock.patch("core.cdp.connect", side_effect=AssertionError("should not use legacy 9222 CDP")), \
                mock.patch("channels.reddit.time.sleep"):
            rows = reddit.search("test", out=Path(tmp) / "reddit.json", log=lambda *_: None, data_dir=tmp)
        self.assertEqual(1, len(rows))
        wb_conn.assert_called_once()
        fake_page.release_background_focus.assert_called_once()

        fake_page.reset_mock()
        fake_page.url = "https://news.ycombinator.com/replies"
        fake_page.evaluate.return_value = [{"text": "nice", "link": "https://news.ycombinator.com/item?id=1", "meta": "on"}]
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(webbridge_page, "connect", return_value=(mock.Mock(), fake_page)) as wb_conn, \
                mock.patch("core.cdp.connect", side_effect=AssertionError("should not use legacy 9222 CDP")), \
                mock.patch("channels.hn.time.sleep"):
            rows = hn.inbox(log=lambda *_: None, data_dir=tmp)
        self.assertEqual(1, len(rows))
        wb_conn.assert_called_once()
        fake_page.release_background_focus.assert_called_once()

        fake_page.reset_mock()
        fake_page.url = "https://www.linkedin.com/search/results/people/?keywords=cto"
        fake_page.evaluate.return_value = [{"name": "Alice", "title": "CTO", "link": "https://www.linkedin.com/in/alice"}]
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(webbridge_page, "connect", return_value=(mock.Mock(), fake_page)) as wb_conn, \
                mock.patch("core.cdp.connect", side_effect=AssertionError("should not use legacy 9222 CDP")), \
                mock.patch("channels.linkedin.time.sleep"):
            rows = linkedin.search("cto", out=Path(tmp) / "li.json", log=lambda *_: None, data_dir=tmp)
        self.assertEqual(1, len(rows))
        wb_conn.assert_called_once()
        fake_page.release_background_focus.assert_called_once()

    def test_explicit_legacy_cdp_flag_routes_to_cdp_connect(self):
        from channels import hn

        fake_page = mock.Mock()
        fake_page.url = "https://news.ycombinator.com/replies"
        fake_page.title.return_value = "HN"
        fake_page.evaluate.return_value = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(webbridge_page, "connect", side_effect=AssertionError("should use legacy CDP")), \
                mock.patch("channels.hn.cdp.connect", return_value=(mock.Mock(), fake_page)) as legacy_conn, \
                mock.patch("channels.hn.time.sleep"):
            hn.inbox(log=lambda *_: None, legacy_cdp=True, data_dir=tmp)
        legacy_conn.assert_called_once()


class XEngageWebBridgeTest(unittest.TestCase):
    def setUp(self):
        super().setUp()
        _guard_p = mock.patch('core.browser_write.preconnect_write_guard', return_value={'route': 'test-preconnect'})
        _guard_p.start()
        self.addCleanup(_guard_p.stop)
    def test_follow_native_and_like_native_via_webbridge(self):
        with mock.patch.object(x_engine, "_full_nav", return_value=True), \
                mock.patch.object(wb, "ev", side_effect=[
                    {"value": {"canFollow": True, "following": False, "login": False}},
                    {"value": {"ok": True, "clickedAt": 1}},
                    {"value": {"canFollow": False, "following": True, "login": False}},
                    {"value": {"hits": [], "len": 0}},
                ]):
            got = x_engine.follow_native(11, "@builder")
        self.assertTrue(got["ok"])
        self.assertTrue(got["followed"])

        with mock.patch.object(x_engine, "_full_nav", return_value=True), \
                mock.patch.object(wb, "ev", side_effect=[
                    {"value": {"canLike": True, "liked": False, "login": False}},
                    {"value": {"ok": True, "clickedAt": 1}},
                    {"value": {"canLike": False, "liked": True, "login": False}},
                    {"value": {"hits": [], "len": 0}},
                ]):
            got = x_engine.like_native(11, "https://x.com/builder/status/123")
        self.assertTrue(got["ok"])
        self.assertTrue(got["liked"])

    def test_browser_write_executes_x_engage_over_webbridge(self):
        fake = mock.Mock()
        fake.ensure_managed_tab.return_value = 11
        fake.probe_visibility.side_effect = ["hidden", "visible"]
        fake.focus_emulation.return_value = {"ok": True}
        fake.observe_identity.return_value = {"handle": "owner"}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(browser_write, "BrowserAttach", return_value=fake), \
                mock.patch.object(browser_write, "require_owner_attested_browser_write",
                                  return_value={"route": "owner_attested_session"}), \
                mock.patch("core.throttle.Throttle.reserve", return_value=None), \
                mock.patch.object(browser_write.x_engine, "follow_native",
                                  return_value={"ok": True, "kind": "follow", "target": "@builder",
                                                "url": "https://x.com/builder", "followed": True}):
            got = browser_write.execute(
                "x", "engage", tmp, text="", target="follow:@builder", go=True, log=lambda *_: None)
        self.assertEqual("committed", got["ledger_result"])
        self.assertEqual([(11, True), (11, False)], [c.args for c in fake.focus_emulation.call_args_list])

    def test_no_bring_to_front_calls_remain_in_runtime_code(self):
        root = Path(__file__).resolve().parents[1]
        hits = []
        for folder in ("channels", "core"):
            for path in (root / folder).rglob("*.py"):
                text = path.read_text(encoding="utf-8")
                if "bring_to_front(" in text:
                    hits.append(str(path.relative_to(root)))
        self.assertEqual([], hits)


if __name__ == "__main__":
    unittest.main()
