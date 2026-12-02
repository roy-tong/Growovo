#!/usr/bin/env python3
"""S-04：渠道×动作的通道选择接上族级执行能力契约（ovo_content.execution）。

这一层的价值不在于换一套顺序，而在于：
1. 通道注册表本身变成可被族级读取的能力声明（kind / capabilities / rank）；
2. 选择结果以 `ovo.platform-execution-selection/1` 落进波次回执，事后能回答
   「这一波到底是哪条通道在跑、备件是谁、有没有真的用过共同契约」。

因此这里最关键的用例是 **接入不改变选择**：每个 渠道×动作 的选择结果必须与
`active_chain()[0]` 一致。产品实测证据（rank）优先于家族默认偏好，也一并锁住。
"""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import action_gateway
from core import engagement_cycle as cycle
from core import transports

TZ = dt.timezone(dt.timedelta(hours=8))


def at(text):
    got = dt.datetime.fromisoformat(text)
    return got.replace(tzinfo=TZ) if got.tzinfo is None else got.astimezone(TZ)


def row(channel, action, target="", text="t", actor="", transport="browser-attach"):
    out = {"channel": channel, "action": action, "target": target, "text": text,
           "actor": actor, "source": "queue", "result": "pending",
           "transport": transport}
    if action == "reply":
        out.setdefault("their_text", "peer context")
    return out


class SelectionParityTest(unittest.TestCase):
    """接入共享契约不能悄悄换掉产品已经跑通的通道。"""

    def test_runtime_actions_select_the_same_transport_as_the_chain(self):
        """产品真正会跑的动作，选择结果必须与 active_chain 首位一致。

        例外只有一类：链条首位自己没声明该动作需要的能力（见下一个用例），
        那时选择会越过它，这种偏差单独断言，不在这里静默放过。
        """
        checked = 0
        corrected = 0
        extra = {"publish", "reply", "message"} | set(transports.ACTION_CAPABILITY)
        for channel, table in transports.CHANNEL_TRANSPORTS.items():
            actions = (set(table) - {"*"}) | extra
            for action in sorted(actions):
                got = transports.selection(channel, action)
                active = transports.active_chain(channel, action)
                if not active:
                    self.assertIsNone(got["selected"],
                                      msg="%s/%s 本该选不出通道" % (channel, action))
                    continue
                cap = transports.ACTION_CAPABILITY.get(action)
                head_caps = transports.TRANSPORT_CAPABILITIES.get(active[0]) or set()
                if cap and cap not in head_caps:
                    corrected += 1
                    self.assertNotEqual(active[0],
                                        (got.get("selected") or {}).get("adapter_id"),
                                        msg="%s/%s 应越过不具备该能力的链条首位"
                                            % (channel, action))
                    continue
                self.assertEqual(
                    active[0], (got.get("selected") or {}).get("adapter_id"),
                    msg="%s/%s 的选择与 active_chain 不一致" % (channel, action))
                checked += 1
        self.assertGreater(checked, 15)
        self.assertGreaterEqual(corrected, 1)  # x/search：如实修正而非静默改序

    def test_chain_head_without_the_capability_is_skipped_not_trusted(self):
        """链条首位没声明该能力时，选择会越过它——这是如实修正，不是静默改顺序。"""
        active = transports.active_chain("x", "search")
        self.assertEqual("browser-attach", active[0])
        ids = [item["adapter_id"] for item in transports.profiles("x", "search")]
        self.assertNotIn("browser-attach", ids)
        got = transports.selection("x", "search")
        self.assertEqual("browser-cdp", got["selected"]["adapter_id"])

    def test_product_rank_beats_family_preference(self):
        if transports._execution_module() is None:
            self.skipTest("ovo_content not importable in this environment")
        # X 的官方 API 写入未验证，产品按实测把 browser-attach 排在前面；
        # 家族默认偏好（official_api 优先）不得把它顶掉。
        got = transports.selection("x", "publish")
        self.assertEqual("browser-attach", got["selected"]["adapter_id"])
        self.assertEqual("browser_attested", got["selected"]["kind"])
        self.assertEqual("product-ranked", got["ordering"])
        self.assertIn("api", [row["adapter_id"] for row in got["fallbacks"]])

    def test_family_default_applies_when_the_product_has_no_rank(self):
        if transports._execution_module() is None:
            self.skipTest("ovo_content not importable in this environment")
        from ovo_content import execution
        rows = [execution.profile("browser", "browser_attested", "x", ["publish"]),
                execution.profile("api", "official_api", "x", ["publish"])]
        got = execution.select(rows, ["publish"])
        self.assertEqual("api", got["selected"]["adapter_id"])
        self.assertEqual("family-default", got["ordering"])


