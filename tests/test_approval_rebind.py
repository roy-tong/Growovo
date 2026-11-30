#!/usr/bin/env python3
"""审批契约的两半：内容授权不随代码变化，构建可用性才随代码变化。

原来的审批记录用同一个指纹既管「批准了什么内容」又管「代码是什么版本」：
工作树被后续迭代改两行，十几个已经审过的作业全部作废，只能把内容重新审
一遍——而内容一个字都没变。

`rebind` 把这件事变成「换一份可执行的构建，重放同一份内容授权」：逐条核对
行的签名、账号、窗口与 policy_overrides 仍是原样，只替换 `build` 与 `source`，
并记下是谁、什么时候、从哪个源码指纹重签的。内容有任何变化就拒绝——那种
情况必须重新审批，不能靠重签混过去。重签必须由具名的人发起，调度器不会自动
触发它。
"""
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import scheduled_scope
from core.run_manifest import source_fingerprint

REPO = Path(__file__).resolve().parents[1]


class ApprovalRebindTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.config = self.data / "jobs.json"
        self.queue = self.data / "approved.json"
        self.row = {"id": "one", "channel": "github", "action": "reply",
                    "target": "issue:example/repo#1", "text": "approved reply",
                    "actor": "peer", "context": "approved peer context"}
        self.now = dt.datetime.now().astimezone()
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
        got = scheduled_scope.approve(self.data, self.config, by="fixture")
        self.assertTrue(got["ok"])
        return got

    def record_path(self):
        return scheduled_scope._record(self.data, self.config)  # noqa: SLF001

    def record(self):
        return json.loads(self.record_path().read_text())

    def simulate_source_drift(self, *, keep_build=False):
        """工作树在审批之后改过：源码指纹换成旧值，冻结构建也一并失效。

        `keep_build=True` 保留可用的冻结构建——那种情况审批照常按冻结副本执行，
        不需要重签；只有构建也验不过时才轮到 `rebind`。
        """
        record = self.record()
        record["source"] = "0" * 64
        if not keep_build:
            record["build"] = "f" * 64
        self.record_path().write_text(json.dumps(record, ensure_ascii=False, sort_keys=True))

    def test_source_drift_with_a_usable_build_keeps_running_from_the_frozen_copy(self):
        self.approve()
        self.simulate_source_drift(keep_build=True)
        state = scheduled_scope.approval_state(self.data, self.config, self.job)
        self.assertEqual("valid", state["status"])
        self.assertTrue(state["live_source_changed"])
        self.assertEqual("frozen_build", state["execution_mode"])

    def test_source_drift_reports_rebind_available_when_content_is_unchanged(self):
        self.approve()
        self.simulate_source_drift()
        state = scheduled_scope.approval_state(self.data, self.config, self.job)
        self.assertEqual("source_changed", state["status"])
        self.assertTrue(state["live_source_changed"])
        self.assertTrue(state["content_unchanged"])
        self.assertTrue(state["rebind_available"])

    def test_rebind_resigns_only_the_build_and_source(self):
        self.approve()
        before = self.record()
        self.simulate_source_drift()

        got = scheduled_scope.rebind(self.data, self.config, by="Roy", now=self.now)

        after = self.record()
        self.assertTrue(got["ok"])
        self.assertEqual(["first"], got["rebound_jobs"])
        self.assertEqual(source_fingerprint(REPO)["sha256"], after["source"])
        # 内容授权一个字节都没动：内容指纹与逐条签名保持原样。
        self.assertEqual(before["jobs"]["first"]["content_sha256"],
                         after["jobs"]["first"]["content_sha256"])
        self.assertEqual(before["jobs"]["first"]["items"], after["jobs"]["first"]["items"])
        self.assertEqual(before["by"], after["by"])

    def test_rebind_leaves_a_trace_of_who_and_what(self):
        self.approve()
        self.simulate_source_drift()
        scheduled_scope.rebind(self.data, self.config, by="Roy", now=self.now)

        history = self.record()["rebinds"]
        self.assertEqual("Roy", history[-1]["by"])
        self.assertEqual("0" * 64, history[-1]["from_source"])
        self.assertEqual(source_fingerprint(REPO)["sha256"], history[-1]["to_source"])
        self.assertTrue(history[-1]["at"])

    def test_rebind_requires_a_named_human(self):
        self.approve()
        self.simulate_source_drift()
        before = self.record_path().read_text()
        with self.assertRaisesRegex(ValueError, "schedule_approver_required"):
            scheduled_scope.rebind(self.data, self.config, by="")
        self.assertEqual(before, self.record_path().read_text())

    def test_changed_content_is_refused_and_must_be_reapproved(self):
        self.approve()
        self.simulate_source_drift()
        self.queue.write_text(json.dumps([dict(self.row, text="rewritten after approval")]))
        with self.assertRaisesRegex(ValueError, "content_changed"):
            scheduled_scope.rebind(self.data, self.config, by="Roy", now=self.now)

    def test_an_edited_scope_is_refused_even_if_the_queue_matches(self):
        """记录被改过（窗口、账号、覆盖项）也不是同一次授权。"""
        self.approve()
        self.simulate_source_drift()
        record = self.record()
        record["jobs"]["first"]["accounts"] = {"github": "someone-else"}
        self.record_path().write_text(json.dumps(record, ensure_ascii=False, sort_keys=True))
        with self.assertRaisesRegex(ValueError, "content_changed"):
            scheduled_scope.rebind(self.data, self.config, by="Roy", now=self.now)

    def test_job_config_change_blocks_rebind(self):
        self.approve()
        self.simulate_source_drift()
        changed = dict(self.job, targets={"github/reply": 9})
        self.config.write_text(json.dumps({"jobs": [changed]}))
        with self.assertRaisesRegex(ValueError, "scheduled_job_changed"):
            scheduled_scope.rebind(self.data, self.config, by="Roy", now=self.now)

    def test_rebind_without_an_approval_is_refused(self):
        with self.assertRaisesRegex(ValueError, "schedule_approval_required"):
            scheduled_scope.rebind(self.data, self.config, by="Roy", now=self.now)


if __name__ == "__main__":
    unittest.main()
