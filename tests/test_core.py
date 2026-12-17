#!/usr/bin/env python3
"""core 离线单测 —— 不碰网络、不碰浏览器、不碰真实 data/。

跑法: python3 -m unittest discover tests -v   （在仓库根目录）
覆盖：账本幂等/不重试名单、门禁五关、节流上限/日预算、写路径事务管道
（含 449 事故的核心回归：回读不一致绝不 SEND）。
"""
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.evidence import Evidence
from core.gates import (Gate, GateError, check_content, check_target,
                        load_contact_suppressions, load_suppress, load_suppressions)
from core.ledger import Ledger, LedgerCorruptError
from core.pipeline import WritePipeline, standard_pipeline
from core import throttle
from core.throttle import Throttle, ThrottleError


class TmpDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)


class TestLedger(TmpDir):
    def test_append_and_query(self):
        led = Ledger(self.dir / "ledger.jsonl")
        led.append(channel="email", action="message", target="a@b.c",
                   result="committed", campaign="w1")
        led.append(channel="email", action="message", target="a@b.c",
                   result="failed", campaign="w1")
        self.assertEqual(len(led.all()), 2)
        self.assertEqual(len(led.results(channel="email", campaign="w1")), 2)
        self.assertEqual(len(led.results(channel="x")), 0)

    def test_already_idempotency(self):
        led = Ledger(self.dir / "ledger.jsonl")
        led.append(channel="email", action="message", target="a@b.c",
                   result="committed", campaign="w1")
        self.assertTrue(led.already(channel="email", target="a@b.c", campaign="w1"))
        self.assertFalse(led.already(channel="email", target="a@b.c", campaign="w2"))
        # dry-run 永远不算已发送
        led.append(channel="email", action="message", target="x@y.z",
                   result="dry-run", campaign="w1")
        self.assertFalse(led.already(channel="email", target="x@y.z", campaign="w1"))

    def test_no_retry_set(self):
        led = Ledger(self.dir / "ledger.jsonl")
        led.append(channel="x", action="message", target="@someone", result="no-dm")
        led.append(channel="email", action="message", target="a@b.c", result="bounced")
        led.append(channel="x", action="message", target="@ok", result="committed")
        self.assertEqual(led.no_retry("x"), {"@someone"})
        self.assertEqual(led.no_retry("email"), {"a@b.c"})

    def test_corrupt_line_fails_loud(self):
        """G-3（review 2026-11-04）：坏行静默跳过=把已发送当未发送，改为显式报错。"""
        p = self.dir / "ledger.jsonl"
        p.write_text("not-json\n" + json.dumps(
            {"channel": "x", "action": "search", "target": "q", "result": "dry-run"}
        ) + "\n", encoding="utf-8")
        with self.assertRaises(LedgerCorruptError):
            Ledger(p).all()

    def test_summary(self):
        led = Ledger(self.dir / "ledger.jsonl")
        led.append(channel="x", action="publish", target="tweet:1",
                   result="committed", campaign="c1")
        led.append(channel="x", action="publish", target="tweet:2",
                   result="committed", campaign="c1")
        s = led.summary()
        self.assertEqual(s["total"], 2)
        self.assertEqual(s["breakdown"][0]["count"], 2)