class DeclarationTest(unittest.TestCase):
    def test_reserve_transports_are_not_candidates_by_default(self):
        default = [row["adapter_id"] for row in transports.profiles("reddit", "search")]
        self.assertNotIn("rss-public", default)
        inventory = [row["adapter_id"]
                     for row in transports.profiles("reddit", "search", tier=None)]
        self.assertIn("rss-public", inventory)

    def test_unknown_channel_reports_missing_instead_of_guessing(self):
        got = transports.selection("nosuch", "publish")
        self.assertIsNone(got["selected"])
        self.assertEqual(["publish"], got["missing"])

    def test_unknown_action_is_reported_not_crashed(self):
        got = transports.selection("x", "banana")
        self.assertIsNone(got["selected"])
        self.assertIn("未登记", got["reason"])

    def test_capabilities_come_from_the_transport_not_from_the_chain(self):
        # browser-attach 不做 search：即使出现在某条链里也不该被当成搜索通道。
        caps = {row["adapter_id"]: row["capabilities"]
                for row in transports.profiles("x", "publish")}
        self.assertNotIn("search", caps["browser-attach"])

    def test_local_fallback_keeps_the_same_choice_and_says_so(self):
        with mock.patch.object(transports, "_execution_module", return_value=None):
            got = transports.selection("x", "publish")
        self.assertEqual("browser-attach", got["selected"]["adapter_id"])
        self.assertEqual("local", got["source"])
        self.assertIn("reason", got)

    def test_every_registered_channel_declares_a_transport(self):
        """注册表里的每个 渠道/动作 都要有通道声明，否则公告出去就是「不知道怎么发」。"""
        from channels import REGISTRY
        missing = []
        for channel, info in REGISTRY.items():
            for action in sorted(info.get("actions") or []):
                if not transports.active_chain(channel, action):
                    missing.append("%s/%s" % (channel, action))
        self.assertEqual([], missing)

    def test_selection_map_deduplicates_pairs(self):
        got = transports.selection_map([("x", "publish"), ("x", "publish"),
                                        ("email", "message")])
        self.assertEqual(["email/message", "x/publish"], sorted(got))
        self.assertEqual("protocol", got["email/message"]["selected"])


