#!/usr/bin/env python3
"""波次前预检：只读判断各平台是否可用，不新建标签页、不发送。"""
import unittest

from core import wave_preflight
from core.browser_attach import BridgeError

POLICY = {"platforms": {"x": {"publish": {}}, "github": {"reply": {}},
                        "discord": {"publish": {}}}}


class FakeAttach:
    def __init__(self, *, missing=(), urls=None, identities=None, errors=None, tabs=None):
        self.missing = set(missing)
        self.urls = urls or {}
        self.identities = identities or {}
        self.errors = errors or {}
        self.tabs = tabs
        self.identity_calls = []

    def alive_site_tabs(self, site):
        if self.tabs is not None:
            return self.tabs.get(site, [])
        return [{"x": 1, "github": 2, "discord": 3}[site]]

    def attach_site(self, site):
        if site in self.missing:
            raise BridgeError("tab_not_found", "没有 %s 标签页" % site)
        return {"x": 1, "github": 2, "discord": 3}[site]

    def eval(self, tab, code):
        for site, url in self.urls.items():
            if {"x": 1, "github": 2, "discord": 3}[site] == tab:
                return url
        return "https://example.com/home"

    def observe_identity(self, site, tab):
        self.identity_calls.append(site)
        if (site, tab) in self.errors:
            raise self.errors[(site, tab)]
        if site in self.errors:
            raise self.errors[site]
        return {"handle": self.identities.get(site, "%s_user" % site)}


class PreflightTest(unittest.TestCase):
    def check(self, attach, policy=POLICY, **kwargs):
        kwargs.setdefault("identity_delay", 0)
        return wave_preflight.check(policy, attach=attach, log=lambda *_: None, **kwargs)

    def test_all_logged_in(self):
        got = self.check(FakeAttach())
        self.assertTrue(got["ok"])
        self.assertEqual(set(got["channels"]), {"x", "github", "discord"})
        self.assertTrue(all(row["ok"] for row in got["channels"].values()))
        self.assertEqual(got["channels"]["x"]["handle"], "x_user")

    def test_login_redirect_is_login_required_without_identity_probe(self):
        attach = FakeAttach(urls={"discord": "https://discord.com/login?redirect_to=%2Fchannels%2F%40me"})
        got = self.check(attach)
        row = got["channels"]["discord"]
        self.assertFalse(row["ok"])
        self.assertEqual(row["reason"], "login_required")
        self.assertNotIn("discord", attach.identity_calls)
        self.assertTrue(got["channels"]["x"]["ok"])

    def test_missing_tab_is_tab_not_found(self):
        got = self.check(FakeAttach(missing={"github"}))
        self.assertEqual(got["channels"]["github"]["reason"], "tab_not_found")
        self.assertFalse(got["ok"])

    def test_unreadable_identity_is_unverified_not_login_required(self):
        """读不到 ≠ 没登录：没有未登录证据时记未验证，不记人工事项。"""
        attach = FakeAttach(errors={"x": BridgeError("identity_unavailable", "账号菜单不可读")})
        got = self.check(attach)
        row = got["channels"]["x"]
        self.assertEqual(row["reason"], "identity_unverified")
        self.assertTrue(row["transient"])
        self.assertFalse(got["ok"])

    def test_explicit_logged_out_evidence_is_login_required(self):
        attach = FakeAttach(errors={"x": BridgeError("login_required", "页面有登录按钮")})
        got = self.check(attach)
        row = got["channels"]["x"]
        self.assertEqual(row["reason"], "login_required")
        self.assertFalse(row.get("transient"))

    def test_other_identity_error_keeps_code(self):
        attach = FakeAttach(errors={"github": BridgeError("identity_unsupported", "no js")})
        got = self.check(attach)
        self.assertEqual(got["channels"]["github"]["reason"], "identity_unsupported")

    def test_prefers_logged_in_tab_over_login_page(self):
        attach = FakeAttach(
            tabs={"discord": [3, 4]},
            urls={"discord": "https://discord.com/login?redirect_to=%2Fchannels%2F%40me",
                  4: "https://discord.com/channels/@me"})
        got = self.check(attach)
        self.assertTrue(got["channels"]["discord"]["ok"])
        self.assertEqual(got["channels"]["discord"]["tab"], 4)

    def test_login_page_only_returns_login_required(self):
        attach = FakeAttach(
            tabs={"discord": [3]},
            urls={"discord": "https://discord.com/login?redirect_to=%2Fchannels%2F%40me"})
        got = self.check(attach)
        self.assertFalse(got["channels"]["discord"]["ok"])
        self.assertEqual(got["channels"]["discord"]["reason"], "login_required")

    def test_login_page_before_missing_identity_tries_next_tab(self):
        attach = FakeAttach(
            tabs={"github": [2, 4]},
            urls={"github": "https://github.com/login",
                  4: "https://github.com/notifications"},
            errors={("github", 2): BridgeError("identity_unavailable", "账号菜单不可读")})
        got = self.check(attach)
        self.assertTrue(got["channels"]["github"]["ok"])
        self.assertEqual(got["channels"]["github"]["tab"], 4)


    def test_platform_absent_from_policy_is_not_probed(self):
        attach = FakeAttach()
        got = self.check(attach, policy={"platforms": {"x": {"publish": {}}}})
        self.assertEqual(set(got["channels"]), {"x"})