class TestGates(TmpDir):
    def test_content_rules(self):
        ok = "Hi Sam, loved your MCP billing post. One question: how do you meter retries?"
        check_content(ok)  # 不抛
        with self.assertRaises(GateError):
            check_content("bad \u2014 dash")          # em dash
        with self.assertRaises(GateError):
            check_content("hi {{name}}")              # 占位符
        with self.assertRaises(GateError):
            check_content("")                          # 空正文
        with self.assertRaises(GateError):
            check_content("x" * 300, max_len=280)     # 超长

    def test_target_formats(self):
        self.assertEqual(check_target("email", "a@b.co"), "a@b.co")
        with self.assertRaises(GateError):
            check_target("email", "not-an-email")
        with self.assertRaises(GateError):
            check_target("x", "someone")               # 缺 @
        with self.assertRaises(GateError):
            check_target("linkedin", "https://vk.com/x")

    def test_gate_suppress_and_dedupe(self):
        led = Ledger(self.dir / "ledger.jsonl")
        led.append(channel="email", action="message", target="a@b.c",
                   result="committed", campaign="w1")
        gate = Gate(led, suppress={"bad@x.io"})
        gate.check(channel="email", action="message", target="c@d.e",
                   campaign="w2", content="hello there friend")
        with self.assertRaises(GateError):   # 抑制名单
            gate.check(channel="email", action="message", target="bad@x.io", campaign="w9")
        with self.assertRaises(GateError):   # 同 campaign 防重发
            gate.check(channel="email", action="message", target="a@b.c",
                       campaign="w1", content="hello")
        # 不同 campaign 可再发（换波次跟进是正常运营）

    def test_gate_no_retry(self):
        led = Ledger(self.dir / "ledger.jsonl")
        led.append(channel="x", action="message", target="@gone", result="no-dm")
        gate = Gate(led)
        with self.assertRaises(GateError):
            gate.check(channel="x", action="message", target="@gone", campaign="w9")

    def test_load_suppress(self):
        p = self.dir / "suppress.txt"
        p.write_text("# comment\n\nbad@x.io\n  spaced@y.io  \n", encoding="utf-8")
        self.assertEqual(load_suppress(p), {"bad@x.io", "spaced@y.io"})
        self.assertEqual(load_suppress(self.dir / "nope.txt"), set())

    def test_contacts_dnc_is_a_real_suppression_source(self):
        (self.dir / "contacts.jsonl").write_text(json.dumps({
            "id": "c1", "platforms": {"email": "dnc@example.com", "x": "@blocked"},
            "state": {"dnc": True},
        }) + "\n" + json.dumps({
            "id": "c2", "platforms": {"email": "ok@example.com"},
            "state": {"dnc": False},
        }) + "\n", encoding="utf-8")
        (self.dir / "suppress.txt").write_text("file@example.com\n", encoding="utf-8")
        self.assertEqual(load_contact_suppressions(self.dir), {"dnc@example.com", "@blocked"})
        self.assertEqual(load_suppressions(self.dir),
                         {"dnc@example.com", "@blocked", "file@example.com"})
        gate = Gate(suppress=load_suppressions(self.dir))
        with self.assertRaises(GateError):
            gate.check(channel="email", action="message", target="dnc@example.com",
                       campaign="c1", content="hello")
        gate.check(channel="email", action="message", target="ok@example.com",
                   campaign="c1", content="hello")

    def test_indeterminate_blocks_auto_retry_until_resolved(self):
        led = Ledger(self.dir / "ledger.jsonl")
        led.append(channel="email", action="message", target="a@b.c",
                   result="indeterminate", campaign="w1", ref="r1")
        gate = Gate(led)
        with self.assertRaises(GateError):
            gate.check(channel="email", action="message", target="a@b.c",
                       campaign="w1", content="hello")
        led.resolve("r1", result="failed", by="roy", note="后台确认未发送")
        gate.check(channel="email", action="message", target="a@b.c",
                   campaign="w1", content="hello")

    def test_hn_submit_target_is_valid_for_publish_pipeline(self):
        self.assertEqual(check_target("hn", "hn:submit:https://example.com/p"),
                         "hn:submit:https://example.com/p")


class TestThrottle(TmpDir):
    def test_intervals_in_range(self):
        th = Throttle(self.dir)
        for _ in range(50):
            w = th.interval("x", "publish")
            self.assertTrue(45 <= w <= 90)
        self.assertEqual(th.interval("x", "publish", override=7), 7)
        # 未知渠道动作走保守缺省
        lo, hi, _, _ = th.policy("sms", "message")
        self.assertEqual((lo, hi), (60, 120))

    def test_run_cap(self):
        th = Throttle(self.dir)
        with self.assertRaises(ThrottleError):
            th.check_run("x", "engage", 11)   # follow/like 单次 ≤10
        th.check_run("x", "engage", 10)       # 边界不抛

    def test_daily_budget(self):
        th = Throttle(self.dir)
        for _ in range(3):
            th.daily_charge("reddit", "publish")
        self.assertEqual(th.daily_used("reddit", "publish"), 3)
        self.assertFalse(th.daily_allows("reddit", "publish", 1))   # 日 ≤3 帖
        self.assertTrue(th.daily_allows("x", "search", 999))         # 只读无上限

    def test_slice_batches_keeps_business_running(self):
        th = Throttle(self.dir)
        self.assertEqual(th.slice_batches("email", "message", 120),
                         [range(0, 50), range(50, 100), range(100, 120)])
        self.assertEqual(th.slice_batches("x", "search", 999), [range(0, 999)])
        self.assertEqual(th.slice_batches("hn", "publish", 1), [range(0, 1)])

    def test_advice_gives_split_and_reset_hint(self):
        th = Throttle(self.dir)
        th.daily_charge("email", "message", 20)
        hint = th.advice("email", "message", 120)
        self.assertIn("拆成 3 批", hint)
        self.assertIn("今日剩余 80 条", hint)
        self.assertIn("UTC 0 点", hint)
        self.assertIn("风控", hint)
        self.assertIn("45-90s", th.advice("x", "publish", 3))


