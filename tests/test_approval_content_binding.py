#!/usr/bin/env python3
"""审批授权绑内容，不绑路径。

原来的门槛只比路径：`str(Path(queue).resolve())` 有没有出现在审批记录的
`queue` 字段里。于是 `cp approved.json /tmp/run.json && mkt.py cycle run
--queue /tmp/run.json --go` 就把整批审批外的东西发出去了——账号、窗口、
`policy_overrides`、源码与冻结构建绑定全部跳过（2026-11-29 的 drive.py
就是照这个写法跑的）。

这里锁的是四条：

1. 已批准队列复制到别的路径，`go` 与 dry-run 都拒，并报出它归属哪个作业。
2. 复制时混进未绑定的新行，只有被绑定的那些行被挡，其余照常排程——不能
   因为一份队列里有一条审批内的内容，就把整份队列判死。
3. 审批范围内执行（`scheduled_scope.activate`，即 `cycle jobs-tick`）不受
   影响：本作业的行本来就在自己名下。
4. 内容变了的行不受旧审批约束：签名不同就是另一份工作，走正常排程。
"""
import datetime as dt
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import approval, engagement_cycle as cycle, scheduled_scope


class ApprovalContentBindingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.config = self.data / "jobs.json"
        self.queue = self.data / "approved.json"
        self.row = {"id": "one", "channel": "github", "action": "reply",
                    "target": "issue:example/repo#1", "text": "approved reply",
                    "actor": "peer", "context": "approved peer context"}
        self.now = dt.datetime(2026, 11, 20, 22, 5,
                               tzinfo=dt.timezone(dt.timedelta(hours=8)))
        github = mock.patch("core.bridge.gh_post.GH", sys.executable)
        github.start()
        self.addCleanup(github.stop)
        self.job = {"id": "first", "kind": "wave",
                    "at": (self.now - dt.timedelta(seconds=3)).isoformat(),
                    "expire_after_sec": 3600, "queue": self.queue.name,
                    "accounts": {"github": "owner"}, "targets": {"github/reply": 3}}
        self.config.write_text(json.dumps({"jobs": [self.job]}))
        self.queue.write_text(json.dumps([self.row]))

    def approve(self):
        approved = scheduled_scope.approve(self.data, self.config, by="fixture")
        self.assertTrue(approved["ok"])
        return approved

    def copied_queue(self, rows):
        """审批之后换一个路径落一份队列：drive.py 的 `shutil.copyfile` 形态。"""
        copy = Path(tempfile.mkdtemp()) / "run-first.json"
        self.addCleanup(shutil.rmtree, copy.parent, True)
        copy.write_text(json.dumps(rows))
        return copy

    def run_wave(self, queue, execute, **kwargs):
        params = dict(go=True)
        params.update(kwargs)
        with mock.patch.object(cycle, "_now", return_value=self.now), \
                mock.patch.object(cycle.time, "sleep"), \
                mock.patch("core.action_runner.run_action", side_effect=execute):
            return cycle.run(self.data, queue_path=queue, wave_id="2205",
                             log=lambda *_: None, **params)

    def ok(self, channel, action, data_dir, **_kwargs):
        return {"ok": True, "result": "success", "ledger_result": "committed", "ref": "r1"}

    def test_a_copied_approved_queue_is_refused_with_the_owning_job(self):
        self.approve()
        got = self.run_wave(self.copied_queue([self.row]), self.ok)

        self.assertFalse(got["ok"])
        self.assertEqual("scheduled_queue_requires_job", got["reason"])
        self.assertEqual("first", got["approved_job"])
        self.assertIn("cycle jobs-tick", got["next"])

    def test_the_dry_run_probe_is_refused_too(self):
        """预览若报"能跑"，运维会以为这条路还通，等真跑时才撞墙。"""
        self.approve()
        got = self.run_wave(self.copied_queue([self.row]), self.ok, go=False)
        self.assertEqual("scheduled_queue_requires_job", got["reason"])

    def test_the_original_queue_is_bound_by_path_as_before(self):
        self.approve()
        got = self.run_wave(self.queue, self.ok)
        self.assertEqual("scheduled_queue_requires_job", got["reason"])

    def test_only_the_bound_rows_are_deferred_in_a_mixed_copy(self):
        """混一份新行进来：被绑定的那行挡下，新行照常排程。

        波次级拒只在"整份队列都是审批内容"时成立；掺了新行时若整份判死，
        正常的排程会被审批外的东西连坐。
        """
        self.approve()
        fresh = {"id": "two", "channel": "github", "action": "reply",
                 "target": "issue:example/repo#2", "text": "a different reply",
                 "actor": "peer", "context": "another peer context"}
        got = self.run_wave(self.copied_queue([fresh, self.row]), self.ok)

        self.assertTrue(got.get("ok"), got)
        self.assertEqual(1, got["committed"])
        self.assertEqual(["approval_required"],
                         [d["reason"] for d in got["deferred"]])
        self.assertEqual("issue:example/repo#1", got["deferred"][0]["target"])
        # 被挡的行留在队列里等它自己的作业，不能顺手出队。
        self.assertEqual(1, got["queue_left"])

    def test_rows_inside_an_approved_scope_are_not_rejected(self):
        """`cycle jobs-tick` 走的就是这条路：本作业的行在自己名下，不该被挡。"""
        self.approve()
        clock = mock.Mock(wraps=dt.datetime)
        clock.now.return_value = self.now
        with mock.patch("core.scheduled_scope.datetime", clock), \
                mock.patch("core.platform_compliance.owner_attested_active",
                           return_value=True), \
                scheduled_scope.activate(self.data, self.config, self.job) as (path, _capacity):
            got = self.run_wave(path, self.ok)
        self.assertTrue(got.get("ok"), got)
        self.assertEqual(1, got["committed"])
        self.assertEqual([], [d for d in got["deferred"] if d["reason"] == "approval_required"])

    def test_changed_content_is_a_different_job_and_schedules_normally(self):
        self.approve()
        edited = dict(self.row, text="owner rewrote this reply after approval")
        got = self.run_wave(self.copied_queue([edited]), self.ok)
        self.assertTrue(got.get("ok"), got)
        self.assertEqual(1, got["committed"])

    def test_email_body_field_is_not_treated_as_missing_text(self):
        """`body` 是队列文档字段；审批必须和 queue lint 读同一字段。"""
        self.row = {"id": "one", "channel": "email", "action": "message",
                    "target": "a@example.com", "body": "approved email body"}
        self.job["accounts"] = {"email": "owner"}
        self.job["targets"] = {"email/message": 1}
        self.queue.write_text(json.dumps([self.row]))
        self.config.write_text(json.dumps({"jobs": [self.job]}))
        approved = self.approve()
        self.assertTrue(approved["ok"], approved)
        self.assertEqual([], cycle.queue_text_errors([self.row]))

    def test_queue_level_channel_action_are_inherited_by_rows(self):
        """文档队列把 channel/action 放在顶层；审批不能要求每行重复。"""
        queue = {"campaign": "email-batch", "channel": "email", "action": "message",
                 "items": [{"id": "one", "target": "a@example.com", "body": "approved"}]}
        self.queue.write_text(json.dumps(queue))
        self.job["accounts"] = {"email": "owner"}
        self.job["targets"] = {"email/message": 1}
        self.config.write_text(json.dumps({"jobs": [self.job]}))
        approved = self.approve()
        self.assertTrue(approved["ok"], approved)

    def test_execution_queue_list_is_readable_during_fingerprint_verification(self):
        plan = {"waves": [{"queue": self.queue.name}]}
        payloads = approval._queue_payloads(plan, data_dir=self.data)
        self.assertEqual([str(self.queue.resolve())], [item["path"] for item in payloads])
        self.assertEqual([self.row], payloads[0]["queue"]["items"])