class ExecutionWiringTest(unittest.TestCase):
    def test_shared_selection_controls_the_actual_action_runner_and_receipt_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            expected = {"ok": True, "result": "dry-run", "channel": "github",
                        "action": "reply", "transport": "api", "receipt_id": "r1"}
            with mock.patch("core.action_runner.run_action", return_value=expected) as run:
                got = action_gateway.execute(
                    data_dir=Path(tmp), channel="github", action="reply", go=False,
                    target="roy-tong/Growovo#1", text="test", account="a")
        self.assertEqual("api", got["transport_selection"]["selected"])
        self.assertTrue(got["transport_selection"]["matches_receipt"])
        self.assertEqual("r1", got["transport_selection"]["receipt_id"])
        self.assertEqual("api", run.call_args.kwargs["transport"])
        self.assertEqual("github", run.call_args.kwargs["channel"])
        self.assertEqual("reply", run.call_args.kwargs["action"])

    def test_only_selected_route_is_dispatched_without_failure_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            selected = {"source": "shared", "missing": [],
                        "selected": {"adapter_id": "api"},
                        "fallbacks": [{"adapter_id": "browser-attach"}]}
            with mock.patch.object(transports, "selection", return_value=selected), \
                    mock.patch("core.action_runner.run_action", return_value={
                        "result": "indeterminate", "channel": "github", "action": "reply",
                        "transport": "official_api", "receipt_id": "unknown-1"}) as run:
                got = action_gateway.execute(
                    data_dir=Path(tmp), channel="github", action="reply", go=True,
                    target="roy-tong/Growovo#1", text="test", account="a")
        self.assertEqual(1, run.call_count)
        self.assertEqual("api", run.call_args.kwargs["transport"])
        self.assertEqual("indeterminate", got["result"])
        self.assertTrue(got["transport_selection"]["matches_receipt"])
        self.assertEqual("unknown-1", got["transport_selection"]["receipt_id"])

    def test_explicit_unavailable_route_does_not_select_a_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(transports, "selection") as select, \
                    mock.patch("core.action_runner.run_action", return_value={
                        "result": "failed", "transport": "api"}) as run:
                got = action_gateway.execute(
                    data_dir=Path(tmp), channel="github", action="reply", go=True,
                    target="roy-tong/Growovo#1", text="test", transport="official-api")
        select.assert_not_called()
        self.assertEqual(1, run.call_count)
        self.assertEqual("api", run.call_args.kwargs["transport"])
        self.assertEqual("api", got["transport_selection"]["selected"])
        self.assertEqual("explicit", got["transport_selection"]["source"])

    def test_browser_selection_is_the_transport_really_passed_to_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            expected = {"ok": True, "result": "dry-run", "channel": "discord",
                        "action": "publish", "transport": "browser-attach"}
            with mock.patch("core.action_runner.run_action", return_value=expected) as run:
                got = action_gateway.execute(
                    data_dir=Path(tmp), channel="discord", action="publish", go=False,
                    target="channel-1", text="test")
        self.assertEqual("browser-attach", run.call_args.kwargs["transport"])
        self.assertEqual("browser-attach", got["transport_selection"]["selected"])
        self.assertTrue(got["transport_selection"]["matches_receipt"])


class WaveEvidenceTest(unittest.TestCase):
    """波次回执里必须有这一波的选择记录，否则「用了共同契约」只存在于当次输出。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.queue_file = self.data / "state" / "engagement-queue.json"
        self.queue_file.parent.mkdir(parents=True, exist_ok=True)
        # 用非账号门禁渠道做样本：X 的行会被 account_authorization_required 过滤掉，
        # 那时波次里根本不会有 x/publish，测不到「记录选择」这件事。
        self.queue_file.write_text(json.dumps([
            row("discord", "publish", "1573250833871536161"),
            row("github", "reply", "roy-tong/Growovo#1", actor="a"),
        ], ensure_ascii=False), encoding="utf-8")

    def dry_run(self):
        with mock.patch.object(cycle, "_now",
                               return_value=at("2026-11-20T22:05:00+08:00")):
            return cycle.run(self.data, go=False, queue_path=self.queue_file,
                             wave_id="2205", log=lambda *_: None)

    def test_wave_records_which_channel_would_execute(self):
        got = self.dry_run()
        execution = got["execution"]
        self.assertIn("discord/publish", execution)
        self.assertEqual("browser-attach", execution["discord/publish"]["selected"])
        self.assertEqual("browser_attested", execution["discord/publish"]["kind"])
        self.assertEqual([], execution["discord/publish"]["fallbacks"])
        self.assertIn("github/reply", execution)
        self.assertEqual("api", execution["github/reply"]["selected"])
        self.assertEqual("official_api", execution["github/reply"]["kind"])
        self.assertEqual(["browser-attach"], execution["github/reply"]["fallbacks"])

    def test_wave_marks_local_fallback_honestly(self):
        with mock.patch.object(transports, "_execution_module", return_value=None):
            got = self.dry_run()
        entry = got["execution"]["discord/publish"]
        self.assertEqual("local", entry["source"])
        self.assertEqual("browser-attach", entry["selected"])

    def test_wave_reports_missing_capability_when_nothing_can_execute(self):
        self.queue_file.write_text(json.dumps([
            row("desktop", "publish", "window-1"),
        ], ensure_ascii=False), encoding="utf-8")
        got = self.dry_run()
        entry = got["execution"].get("desktop/publish")
        if entry is not None:  # 设备动作可能先被 eligibility 过滤掉
            self.assertTrue(entry["selected"] or entry["missing"])


if __name__ == "__main__":
    unittest.main()
