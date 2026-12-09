import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import growth_assets


def spec(command=None):
    return {
        "id": "demo",
        "title": "Run a receipt-aware GTM demo",
        "scenario": "Agent returns a confident completion message",
        "audience": "Agent developers",
        "value": "Separate action receipts from user outcomes",
        "cta": {"kind": "run_demo", "url": "https://example.invalid/demo"},
        "steps": ["Clone the repository", "Run the demo", "Read the result card"],
        "expected_output": "A receipt and a result card",
        "limitations": ["Offline synthetic example"],
        "reproduction": {
            "command": command or [sys.executable, "-c", "print('demo-ok')"],
            "authorized": True,
            "by": "tester",
            "timeout_sec": 10,
        },
    }


class GrowthAssetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = self.tmp.name

    def test_reproduced_asset_can_be_repurposed_by_channel(self):
        asset = growth_assets.create(self.data, "svc-test", spec())
        self.assertTrue(asset["reproduced"])
        self.assertEqual(0, asset["reproduction"]["exit_code"])
        self.assertIn("demo-ok", asset["reproduction"]["stdout"])
        variants = growth_assets.repurpose(self.data, "svc-test", "demo", ["github", "x", "email"])
        self.assertEqual(3, len(variants))
        x_text = Path(variants["x"]["path"]).read_text()
        self.assertLessEqual(len(x_text), 280)
        self.assertIn("https://example.invalid/demo", x_text)
        github = Path(variants["github"]["path"]).read_text()
        self.assertIn("Run the demo", github)
        self.assertIn("Offline synthetic example", github)

    def test_failed_reproduction_cannot_be_repurposed(self):
        request = spec([sys.executable, "-c", "raise SystemExit(2)"])
        asset = growth_assets.create(self.data, "svc-test", request)
        self.assertFalse(asset["reproduced"])
        with self.assertRaisesRegex(ValueError, "reproduced"):
            growth_assets.repurpose(self.data, "svc-test", "demo", ["x"])

    def test_unauthorized_command_does_not_execute(self):
        request = spec()
        request["reproduction"]["authorized"] = False
        with mock.patch("core.growth_assets.subprocess.run") as runner:
            with self.assertRaisesRegex(ValueError, "authorized"):
                growth_assets.create(self.data, "svc-test", request)
        runner.assert_not_called()

    def _artifact(self, **overrides):
        import hashlib
        from types import SimpleNamespace

        def digest(document):
            canonical = json.dumps(document, sort_keys=True, separators=(",", ":"),
                                   ensure_ascii=False).encode()
            return "sha256:" + hashlib.sha256(canonical).hexdigest()

        shared = SimpleNamespace(
            require_artifact=lambda document: document,
            artifact_digest=digest,
            summary=lambda document: {"checks": {}},
        )
        content = "A reviewed content draft."
        document = {
            "schema": "ovo.content-artifact/1",
            "artifact_id": "folovo-TEST-ARTIFACT",
            "artifact_type": "long_article",
            "platform": "x",
            "language": "en",
            "content": content,
            "provenance": {
                "content_engine_version": "0.17.0",
                "platform_pack_digest": "sha256:" + "0" * 64,
                "prompt_recipe_version": "",
                "source_digest": "sha256:" + "1" * 64,
                "source_task_id": "svc-test",
            },
            "checks": [{"id": "draft_approval", "verdict": "PASS", "evidence_ref": "R1"}],
            "approval": {
                "actor": "editor", "approved_at": "2026-12-09T10:00:00+08:00",
                "review_verdict": "PASS", "review_id": "R1",
                "content_sha256": "sha256:" + hashlib.sha256(content.encode()).hexdigest(),
                "channel": "cli",
            },
            "status": "draft_ready",
            "delivery_state": "not_submitted",
        }
        document.update(overrides)
        if "approval" in overrides and overrides["approval"] is None:
            document.pop("approval", None)
        elif document.get("approval") is not None:
            document["approval"] = dict(document["approval"])
        return shared, document

    def test_content_handoff_requires_a_named_bound_approval(self):
        shared, document = self._artifact()
        with mock.patch("core.growth_assets.knowledge_bridge.load_content_module",
                        return_value=shared):
            result = growth_assets.review_content_artifact(
                document, shared.artifact_digest(document), "x", "svc-test")
            self.assertEqual("editor", result["approval"]["actor"])
            self.assertFalse(result["send_authorized"])
            base = document["approval"]
            for patch, message in (
                ({"approval": None}, "approval"),
                ({"approval": {**base, "actor": ""}}, "approver"),
                ({"approval": {**base, "channel": "mcp"}}, "channel"),
                ({"approval": {**base, "review_verdict": "UNCHECKED"}},
                 "exception reason"),
                ({"approval": {**base, "review_verdict": "FAIL"}}, "failed review"),
                ({"approval": {**base, "review_id": "R-other"}}, "cited"),
            ):
                _, broken = self._artifact(**patch)
                with self.assertRaisesRegex(ValueError, message):
                    growth_assets.review_content_artifact(
                        broken, shared.artifact_digest(broken), "x", "svc-test")
            with self.assertRaisesRegex(ValueError, "service id"):
                growth_assets.review_content_artifact(
                    document, shared.artifact_digest(document), "x", "")
            with self.assertRaisesRegex(ValueError, "different growth task"):
                growth_assets.review_content_artifact(
                    document, shared.artifact_digest(document), "x", "svc-other")


if __name__ == "__main__":
    unittest.main()
