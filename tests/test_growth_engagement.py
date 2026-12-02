import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import growth_engagement, growth_execution, growth_service
from tests.test_growth_goals import goal


def interaction(external_id="1", existing_user=False, body="How do I run the demo?"):
    return {
        "source": "github", "external_id": external_id,
        "author": "external-user", "body": body,
        "url": "https://example.invalid/interaction/" + external_id,
        "repository": "owner/repo", "parent_id": "owner/repo#1",
        "received_at": "2026-11-23T22:00:00+08:00",
        "existing_user": existing_user,
    }


class GrowthEngagementTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = self.tmp.name

    def start_with_receipt(self, rows=None):
        service = growth_service.start(self.data, goal())
        sid = service["id"]
        growth_engagement.import_interactions(self.data, sid, rows or [interaction("one", True)])
        for row in growth_engagement.list_conversations(self.data, sid):
            growth_engagement.draft(self.data, sid, row["id"], "Run python3 mkt.py demo", by="tester")
        payload = {"target": "issue:owner/repo#1", "text": "Run python3 mkt.py demo",
                   "channels": {"github": {"api": True}}}
        with mock.patch("core.action_runner.run_action",
                        return_value={"result": "indeterminate", "evidence": ""}):
            growth_execution.run(self.data, sid, "github-engage", by="worker-a", payload=payload)
        receipt = "https://github.com/owner/repo/issues/1#issuecomment-9"
        with mock.patch("channels.github.find_replies", return_value=[{"id": 9, "html_url": receipt}]):
            growth_execution.reconcile(self.data, sid, "github-engage", by="tester")
        return sid, receipt

    def test_import_is_idempotent_and_existing_user_has_priority(self):
        growth_engagement.import_interactions(self.data, "svc-test", [interaction("cold")])
        growth_engagement.import_interactions(self.data, "svc-test", [interaction("cold")])
        growth_engagement.import_interactions(self.data, "svc-test", [interaction("known", True)])
        self.assertEqual(2, len(growth_engagement.list_conversations(self.data, "svc-test")))
        next_action = growth_engagement.next_action(self.data, "svc-test")
        self.assertEqual("conv-github-known", next_action["conversation_id"])
        self.assertEqual("draft", next_action["next_step"])
        self.assertGreater(next_action["priority"], 100)

    def test_draft_then_commit_requires_ledger_bound_receipt(self):
        sid, receipt = self.start_with_receipt()
        with self.assertRaisesRegex(ValueError, "receipt"):
            growth_engagement.record_terminal(
                self.data, sid, "conv-github-one", "committed", by="tester")
        with self.assertRaisesRegex(ValueError, "committed"):
            growth_engagement.record_terminal(
                self.data, sid, "conv-github-one", "committed", by="tester",
                receipt_ref="not-a-receipt")
        got = growth_engagement.record_terminal(
            self.data, sid, "conv-github-one", "committed", by="tester", receipt_ref=receipt)
        self.assertEqual("committed", got["status"])
        self.assertTrue(got["completion"]["verified"])
        self.assertTrue(got["completion"]["receipt"]["attempt_id"])
        self.assertEqual({
            "action_id": "github-engage", "channel": "github", "account": "default",
            "target": "issue:owner/repo#1", "readback": receipt,
        }, {key: got["completion"]["receipt"][key]
            for key in ("action_id", "channel", "account", "target", "readback")})
        self.assertIsNone(growth_engagement.next_action(self.data, sid))
        again = growth_engagement.record_terminal(
            self.data, sid, "conv-github-one", "committed", by="tester", receipt_ref=receipt)
        self.assertEqual(got["completion"], again["completion"])
        self.assertEqual(3, len(again["history"]))

    def test_same_attempt_readback_cannot_verify_two_conversations(self):
        sid, receipt = self.start_with_receipt([interaction("one"), interaction("two")])
        growth_engagement.record_terminal(
            self.data, sid, "conv-github-one", "committed", by="tester", receipt_ref=receipt)
        with self.assertRaisesRegex(ValueError, "其他会话"):
            growth_engagement.record_terminal(
                self.data, sid, "conv-github-two", "committed", by="tester", receipt_ref=receipt)
        rows = growth_engagement.list_conversations(self.data, sid)
        self.assertEqual("drafted", next(row for row in rows if row["id"] == "conv-github-two")["status"])

    def test_receipt_target_must_match_durable_conversation(self):
        unrelated = interaction("other")
        unrelated["parent_id"] = "owner/repo#2"
        sid, receipt = self.start_with_receipt([unrelated])
        with self.assertRaisesRegex(ValueError, "target"):
            growth_engagement.record_terminal(
                self.data, sid, "conv-github-other", "committed", by="tester", receipt_ref=receipt)
        row = growth_engagement.list_conversations(self.data, sid)[0]
        self.assertEqual("drafted", row["status"])
        self.assertNotIn("completion", row)

    def test_receipt_account_must_match_frozen_attempt(self):
        sid, receipt = self.start_with_receipt()
        path = Path(self.data) / "ledger.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
        for row in rows:
            if row.get("result") == "committed":
                row["account"] = "another-account"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "account"):
            growth_engagement.record_terminal(
                self.data, sid, "conv-github-one", "committed", by="tester", receipt_ref=receipt)

    def test_verified_completion_only_repeat_is_idempotent(self):
        sid, receipt = self.start_with_receipt()
        got = growth_engagement.record_terminal(
            self.data, sid, "conv-github-one", "committed", by="tester", receipt_ref=receipt)
        again = growth_engagement.record_terminal(
            self.data, sid, "conv-github-one", "committed", by="tester",
            completion={"kind": "verified", "receipt": {"readback": receipt}})
        self.assertEqual(got["completion"], again["completion"])
        self.assertEqual(3, len(again["history"]))
        with self.assertRaisesRegex(ValueError, "attempt_id"):
            growth_engagement.record_terminal(
                self.data, sid, "conv-github-one", "committed", by="tester",
                completion={"kind": "verified", "receipt": {
                    "readback": receipt, "attempt_id": "conflicting-attempt"}})
        self.assertEqual(3, len(growth_engagement.list_conversations(self.data, sid)[0]["history"]))

    def test_manual_conversation_attestation_is_not_verified(self):
        growth_engagement.import_interactions(self.data, "svc-test", [interaction("manual")])
        growth_engagement.draft(
            self.data, "svc-test", "conv-github-manual", "A reviewed answer", by="tester")
        got = growth_engagement.record_terminal(
            self.data, "svc-test", "conv-github-manual", "committed", by="tester",
            completion={"kind": "attested_manual", "reason": "Owner checked the platform manually"})
        self.assertEqual("attested_manual", got["completion"]["kind"])
        self.assertFalse(got["completion"]["verified"])
        self.assertNotIn("receipt", got["completion"])

    def test_dismissal_requires_a_named_reason(self):
        growth_engagement.import_interactions(self.data, "svc-test", [interaction("bot")])
        with self.assertRaisesRegex(ValueError, "reason"):
            growth_engagement.record_terminal(
                self.data, "svc-test", "conv-github-bot", "dismissed", by="tester")
        got = growth_engagement.record_terminal(
            self.data, "svc-test", "conv-github-bot", "dismissed", by="tester",
            reason="robot notification")
        self.assertEqual("robot notification", got["not_replied_reason"])

    def test_status_reports_stale_open_items(self):
        growth_engagement.import_interactions(self.data, "svc-test", [interaction("old")])
        got = growth_engagement.status(
            self.data, "svc-test", now="2026-11-23T23:30:00+08:00", stale_minutes=60)
        self.assertEqual(["conv-github-old"], got["stale"])
        self.assertEqual(1, got["counts"]["needs_draft"])


if __name__ == "__main__":
    unittest.main()