class TransientIdentityTest(unittest.TestCase):
    """2026-11-28 15:00：页面刚跳转时账号菜单没挂载，一次读不到就整渠道跳过。

    主动重试只覆盖 identity_unavailable；真的没登录仍然 fail closed。
    """

    class FlakyAttach(FakeAttach):
        def __init__(self, *, fail_times, code="identity_unavailable", **kwargs):
            super().__init__(**kwargs)
            self.fail_times = fail_times
            self.code = code
            self.calls = {}

        def observe_identity(self, site, tab):
            seen = self.calls.get(site, 0) + 1
            self.calls[site] = seen
            self.identity_calls.append(site)
            if seen <= self.fail_times:
                raise BridgeError(self.code, "账号菜单不可读")
            return {"handle": "%s_user" % site}

        def x_calls(self):
            return self.calls.get("x", 0)

    def check(self, attach):
        return wave_preflight.check(POLICY, attach=attach, log=lambda *_: None,
                                    identity_delay=0)

    def test_menu_that_mounts_late_is_recovered(self):
        attach = self.FlakyAttach(fail_times=2)
        got = self.check(attach)
        self.assertTrue(got["channels"]["x"]["ok"])
        self.assertEqual(got["channels"]["x"]["handle"], "x_user")
        self.assertEqual(attach.x_calls(), 3)

    def test_persistent_unreadable_identity_still_fails_closed(self):
        """用完重试仍然不写，但结论是「本波未验证」而不是「要人登录」。"""
        attach = self.FlakyAttach(fail_times=99)
        got = self.check(attach)
        self.assertFalse(got["ok"])
        self.assertEqual(got["channels"]["x"]["reason"], "identity_unverified")
        self.assertTrue(got["channels"]["x"]["transient"])
        self.assertEqual(attach.x_calls(), wave_preflight.IDENTITY_ATTEMPTS)

    def test_logged_out_page_is_not_retried(self):
        """页面给出登录按钮时重试无意义：一次就报 login_required，交给人。"""
        attach = self.FlakyAttach(fail_times=99, code="login_required")
        got = self.check(attach)
        self.assertEqual(got["channels"]["x"]["reason"], "login_required")
        self.assertEqual(attach.x_calls(), 1)

    def test_other_identity_errors_are_not_retried(self):
        attach = self.FlakyAttach(fail_times=99, code="identity_unsupported")
        self.check(attach)
        self.assertEqual(attach.x_calls(), 1)

    def test_retry_does_not_run_past_the_side_effect_budget(self):
        # 重试次数与间隔都从 module 常量来，避免有人调高后整波被拖长。
        self.assertLessEqual(wave_preflight.IDENTITY_ATTEMPTS, 3)
        self.assertLessEqual(wave_preflight.IDENTITY_RETRY_DELAY, 1.5)


if __name__ == "__main__":
    unittest.main()


class RepairTest(unittest.TestCase):
    """2026-11-30：托管标签组被系统清掉后，排程预检要能重建。"""

    def test_scheduled_preflight_rebuilds_missing_managed_tab(self):
        from unittest import mock
        attach = FakeAttach(missing={"x"})
        attach.ensure_managed_tab = mock.Mock(return_value=11)
        got = wave_preflight.check(POLICY, attach=attach, log=lambda *_: None,
                                   data_dir="/tmp/growovo-data", repair=True)
        self.assertTrue(got["ok"])
        self.assertTrue(got["channels"]["x"]["repaired"])
        attach.ensure_managed_tab.assert_called_once()

    def test_preflight_without_repair_keeps_read_only(self):
        attach = FakeAttach(missing={"x"})
        got = wave_preflight.check(POLICY, attach=attach, log=lambda *_: None)
        self.assertFalse(got["channels"]["x"]["ok"])
        self.assertFalse(hasattr(attach, "ensure_managed_tab"))
