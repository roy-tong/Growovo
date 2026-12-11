"""Growovo consumes Folovo's approved content artifact without re-authoring it."""
from __future__ import annotations

import unittest

from core.domains.campaigns.content_artifact import SCHEMA, accept_folovo_artifact


def artifact() -> dict:
    return {
        "schema": SCHEMA,
        "artifact_id": "folovo-demo-D1",
        "artifact_type": "long_article",
        "platform": "wechat",
        "language": "zh",
        "content": "# 已批准稿件\n\n正文。",
        "provenance": {"content_engine_version": "0.20.3", "source_task_id": "ct_demo"},
        "checks": [{"id": "draft_approval", "verdict": "PASS", "evidence_ref": "R1"}],
        "approval": {"actor": "roy", "content_sha256": "sha256:" + "0" * 64},
        "status": "draft_ready",
        "delivery_state": "not_submitted",
    }


class ContentArtifactHandoffTest(unittest.TestCase):
    def test_accepts_an_approved_artifact(self):
        accepted = accept_folovo_artifact(artifact())
        self.assertEqual("wechat", accepted["platform"])
        self.assertEqual("roy", accepted["approval"]["actor"])
        self.assertIn("正文", accepted["content"])

    def test_refuses_missing_named_approval(self):
        document = artifact()
        document["approval"] = {"content_sha256": "sha256:" + "0" * 64}
        with self.assertRaisesRegex(ValueError, "named approval"):
            accept_folovo_artifact(document)

    def test_refuses_empty_content(self):
        document = artifact()
        document["content"] = "  "
        with self.assertRaisesRegex(ValueError, "no approved content"):
            accept_folovo_artifact(document)