class TestAccountQuotaProfiles(TmpDir):
    def setUp(self):
        super().setUp()
        self.data = self.dir / "data"
        self.state = self.data / "state"

    def write_profiles(self, accounts):
        path = self.data / "policies" / "account-quotas.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, "accounts": accounts}), encoding="utf-8")

    def premium_profile(self, **overrides):
        profile = {
            "platform": "x", "handle": "@elliwoodtong",
            "subscription_tier": "premium", "daily_caps": {"publish": 500},
            "source": "owner_declared", "updated_at": "2026-11-25",
        }
        profile.update(overrides)
        return profile

    def test_premium_profile_raises_x_publish_daily_cap_to_500(self):
        self.write_profiles([self.premium_profile()])
        th = Throttle(self.state, account="@elliwoodtong")

        self.assertEqual(th.policy("x", "publish")[3], 500)
        th.daily_charge("x", "publish", 48)
        self.assertEqual(th.remaining("x", "publish"), 452)
        self.assertEqual(Throttle(self.state, account="elliwoodtong").remaining(
            "x", "publish"), 452)
        th.daily_charge("x", "publish", 451)
        self.assertEqual(th.reserve("x", "publish"), 500)
        with self.assertRaises(ThrottleError):
            th.reserve("x", "publish")

    def test_single_x_profile_applies_without_session_specific_constructor_argument(self):
        self.write_profiles([self.premium_profile()])

        self.assertEqual(Throttle(self.state).policy("x", "publish")[3], 500)

    def test_daily_caps_apply_to_every_connected_platform(self):
        actions = {}
        for (channel, action), rule in throttle.INTERVALS.items():
            if rule[3] is not None:
                actions.setdefault(channel, {})[action] = rule[3] + 1000
        profiles = [{
            "account_id": "%s-default" % channel,
            "platform": channel,
            "account_tier": "unknown",
            "daily_caps": caps,
        } for channel, caps in actions.items()]
        self.write_profiles(profiles)

        for channel, caps in actions.items():
            for action, expected in caps.items():
                with self.subTest(platform=channel, action=action):
                    by_identity = Throttle(self.state, account="%s-default" % channel)
                    by_single_profile = Throttle(self.state)
                    self.assertEqual(by_identity.policy(channel, action)[3], expected)
                    self.assertEqual(by_single_profile.policy(channel, action)[3], expected)

    def test_unmatched_or_ambiguous_account_keeps_conservative_default(self):
        self.write_profiles([
            self.premium_profile(),
            self.premium_profile(handle="@other", daily_caps={"publish": 300}),
        ])

        self.assertEqual(Throttle(self.state).policy("x", "publish")[3], 48)
        self.assertEqual(Throttle(self.state, account="@missing").policy(
            "x", "publish")[3], 48)
        self.assertEqual(Throttle(self.state, account="@other").policy(
            "x", "publish")[3], 300)

    def test_daily_usage_is_isolated_by_account_and_legacy_usage_is_inherited(self):
        self.write_profiles([
            self.premium_profile(handle="@alice", daily_caps={"publish": 1}),
            self.premium_profile(handle="@bob", daily_caps={"publish": 1}),
        ])
        alice = Throttle(self.state, account="alice")
        bob = Throttle(self.state, account="bob")

        alice.daily_charge("x", "publish")
        self.assertEqual(0, alice.remaining("x", "publish"))
        self.assertEqual(1, bob.remaining("x", "publish"))

        legacy = json.loads((self.state / alice._state_file().name).read_text())
        legacy["x/publish"] = 1
        (self.state / alice._state_file().name).write_text(json.dumps(legacy))
        self.assertEqual(0, Throttle(self.state, account="bob").remaining("x", "publish"))

    def test_non_utc_after_local_midnight_uses_the_existing_utc_quota_day(self):
        self.write_profiles([self.premium_profile(handle="@owner", daily_caps={"reply": 1})])
        now = datetime.fromisoformat("2026-12-02T00:30:00+08:00")
        th = Throttle(self.state, account="owner", now=now)
        th._state_file().parent.mkdir(parents=True)
        (self.state / "mkt-daily-utc-2026-12-01.json").write_text(json.dumps({
            "accounts": {"owner": {"x/reply": 1}},
        }), encoding="utf-8")

        self.assertEqual("2026-12-01", th._day_key())
        self.assertEqual(0, th.remaining("x", "reply"))

    def test_non_utc_legacy_local_usage_uses_the_same_utc_day(self):
        now = datetime.fromisoformat("2026-12-02T00:30:00+08:00")
        th = Throttle(self.state, now=now)
        self.state.mkdir(parents=True)
        (self.state / "mkt-daily-2026-12-01.json").write_text(
            json.dumps({"x/publish": 1}), encoding="utf-8")

        self.assertEqual(1, th.daily_used("x", "publish"))

    def test_strict_reads_reject_structurally_corrupt_quota_state(self):
        payloads = [
            [],
            {"x/publish": "bad"},
            {"x/publish": -1},
            {"accounts": []},
            {"accounts": {"owner": []}},
            {"accounts": {"owner": {"x/publish": False}}},
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                th = Throttle(self.state, account="owner", strict=True)
                self.state.mkdir(parents=True, exist_ok=True)
                th._state_file().write_text(json.dumps(payload), encoding="utf-8")
                with self.assertRaises(ThrottleError):
                    th.daily_used("x", "publish")

    def test_strict_rolling_reads_reject_malformed_event_structures(self):
        for payload in ({"events": {}}, {"events": ["bad"]},
                        {"events": [{"at": "bad"}]}):
            with self.subTest(payload=payload):
                th = Throttle(self.state, day_boundary="rolling_24h", strict=True)
                self.state.mkdir(parents=True, exist_ok=True)
                th._state_file().write_text(json.dumps(payload), encoding="utf-8")
                with self.assertRaises(ThrottleError):
                    th.daily_used("email", "message")

    def test_non_strict_read_oserror_propagates_and_strict_wraps_it(self):
        path = mock.Mock()
        path.exists.return_value = True
        path.read_text.side_effect = OSError("read denied")

        with self.assertRaisesRegex(OSError, "read denied"):
            Throttle(self.state, strict=False)._read_state(path)
        with self.assertRaisesRegex(ThrottleError, "read denied"):
            Throttle(self.state, strict=True)._read_state(path)

    def test_shared_daily_cap_counts_publish_and_reply_together(self):
        self.write_profiles([self.premium_profile(
            shared_daily_caps=[{"actions": ["publish", "reply"], "cap": 500}])])
        th = Throttle(self.state, account="@elliwoodtong")

        self.assertEqual(th.policy("x", "reply")[3], 500)
        th.daily_charge("x", "publish", 480)
        self.assertEqual(th.remaining("x", "reply"), 20)
        self.assertTrue(th.daily_allows("x", "reply", 20))
        self.assertFalse(th.daily_allows("x", "reply", 21))
        th.reserve("x", "reply", 20)
        self.assertEqual(th.remaining("x", "publish"), 0)
        with self.assertRaises(ThrottleError):
            th.reserve("x", "publish")

    def test_standard_pipeline_uses_the_explicit_account_profile(self):
        self.write_profiles([
            self.premium_profile(),
            self.premium_profile(handle="@other", daily_caps={"publish": 300}),
        ])
        pipe = standard_pipeline(self.data, Ledger(self.data / "ledger.jsonl"),
                                 account="@other")

        self.assertEqual(pipe.throttle.policy("x", "publish")[3], 300)

    def test_strict_write_requires_unambiguous_account(self):
        self.write_profiles([
            self.premium_profile(),
            self.premium_profile(handle="@other", daily_caps={"publish": 300}),
        ])
        pipe = standard_pipeline(self.data, Ledger(self.data / "ledger.jsonl"))
        with self.assertRaises(ThrottleError):
            pipe.throttle.reserve("x", "publish")

        premium = standard_pipeline(self.data, Ledger(self.data / "ledger.jsonl"),
                                    account="@elliwoodtong")
        # 账号配置没覆盖 reply 时回落系统默认（180），不因缺一条覆盖就封掉整个动作。
        self.assertEqual(premium.throttle.policy("x", "reply")[3], 180)
        premium.throttle.reserve("x", "reply")

    def test_platform_default_rows_apply_to_any_observed_account(self):
        """生产配置里 discord/hn/reddit/linkedin/email 只有「<platform>-default」行。

        这些行没有 handle，是平台级缺省额度，必须对任何观测到的账号生效；
        否则严格模式会让这几个渠道整体发不出去（产品给自己加的约束）。
        """
        self.write_profiles([
            self.premium_profile(),
            {"account_id": "discord-default", "platform": "discord",
             "daily_caps": {"publish": 120, "reply": 60}, "source": "system_default"},
            {"account_id": "github-roy-tong", "platform": "github", "handle": "@roy-tong",
             "daily_caps": {"reply": 110}, "source": "account_observed"},
        ])

        for channel, action, handle, expected in (
                ("discord", "publish", "tongroy", 120),
                ("discord", "reply", "tongroy", 60),
                ("github", "reply", "roy-tong", 110),
                ("github", "reply", "another-account", 110),   # 观测行不否决别的账号
        ):
            with self.subTest(platform=channel, handle=handle):
                th = Throttle(self.state, account=handle, strict=True)
                th.validate_identity(channel, action)
                self.assertEqual(th.policy(channel, action)[3], expected)

    def test_owner_declared_identity_still_blocks_a_different_observed_account(self):
        self.write_profiles([self.premium_profile()])
        th = Throttle(self.state, account="@someoneelse", strict=True)
        with self.assertRaisesRegex(ThrottleError, "account_quota_identity_required"):
            th.validate_identity("x", "publish")

    def test_missing_policy_file_falls_back_to_system_defaults(self):
        th = Throttle(self.state, account="tongroy", strict=True)
        th.validate_identity("x", "publish")
        self.assertEqual(th.policy("x", "publish")[3], 48)


class TestBudgetDayBoundary(TmpDir):
    """夜间窗口 19:00→次日 07:00 跨本地 0 点：预算日界不能把一晚切成两段。"""

    def setUp(self):
        super().setUp()
        self._old_tz = os.environ.get("TZ")
        os.environ["TZ"] = "Asia/Shanghai"
        time.tzset()
        self.addCleanup(self._restore_tz)

    def _restore_tz(self):
        if self._old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self._old_tz
        time.tzset()

    def _at(self, *args):
        when = datetime(*args, tzinfo=timezone.utc)
        return mock.patch.object(throttle, "_now", return_value=when)

    def test_night_window_stays_in_one_budget_day(self):
        th = Throttle(self.dir)
        with self._at(2026, 11, 22, 15, 30):        # 北京 23:30
            th.daily_charge("x", "publish")
            self.assertEqual(th.daily_used("x", "publish"), 1)
        with self._at(2026, 11, 22, 16, 30):        # 北京次日 00:30
            th.daily_charge("x", "publish")
            self.assertEqual(th.daily_used("x", "publish"), 2)

    def test_local_boundary_still_splits_at_midnight(self):
        th = Throttle(self.dir, day_boundary="local")
        with self._at(2026, 11, 22, 15, 30):
            th.daily_charge("x", "publish")
        with self._at(2026, 11, 22, 16, 30):
            self.assertEqual(th.daily_used("x", "publish"), 0)

    def test_old_local_day_file_is_inherited_without_resetting_quota(self):
        th = Throttle(self.dir)
        cap = th.policy("x", "publish")[3]
        now = datetime(2026, 11, 22, 11, 0, tzinfo=timezone.utc)
        local_day = now.astimezone().date().isoformat()
        (self.dir / f"mkt-daily-{local_day}.json").write_text(
            json.dumps({"x/publish": cap}), encoding="utf-8")
        with mock.patch.object(throttle, "_now", return_value=now):
            self.assertEqual(th.daily_used("x", "publish"), cap)
            with self.assertRaises(ThrottleError):
                th.reserve("x", "publish")

    def test_utc_day_inherits_both_overlapping_legacy_local_days(self):
        th = Throttle(self.dir)
        now = datetime(2026, 11, 22, 16, 30, tzinfo=timezone.utc)
        previous = now.astimezone().date().fromordinal(now.astimezone().date().toordinal() - 1)
        (self.dir / f"mkt-daily-{previous.isoformat()}.json").write_text(
            json.dumps({"x/publish": 20}), encoding="utf-8")
        (self.dir / f"mkt-daily-{now.astimezone().date().isoformat()}.json").write_text(
            json.dumps({"x/publish": 10}), encoding="utf-8")
        with mock.patch.object(throttle, "_now", return_value=now):
            self.assertEqual(th.daily_used("x", "publish"), 30)

    def test_cap_resets_after_boundary(self):
        th = Throttle(self.dir)
        cap = th.policy("x", "publish")[3]
        with self._at(2026, 11, 22, 15, 30):
            for _ in range(cap):
                th.reserve("x", "publish")
            with self.assertRaises(ThrottleError):
                th.reserve("x", "publish")
        with self._at(2026, 11, 23, 1, 0):              # 北京次日 09:00，已过 UTC 0 点
            self.assertEqual(th.daily_used("x", "publish"), 0)
            self.assertEqual(th.reserve("x", "publish"), 1)


def make_pipeline(tmpdir, readback_text=None):
    led = Ledger(tmpdir / "ledger.jsonl")
    gate = Gate(led, suppress={"bad@x.io"})
    th = Throttle(tmpdir / "state")
    pipe = WritePipeline(gate=gate, ledger=led, throttle=th)
    return pipe, led, th


def run_fake(pipe, *, expect="hello world", readback=None, dry_run=False,
             target="a@b.c", content=None, channel="email", action="message",
             campaign="w1", send_raises=False, confirm_value=True):
    calls = []

    def cb(name):
        def f(item, *a, **k):
            calls.append(name)
            if name == "readback":
                return readback if readback is not None else expect
            if name == "send" and send_raises:
                raise RuntimeError("smtp 拒绝")
            if name == "confirm":
                return confirm_value
        return f

    rec = pipe.run_one(
        {"id": "t1"}, channel=channel, action=action, campaign=campaign,
        transport="smtp", expect=content if content is not None else expect,
        target=target, compose=cb("compose"), fill=cb("fill"),
        readback=cb("readback"), send=cb("send"), confirm=cb("confirm"),
        shot=cb("shot"), dry_run=dry_run)
    return rec, calls


class TestPipeline(TmpDir):
    def test_happy_path_committed(self):
        pipe, led, th = make_pipeline(self.dir)
        rec, calls = run_fake(pipe)
        self.assertEqual(rec["result"], "committed")
        self.assertEqual(calls, ["compose", "fill", "readback", "shot", "send", "confirm"])
        self.assertEqual(th.daily_used("email", "message"), 1)  # 计入日预算
        self.assertTrue(led.already(channel="email", target="a@b.c", campaign="w1"))

    def test_dry_run_stops_before_send(self):
        pipe, led, th = make_pipeline(self.dir)
        rec, calls = run_fake(pipe, dry_run=True)
        self.assertEqual(rec["result"], "dry-run")
        self.assertEqual(calls, ["compose", "fill", "readback", "shot"])  # 无 send
        self.assertFalse(led.already(channel="email", target="a@b.c", campaign="w1"))
        self.assertEqual(th.daily_used("email", "message"), 0)

    def test_readback_mismatch_never_sends(self):
        """449 空正文事故回归：回读不一致 → FAILED，绝不进入 SEND。"""
        pipe, led, _ = make_pipeline(self.dir)
        rec, calls = run_fake(pipe, expect="full message", readback="")  # 读回为空
        self.assertEqual(rec["result"], "failed")
        self.assertIn("回读不一致", rec["detail"])
        self.assertNotIn("send", calls)
        self.assertNotIn("shot", calls)

    def test_send_failure_recorded_not_committed(self):
        pipe, led, _ = make_pipeline(self.dir)
        rec, calls = run_fake(pipe, send_raises=True)
        self.assertEqual(rec["result"], "indeterminate")
        self.assertIn("send", calls)
        self.assertFalse(led.already(channel="email", target="a@b.c", campaign="w1"))

    def test_unconfirmed_is_indeterminate(self):
        pipe, led, _ = make_pipeline(self.dir)
        rec, _ = run_fake(pipe, confirm_value=False)
        self.assertEqual(rec["result"], "indeterminate")
        self.assertFalse(led.already(channel="email", target="a@b.c", campaign="w1"))

    def test_gate_rejection_is_normal_record(self):
        pipe, led, _ = make_pipeline(self.dir)
        rec, calls = run_fake(pipe, target="bad@x.io")   # 在抑制名单
        self.assertEqual(rec["result"], "rejected")
        self.assertEqual(calls, [])                       # 一个回调都没碰
        # 换 campaign 也不给已发目标重发
        rec2, _ = run_fake(pipe, campaign="w2", content="x \u2014 y")  # 禁字符
        self.assertEqual(rec2["result"], "rejected")

    def test_whitespace_normalized_in_readback(self):
        pipe, _, _ = make_pipeline(self.dir)
        rec, _ = run_fake(pipe, expect="line one\n\nline two", readback="line one\n\n\nline two")
        self.assertEqual(rec["result"], "committed")   # 段落符归一化后等价

    def test_exhausted_daily_budget_blocks_before_send(self):
        pipe, _, th = make_pipeline(self.dir)
        for _ in range(100):
            th.daily_charge("email", "message")
        rec, calls = run_fake(pipe)
        self.assertEqual(rec["result"], "rejected")
        self.assertIn("日预算门禁", rec["detail"])
        self.assertNotIn("send", calls)
        self.assertEqual(th.daily_used("email", "message"), 100)

    def test_reserve_is_atomic_and_never_exceeds_cap(self):
        th = Throttle(self.dir / "state")
        th.reserve("reddit", "publish", 3)
        with self.assertRaises(ThrottleError):
            th.reserve("reddit", "publish", 1)
        self.assertEqual(th.daily_used("reddit", "publish"), 3)


class TestPipelineApproval(TmpDir):
    """实跑人审门禁进管道（此前只有 email 接线且查错目录，其余渠道全绕过）。"""

    def _plan(self, approved):
        plans = self.dir / "plans"
        plans.mkdir(parents=True, exist_ok=True)
        (plans / "p1.json").write_text(json.dumps({
            "plan_id": "p1", "goal": "验证渠道", "created": "2026-10-31",
            "hypothesis": "目标用户会回复", "icp": {"beachhead": "开发者"},
            "audience": {"spec": "测试目标"}, "waves": [{
                "wave": 1, "channel": "email", "action": "message", "size": 1,
                "content_policy": "千人千面", "queue": "data/queues/w1.json"}],
            "success_criteria": {"metric": "reply_rate", "target": ">=5%", "stop": "退信>5%"},
            "review": {"human_approved": approved},
        }, ensure_ascii=False), encoding="utf-8")

    def test_real_run_rejects_unapproved_plan_before_any_callback(self):
        self._plan(False)
        led = Ledger(self.dir / "ledger.jsonl")
        pipe = standard_pipeline(self.dir, led)
        rec, calls = run_fake(pipe, campaign="w1")     # 实跑（dry_run=False）
        self.assertEqual(rec["result"], "rejected")
        self.assertIn("人审门禁", rec["detail"])
        self.assertEqual(calls, [])                     # 审批在 gate 之前，回调全未触碰

    def test_real_run_rejects_no_plan_by_default_adhoc_passes_with_flag(self):
        led = Ledger(self.dir / "ledger.jsonl")
        pipe = standard_pipeline(self.dir, led)         # 无 plans/ 目录
        rec, calls = run_fake(pipe, campaign="w1")
        self.assertEqual(rec["result"], "rejected")
        self.assertIn("人审门禁", rec["detail"])
        self.assertEqual(calls, [])
        pipe2 = standard_pipeline(self.dir, led, adhoc=True)
        rec2, _ = run_fake(pipe2, campaign="w1")
        self.assertEqual(rec2["result"], "committed")
        self.assertEqual(rec2.get("approval"), "adhoc")
        # 账本留痕：detail 带 adhoc=true
        rows = led.results(campaign="w1")
        self.assertTrue(any(r.get("result") == "committed" and "adhoc=true" in (r.get("detail") or "")
                            for r in rows))

    def test_approved_plan_real_run_committed_with_plan_mode(self):
        self._plan(True)
        led = Ledger(self.dir / "ledger.jsonl")
        pipe = standard_pipeline(self.dir, led)
        rec, _ = run_fake(pipe, campaign="w1")
        self.assertEqual(rec["result"], "committed")
        self.assertEqual(rec.get("approval"), "plan")

    def test_invalid_legacy_plan_cannot_bypass_with_boolean(self):
        plans = self.dir / "plans"
        plans.mkdir(parents=True, exist_ok=True)
        (plans / "bad.json").write_text(json.dumps({
            "plan_id": "p1", "waves": [{"wave": 1, "queue": "data/queues/w1.json"}],
            "review": {"human_approved": True},
        }), encoding="utf-8")
        led = Ledger(self.dir / "ledger.jsonl")
        rec, calls = run_fake(standard_pipeline(self.dir, led), campaign="w1")
        self.assertEqual(rec["result"], "rejected")
        self.assertIn("计划校验未过", rec["detail"])
        self.assertEqual(calls, [])

    def test_dry_run_not_gated_by_approval(self):
        """dry-run 无外部效果，不要求人审——审批只约束实跑。"""
        led = Ledger(self.dir / "ledger.jsonl")
        pipe = standard_pipeline(self.dir, led)
        rec, _ = run_fake(pipe, campaign="w1", dry_run=True)
        self.assertEqual(rec["result"], "dry-run")

    def test_pause_blocks_real_and_dry_runs_via_standard_pipeline(self):
        led = Ledger(self.dir / "ledger.jsonl")
        (self.dir / "state").mkdir(parents=True, exist_ok=True)
        (self.dir / "state" / "PAUSED").write_text("test\n", encoding="utf-8")
        pipe = standard_pipeline(self.dir, led)
        rec, calls = run_fake(pipe, campaign="w1")
        self.assertEqual(rec["result"], "rejected")
        self.assertIn("全局暂停", rec["detail"])
        self.assertEqual(calls, [])


class TestEvidence(TmpDir):
    def test_shot_and_json(self):
        ev = Evidence(self.dir / "shots" / "c1")
        p = ev.shot_path("a.png")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"png")
        self.assertTrue(p.exists())
        out = ev.write_json("run", {"ok": True})
        self.assertTrue(out.exists())
        self.assertEqual(json.loads(out.read_text())["ok"], True)


