import tempfile
import unittest
from pathlib import Path
from unittest import mock

from channels.x import read_stats


class XStatsWebMonitorTest(unittest.TestCase):
    def test_read_uses_webmonitor_managed_tab_without_debug_chrome(self):
        fake = mock.Mock()
        fake.ensure_managed_tab.return_value = 11
        fake.observe_identity.return_value = {"handle": "elliwoodtong"}
        fake.read_page.side_effect = [
            "Profile\n4,200 Followers\n",
            "Analytics\nImpressions 1,234\n",
        ]
        fake.screenshot.return_value = {"ok": True}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("channels.x.read_stats.BrowserAttach", return_value=fake), \
                mock.patch("channels.x.read_stats.wb.nav"), \
                mock.patch("channels.x.read_stats.wb.time.sleep"):
            got = read_stats.read("elliwoodtong", tmp, data_dir=tmp, log=lambda *_: None)
        self.assertEqual(4200, got["followers"])
        self.assertEqual(1234, got["impressions_yesterday"])
        self.assertEqual("webmonitor_observed", got["login_status"])
        fake.ensure_managed_tab.assert_called_once()


class HydrationWaitTest(unittest.TestCase):
    def test_read_waits_for_profile_content_instead_of_fixed_sleep(self):
        fake = mock.Mock()
        fake.ensure_managed_tab.return_value = 11
        fake.observe_identity.return_value = {"handle": "elliwoodtong"}
        fake.read_page.side_effect = [
            "要查看键盘快捷键\n主页\n",
            "Profile\n4,200 Followers\n" + "x" * 600,
            "Analytics\nImpressions 1,234\n" + "y" * 600,
        ]
        fake.screenshot.return_value = {"ok": True}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("channels.x.read_stats.BrowserAttach", return_value=fake), \
                mock.patch("channels.x.read_stats.wb.nav"), \
                mock.patch("channels.x.read_stats.wb.time.sleep"):
            got = read_stats.read("elliwoodtong", tmp, data_dir=tmp, log=lambda *_: None)
        self.assertEqual(4200, got["followers"])
        self.assertEqual(1234, got["impressions_yesterday"])
        self.assertEqual(3, fake.read_page.call_count)


class SubFiftyFollowersTest(unittest.TestCase):
    def test_read_stops_after_profile_when_followers_below_fifty(self):
        fake = mock.Mock()
        fake.ensure_managed_tab.return_value = 11
        fake.observe_identity.return_value = {"handle": "elliwoodtong"}
        fake.read_page.return_value = "Roy.Tong\n@elliwoodtong\n26 Followers\n"
        fake.screenshot.return_value = {"ok": True}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("channels.x.read_stats.BrowserAttach", return_value=fake), \
                mock.patch("channels.x.read_stats.wb.nav") as nav, \
                mock.patch("channels.x.read_stats.wb.time.sleep"):
            got = read_stats.read("elliwoodtong", tmp, data_dir=tmp, log=lambda *_: None)
        nav.assert_called_once()
        self.assertEqual(26, got["followers"])
        self.assertIsNone(got["impressions_yesterday"])
        self.assertIn("50", got["impressions_note"])


class ConcurrentReadLockTest(unittest.TestCase):
    def test_second_read_skips_while_another_read_holds_the_lock(self):
        import re
        from core.storage import FileLock
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            state.mkdir(parents=True, exist_ok=True)
            session = re.sub(r"[^A-Za-z0-9_.-]+", "_",
                             str(read_stats.wb.SESSION or "default"))
            held = FileLock(state / ("x-read-%s.lock" % session))
            self.assertTrue(held.acquire())
            try:
                with mock.patch("channels.x.read_stats.BrowserAttach") as attach:
                    got = read_stats.read("elliwoodtong", Path(tmp) / "stats",
                                          data_dir=tmp, log=lambda *_: None)
                attach.assert_not_called()
                self.assertEqual("read_in_progress", got["login_status"])
            finally:
                held.release()


class RecentSnapshotCacheTest(unittest.TestCase):
    def _fake(self):
        fake = mock.Mock()
        fake.ensure_managed_tab.return_value = 11
        fake.observe_identity.return_value = {"handle": "elliwoodtong"}
        fake.read_page.side_effect = [
            "Profile\n4,200 Followers\n",
            "Analytics\nImpressions 1,234\n",
            "Profile\n4,300 Followers\n",
            "Analytics\nImpressions 2,000\n",
        ]
        fake.screenshot.return_value = {"ok": True}
        return fake

    def test_repeat_read_within_ttl_reuses_snapshot_without_browser(self):
        fake = self._fake()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("channels.x.read_stats.BrowserAttach", return_value=fake), \
                mock.patch("channels.x.read_stats.wb.nav"), \
                mock.patch("channels.x.read_stats.wb.time.sleep"):
            first = read_stats.read("elliwoodtong", tmp, data_dir=tmp, log=lambda *_: None)
            second = read_stats.read("elliwoodtong", tmp, data_dir=tmp, log=lambda *_: None)
        self.assertFalse(first.get("cached"))
        self.assertTrue(second.get("cached"))
        self.assertEqual(first["followers"], second["followers"])
        fake.ensure_managed_tab.assert_called_once()

    def test_max_age_zero_forces_a_fresh_read(self):
        fake = self._fake()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("channels.x.read_stats.BrowserAttach", return_value=fake), \
                mock.patch("channels.x.read_stats.wb.nav"), \
                mock.patch("channels.x.read_stats.wb.time.sleep"):
            read_stats.read("elliwoodtong", tmp, data_dir=tmp, log=lambda *_: None)
            fresh = read_stats.read("elliwoodtong", tmp, data_dir=tmp,
                                    log=lambda *_: None, max_age_sec=0)
        self.assertFalse(fresh.get("cached"))
        self.assertEqual(4300, fresh["followers"])


class BeforeUnloadTest(unittest.TestCase):
    def test_standard_beforeunload_is_accepted_once(self):
        fake = mock.Mock()
        fake.ensure_managed_tab.return_value = 11
        fake.observe_identity.return_value = {"handle": "elliwoodtong"}
        fake.read_page.side_effect = ["42 Followers", "Impressions 1,234"]
        fake.screenshot.return_value = {"ok": True}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("channels.x.read_stats.BrowserAttach", return_value=fake), \
                mock.patch("channels.x.read_stats.wb.nav",
                           side_effect=[RuntimeError("beforeunload"), None, None]), \
                mock.patch("channels.x.read_stats.wb.accept_dialog") as accept, \
                mock.patch("channels.x.read_stats.wb.time.sleep"):
            got = read_stats.read("elliwoodtong", tmp, data_dir=tmp, log=lambda *_: None)
        self.assertEqual(42, got["followers"])
        accept.assert_called_once_with(11)


if __name__ == "__main__":
    unittest.main()
