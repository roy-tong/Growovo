#!/usr/bin/env python3
"""抖音渠道：官方 CLI 适配器、门禁接线与回执纪律。

用法与边界来自官方 Skill（douyin-open-cli 1.0.3）：
  - 写操作必须 --yes；--dry-run 只做本地预览，不证明服务端接受
  - 超时或 WRITE_OUTCOME_UNKNOWN 结果未知：先回读，禁止自动重试
  - 投稿成功只代表「已提交」，审核与公开可见性另算
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from channels import douyin  # noqa: E402
from core import action_runner, platform_caps, transports  # noqa: E402
from core.ledger import Ledger  # noqa: E402
from core.platform_compliance import policy_row  # noqa: E402

FAKE_CLI = r'''#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
log = os.environ.get("DOUYIN_FAKE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(args) + "\n")
mode = os.environ.get("DOUYIN_FAKE_MODE", "ok")

def emit(payload, code=0):
    print(json.dumps(payload))
    sys.exit(code)

if args[:2] == ["auth", "status"]:
    emit({"ok": True, "data": {
        "logged_in": mode != "logged_out",
        "credential_status": "missing" if mode == "logged_out" else "ok",
        "missing_scopes": [],
        "reauthorization_required": mode == "logged_out",
        "reauthorization_reason": "" if mode != "logged_out" else "credentials_missing",
        "required_scopes": [],
    }})

write = (args[:2] in (["video", "publish"], ["comment", "create"], ["comment", "reply"]))
if write:
    if mode == "unknown":
        emit({"ok": False, "error": {"code": "WRITE_OUTCOME_UNKNOWN",
                                     "message": "result unknown"}}, 1)
    if mode == "auth":
        emit({"ok": False, "error": {"code": "AUTH_REQUIRED",
                                     "message": "no local login credentials"}}, 1)
    if "--dry-run" in args:
        emit({"ok": True, "data": {"dry_run": True, "submitted": False}})
    emit({"ok": True, "data": {"video_id": "7123456789", "comment_id": "987654321"}})

if args[:2] == ["video", "list"]:
    emit({"ok": True, "data": {"items": [{"video_id": "1"}]}})
if args[:2] == ["comment", "list"]:
    emit({"ok": True, "data": {"comments": [{"comment_id": "1"}]}})
if args[:1] == ["search"]:
    emit({"ok": True, "data": {"items": []}})
emit({"ok": False, "error": {"code": "INVALID_ARGUMENT", "message": "unexpected"}}, 1)
'''


class DouyinTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.data.mkdir(parents=True)
        self.bin = Path(tmp.name) / "douyin-open-cli"
        self.bin.write_text(FAKE_CLI, encoding="utf-8")
        self.bin.chmod(0o755)
        self.log = Path(tmp.name) / "calls.jsonl"
        self.env = mock.patch.dict(os.environ, {
            "DOUYIN_OPEN_CLI_BIN": str(self.bin),
            "DOUYIN_FAKE_LOG": str(self.log),
            "DOUYIN_FAKE_MODE": "ok",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.video = Path(tmp.name) / "clip.mp4"
        self.video.write_bytes(b"fake-video")

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def write_calls(self):
        return [c for c in self.calls()
                if c[:2] in (["video", "publish"], ["comment", "create"],
                             ["comment", "reply"])]

    def ledger(self):
        return Ledger(self.data / "ledger.jsonl").all()


class AdapterWriteTests(DouyinTestCase):
    def test_publish_dry_run_uploads_nothing(self):
        rec = douyin.publish("3 秒演示", target=str(self.video), go=False,
                             campaign="c1", data_dir=self.data)
        self.assertEqual("dry-run", rec["result"])
        self.assertFalse(rec["submitted"])
        call = self.write_calls()[0]
        self.assertIn("--dry-run", call)
        self.assertNotIn("--yes", call)
        self.assertEqual("dry-run", self.ledger()[-1]["result"])

    def test_publish_commits_with_receipt_and_ledger(self):
        rec = douyin.publish("3 秒演示", target=str(self.video), go=True,
                             campaign="c1", data_dir=self.data)
        self.assertEqual("committed", rec["result"])
        self.assertEqual("7123456789", rec["ref"])
        self.assertTrue(rec["submitted"])
        self.assertEqual("douyin-cli", rec["transport"])
        call = self.write_calls()[0]
        self.assertIn("--yes", call)
        self.assertIn("--file", call)
        entry = self.ledger()[-1]
        self.assertEqual("committed", entry["result"])
        self.assertTrue(entry["submitted"])
        self.assertEqual("official_cli", entry["execution_mode"])

    def test_publish_unknown_outcome_is_indeterminate_and_never_retried(self):
        os.environ["DOUYIN_FAKE_MODE"] = "unknown"
        rec = douyin.publish("3 秒演示", target=str(self.video), go=True,
                             campaign="c1", data_dir=self.data)
        self.assertEqual("indeterminate", rec["result"])
        self.assertTrue(rec["submitted"])
        self.assertIn("不要重试", rec["detail"])
        self.assertEqual(1, len(self.write_calls()), "写入未知时不得自动重试")

    def test_publish_auth_required_is_rejected_before_write(self):
        os.environ["DOUYIN_FAKE_MODE"] = "logged_out"
        rec = douyin.publish("3 秒演示", target=str(self.video), go=True,
                             campaign="c1", data_dir=self.data)
        self.assertEqual("rejected", rec["result"])
        self.assertFalse(rec["submitted"])
        self.assertIn("mkt douyin auth", rec["detail"])
        # 登录态预检失败时不应调用 publish
        self.assertEqual([], self.write_calls())

    def test_publish_missing_file_rejected_without_cli(self):
        rec = douyin.publish("3 秒演示", target=str(self.video) + ".missing",
                             go=True, campaign="c1", data_dir=self.data)
        self.assertEqual("rejected", rec["result"])
        self.assertIn("不存在", rec["detail"])
        self.assertEqual([], self.calls())

    def test_daily_quota_slices_the_fourth_publish(self):
        for index in range(3):
            rec = douyin.publish(f"第 {index + 1} 条", target=str(self.video),
                                 go=True, campaign="c1", data_dir=self.data)
            self.assertEqual("committed", rec["result"], rec)
        blocked = douyin.publish("第 4 条", target=str(self.video),
                                 go=True, campaign="c1", data_dir=self.data)
        self.assertEqual("rejected", blocked["result"])
        self.assertIn("日预算", blocked["detail"])

    def test_reply_creates_comment_without_comment_id(self):
        rec = douyin.reply("谢谢关注", target="https://www.douyin.com/video/7123456789",
                           go=True, campaign="c1", data_dir=self.data)
        self.assertEqual("committed", rec["result"])
        call = self.write_calls()[0]
        self.assertEqual(["comment", "create"], call[:2])
        self.assertIn("7123456789", call)

    def test_reply_replies_with_comment_id(self):
        rec = douyin.reply("谢谢关注", target="7123456789", comment_id=987654321,
                           go=True, campaign="c1", data_dir=self.data)
        self.assertEqual("committed", rec["result"])
        call = self.write_calls()[0]
        self.assertEqual(["comment", "reply"], call[:2])
        self.assertIn("--comment-id", call)
        self.assertEqual("987654321", call[call.index("--comment-id") + 1])

    def test_reply_rejects_non_video_target(self):
        rec = douyin.reply("谢谢", target="someone", go=True,
                            campaign="c1", data_dir=self.data)
        self.assertEqual("rejected", rec["result"])
        self.assertEqual([], self.write_calls())


class RunnerWiringTests(DouyinTestCase):
    def test_dry_run_goes_through_gateway_and_reports_transport(self):
        from core import action_gateway
        rec = action_gateway.execute(
            channel="douyin", action="publish", data_dir=self.data,
            campaign="", go=False, allow_unverified=True,
            target=str(self.video), text="3 秒演示", log=lambda *_: None)
        self.assertEqual("dry-run", rec["result"])
        selection = rec["transport_selection"]
        self.assertEqual("douyin-cli", selection["selected"])
        self.assertTrue(selection["matches_receipt"])

    def test_unverified_write_requires_explicit_allow(self):
        with self.assertRaises(action_runner.ActionError) as ctx:
            action_runner.run_action(
                channel="douyin", action="publish", data_dir=self.data,
                campaign="c1", go=True, allow_unverified=False,
                target=str(self.video), text="3 秒演示", log=lambda *_: None)
        self.assertIn("UNVERIFIED", str(ctx.exception))

    def test_reviewed_plan_gate_still_blocks_unapproved_campaign(self):
        with self.assertRaises(action_runner.ActionError) as ctx:
            action_runner.run_action(
                channel="douyin", action="publish", data_dir=self.data,
                campaign="no-plan", go=True, allow_unverified=True,
                target=str(self.video), text="3 秒演示", log=lambda *_: None)
        self.assertIn("人审门禁", str(ctx.exception))


class RegistryWiringTests(unittest.TestCase):
    def test_registry_declares_official_cli_route(self):
        from channels import REGISTRY
        self.assertEqual("UNVERIFIED", REGISTRY["douyin"]["status"])
        self.assertEqual({"douyin-cli"}, REGISTRY["douyin"]["transports"])
        self.assertTrue({"publish", "reply", "search", "inbox"} <=
                        REGISTRY["douyin"]["actions"])

    def test_transport_selection_uses_official_cli(self):
        for action in ("publish", "reply", "search"):
            selected = transports.selection("douyin", action)["selected"]
            self.assertEqual("douyin-cli", selected["adapter_id"])
            self.assertEqual("official_api", selected["kind"])
            self.assertIn("search", selected["capabilities"])

    def test_platform_capability_is_gated_until_first_real_run(self):
        row = platform_caps.classify("douyin")
        self.assertEqual("gated", row["tier"])
        self.assertFalse(row["autonomous"])
        self.assertEqual(["douyin", "publish"], row["write"])

    def test_policy_row_uses_official_route(self):
        row = policy_row("douyin")
        self.assertTrue(row["autonomous_write"])
        self.assertEqual("official_api", row["preferred_route"])

    def test_account_quota_is_persisted(self):
        payload = json.loads((ROOT / "data" / "policies" / "account-quotas.json")
                             .read_text(encoding="utf-8"))
        rows = [r for r in payload["accounts"] if r["platform"] == "douyin"]
        self.assertEqual(1, len(rows))
        self.assertEqual(3, rows[0]["daily_caps"]["publish"])


if __name__ == "__main__":
    unittest.main()
