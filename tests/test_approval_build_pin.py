#!/usr/bin/env python3
"""审批绑定冻结构建：工作树后续迭代不应让已审批作业失效。"""
import json
import tempfile
import unittest
from pathlib import Path

from core import scheduled_build, scheduled_scope


class BuildPinnedApprovalTest(unittest.TestCase):
    def test_live_tree_change_does_not_invalidate_build_pinned_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            config = data / "jobs.json"
            queue = data / "queue.json"
            queue.write_text("[]", encoding="utf-8")
            job = {"id": "j1", "kind": "wave", "at": "2026-11-30T01:00:00+08:00",
                   "requires": [], "queue": str(queue)}
            config.write_text(json.dumps({"jobs": [job]}), encoding="utf-8")
            build = scheduled_build.freeze(data)
            record = scheduled_scope._record(data, config)
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(json.dumps({
                "by": "roy", "approved_at": "2026-11-29T22:00:00+08:00",
                "workspace": str(data.resolve()), "source": "deadbeef",
                "build": build,
                "jobs": {"j1": {
                    "job": scheduled_scope.digest(scheduled_scope.job_spec(job)),
                    "queue": str(queue.resolve()),
                    "start": "2026-11-30T01:00:00+08:00",
                    "end": "2026-11-30T02:00:00+08:00",
                }},
            }), encoding="utf-8")

            got = scheduled_scope.approval_state(data, config, job)
            self.assertEqual("valid", got["status"])
            self.assertTrue(got["live_source_changed"])
            self.assertEqual("frozen_build", got["execution_mode"])

    def test_missing_build_still_reports_source_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            config = data / "jobs.json"
            queue = data / "queue.json"
            queue.write_text("[]", encoding="utf-8")
            job = {"id": "j1", "kind": "wave", "at": "2026-11-30T01:00:00+08:00",
                   "requires": [], "queue": str(queue)}
            config.write_text(json.dumps({"jobs": [job]}), encoding="utf-8")
            record = scheduled_scope._record(data, config)
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(json.dumps({
                "by": "roy", "approved_at": "2026-11-29T22:00:00+08:00",
                "workspace": str(data.resolve()), "source": "deadbeef",
                "build": "f" * 64,
                "jobs": {"j1": {
                    "job": scheduled_scope.digest(scheduled_scope.job_spec(job)),
                    "queue": str(queue.resolve()),
                    "start": "2026-11-30T01:00:00+08:00",
                    "end": "2026-11-30T02:00:00+08:00",
                }},
            }), encoding="utf-8")

            got = scheduled_scope.approval_state(data, config, job)
            self.assertEqual("source_changed", got["status"])


if __name__ == "__main__":
    unittest.main()


class QueueTextApprovalTest(unittest.TestCase):
    def test_approve_rejects_queue_with_missing_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            config = data / "jobs.json"
            queue = data / "w1.json"
            queue.write_text(json.dumps([{
                "id": "r1", "channel": "x", "action": "reply",
                "target": "https://x.com/a/status/1", "text": "",
            }]), encoding="utf-8")
            job = {"id": "j1", "kind": "wave", "at": "2026-11-30T01:00:00+08:00",
                   "requires": [], "queue": "w1.json",
                   "accounts": {"x": "@elliwoodtong"}, "allowed_channels": ["x"],
                   "expire_after_sec": 3000, "targets": {"x/reply": 1}}
            config.write_text(json.dumps({"version": 1, "jobs": [job]}), encoding="utf-8")
            with self.assertRaises(scheduled_scope.ScopeError) as ctx:
                scheduled_scope.approve(data, config, by="roy")
            self.assertIn("queue_text_missing", str(ctx.exception))