class BoundItemsTest(unittest.TestCase):
    """`bound_items` 是行级闸门的输入，单独锁住它读什么、不读什么。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        (self.data / "approvals").mkdir()

    def write_record(self, name, jobs):
        (self.data / "approvals" / ("schedule-%s.json" % name)).write_text(
            json.dumps({"jobs": jobs}))

    def test_a_broken_approval_file_does_not_hide_the_others(self):
        (self.data / "approvals" / "schedule-broken.json").write_text('{"jobs": {')
        self.write_record("ok", {"first": {"queue": "/tmp/a.json", "items": {"one": "sig"}}})
        self.assertEqual({"one": "sig"}, scheduled_scope.bound_items(self.data))

    def test_an_empty_approval_record_binds_nothing(self):
        self.write_record("empty", {"first": {"queue": "/tmp/a.json", "items": {}}})
        self.assertEqual({}, scheduled_scope.bound_items(self.data))

    def test_inside_a_scope_nothing_is_reported_as_foreign(self):
        self.write_record("ok", {"first": {"queue": "/tmp/a.json", "items": {"one": "sig"}}})
        token = scheduled_scope._active.set({"job_id": "first"})  # noqa: SLF001
        try:
            self.assertEqual({}, scheduled_scope.bound_items(self.data))
        finally:
            scheduled_scope._active.reset(token)  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