class TestHNChannel(TmpDir):
    """HN 渠道离线单测：提交物校验/目标格式/稀缺预算/注册表口径（不碰网络与浏览器）。"""

    def test_submission_validation(self):
        from channels.hn import _validate_submission
        _validate_submission("Show HN: Thing - demo", url="https://example.com")
        _validate_submission("Ask HN: how do you x", text="body text")
        with self.assertRaises(ValueError):   # url 与 text 必须二选一
            _validate_submission("t", url="https://a.b", text="x")
        with self.assertRaises(ValueError):   # 两者皆空
            _validate_submission("t")
        with self.assertRaises(ValueError):   # 标题为空
            _validate_submission("", url="https://a.b")
        with self.assertRaises(ValueError):   # 标题超 80（HN 指引）
            _validate_submission("x" * 81, url="https://a.b")
        with self.assertRaises(ValueError):   # url 不合法
            _validate_submission("t", url="example.com")

    def test_target_format(self):
        self.assertEqual(check_target("hn", "item:12345"), "item:12345")
        self.assertTrue(check_target(
            "hn", "https://news.ycombinator.com/item?id=123").startswith("https://"))
        with self.assertRaises(GateError):
            check_target("hn", "@handle")

    def test_publish_is_scarce(self):
        th = Throttle(self.dir)
        th.check_run("hn", "publish", 1)                      # 单次 1 条可跑
        with self.assertRaises(ThrottleError):
            th.check_run("hn", "publish", 2)                  # 单次上限 1：批量提交拒跑
        th.daily_charge("hn", "publish")
        self.assertFalse(th.daily_allows("hn", "publish", 1))  # 日 ≤1：当天第二帖拒跑

    def test_registry_entry(self):
        from channels import REGISTRY
        info = REGISTRY["hn"]
        self.assertEqual(info["status"], "UNVERIFIED")
        self.assertEqual(info["transports"], {"browser-attach", "cdp", "api"})
        self.assertTrue(info["actions"] <= {"publish", "reply", "message",
                                            "engage", "search", "inbox"})
        self.assertNotIn("engage", info["actions"])           # 投票操纵红线：不实现
        self.assertNotIn("message", info["actions"])          # HN 无 DM


if __name__ == "__main__":
    unittest.main()
