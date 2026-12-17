"""Comprehensive unit tests for GRW-01 Relationship Memory."""
from __future__ import annotations

import argparse
import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import mcp_server
from core import conversion, followups, growth_cli, growth_engagement, growth_experiments, growth_service
from core.contacts import Contacts
from core.domains.growth.relationship_memory import (
    ASKOVO_FEEDBACK_SCHEMA,
    EVENT_SCHEMA,
    SCHEMA,
    TASK_SCHEMA,
    RelationshipMemoryStore,
)
from tests.test_growth_goals import goal


class RelationshipMemoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = RelationshipMemoryStore(self.root)

    def _start_service(self) -> str:
        return growth_service.start(self.root, goal())["id"]

    def test_cross_store_sync_dedupes_identities_across_all_five_stores(self):
        sid = self._start_service()
        # 1. Contact with email + github + x
        c = Contacts(self.root / "contacts.jsonl").add(
            name="Alice Chen", org="Acme Dev", title="Staff Eng",
            platforms={"email": "Alice@Acme.io", "github": "alice-dev", "x": "@AliceDev"},
            source="github-search", tier=1, evidence_grade="A",
        )
        # 2. Followup keyed by X handle
        followups.Followups(self.root / "followups.jsonl").add(
            platform="x", target="@alicedev", source="thread", note="Sent quickstart", on="2026-12-01",
        )
        # 3. Deal keyed by contact_id
        conversion.Deals(self.root / "deals.jsonl").add(
            contact_id=c["id"], name="Alice Chen", campaign="c1", owner="roy", on="2026-12-02",
        )
        # 4. Inbound engagement conversation keyed by github_app author
        growth_engagement.import_interactions(self.root, sid, [{
            "source": "github_app", "external_id": "issue-comment-1", "author": "alice-dev",
            "body": "How do I pass custom timeout flags in CLI?", "url": "https://github.com/org/repo/issues/42",
            "received_at": "2026-12-10T09:00:00Z", "existing_user": True, "conversation_key": "org/repo#42",
        }])
        # 5. Lifecycle verified activation event for github_app:alice-dev
        exp = growth_experiments.create(self.root, sid, {
            "id": "exp-dev", "hypothesis": "quickstart improves activation",
            "primary_metric": "activation", "target": 1,
            "window": {"start": "2026-12-01", "end": "2026-12-20"},
            "stop_rule": "stop if 0 activations after 14d",
        })
        growth_experiments.observe(self.root, sid, exp["id"], [{
            "id": "evt-act-1", "source": "github_app", "subject": "alice-dev",
            "type": "activation", "at": "2026-12-09T10:00:00Z",
            "source_ref": "product://events/cli-run-123",
            "verification": {"status": "verified", "method": "telemetry_export", "ref": "run-123"},
        }])

        result = self.store.sync_from_stores(service_id=sid, now="2026-12-15T10:00:00Z")
        self.assertEqual(SCHEMA, result["schema"])
        self.assertEqual(1, result["entities_total"])
        self.assertEqual(0, result["suppressed_entities"])

        state = self.store.load()
        ent = next(iter(state["entities"].values()))
        self.assertEqual("email:alice@acme.io", ent["canonical_identity"])
        self.assertEqual("Alice Chen", ent["name"])
        self.assertEqual({"email": "alice@acme.io", "github": "alice-dev", "x": "@alicedev"}, ent["platforms"])
        self.assertEqual(["contacts", "deals", "engagement", "followups", "lifecycle"], ent["sources"])
        self.assertEqual(1, len(ent["open_questions"]))
        self.assertEqual("open", ent["open_questions"][0]["status"])
        self.assertEqual("activation", ent["lifecycle_stage"])
        self.assertEqual(2, len(ent["due_followups"]))

    def test_late_bridge_merges_two_separate_platform_entities(self):
        sid = self._start_service()
        followups.Followups(self.root / "followups.jsonl").add(
            platform="x", target="@bob_ops", source="x-reply", note="initial", on="2026-12-01",
        )
        growth_engagement.import_interactions(self.root, sid, [{
            "source": "github_app", "external_id": "c-2", "author": "bob-gh",
            "body": "Installed v1 successfully!", "url": "https://github.com/org/repo/issues/9",
            "received_at": "2026-12-11T10:00:00Z", "conversation_key": "org/repo#9",
        }])
        first = self.store.sync_from_stores(service_id=sid, now="2026-12-12T00:00:00Z")
        self.assertEqual(2, first["entities_total"])

        # Now a contact bridges @bob_ops and bob-gh
        Contacts(self.root / "contacts.jsonl").add(
            name="Bob Li", platforms={"x": "@bob_ops", "github": "bob-gh"}, tier=1,
        )
        second = self.store.sync_from_stores(service_id=sid, now="2026-12-12T01:00:00Z")
        self.assertEqual(1, second["entities_total"])
        self.assertGreaterEqual(second["merged_identities"], 1)

    def test_record_interaction_appends_event_and_answers_question(self):
        res1 = self.store.record_interaction(
            "dev-carol", platform="github", direction="inbound",
            summary="How do I configure proxy support? Getting timeout errors.",
            sentiment="negative", feedback_tags=["pain", "feature_request"],
            external_ref="https://github.com/org/repo/issues/55",
            occurred_at="2026-12-15T08:00:00Z", service_id="svc-1",
        )
        self.assertEqual(EVENT_SCHEMA, res1["event"]["schema"])
        self.assertEqual("engaged", res1["entity"]["relationship_stage"])
        self.assertEqual(1, len(res1["entity"]["open_questions"]))
        self.assertEqual("open", res1["entity"]["open_questions"][0]["status"])

        # Outbound reply resolves open question on same platform
        res2 = self.store.record_interaction(
            "dev-carol", platform="github", direction="outbound",
            summary="Shared HTTP_PROXY setup snippet in issue #55",
            sentiment="neutral", external_ref="https://github.com/org/repo/issues/55",
            occurred_at="2026-12-15T09:00:00Z", service_id="svc-1",
        )
        self.assertEqual("answered", res2["entity"]["open_questions"][0]["status"])
        self.assertEqual(2, res2["entity"]["interaction_count"])

        # Append-only JSONL log has 2 events
        events = [json.loads(line) for line in self.store.events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(2, len(events))

        with self.assertRaises(ValueError):
            self.store.record_interaction("dev-carol", platform="github", direction="invalid", summary="hi")
        with self.assertRaises(ValueError):
            self.store.record_interaction("", platform="github", direction="inbound", summary="hi")

    def test_next_operational_tasks_priority_and_strict_dnc_suppression(self):
        # Active contacts + DNC + bounced contacts
        c_dnc = Contacts(self.root / "contacts.jsonl").add(
            name="DNC User", platforms={"email": "dnc@example.com", "x": "@dnc_user"},
        )
        Contacts(self.root / "contacts.jsonl").mark(c_dnc["id"], dnc=True)
        c_bounce = Contacts(self.root / "contacts.jsonl").add(
            name="Bounced User", platforms={"email": "bounced@example.com"},
        )
        Contacts(self.root / "contacts.jsonl").mark(c_bounce["id"], bounced=True)
        Contacts(self.root / "contacts.jsonl").add(
            name="Followup User", platforms={"x": "@fu_user"},
        )
        followups.Followups(self.root / "followups.jsonl").add(
            platform="x", target="@fu_user", source="reply", note="check back", on="2026-12-01",
        )
        followups.Followups(self.root / "followups.jsonl").add(
            platform="x", target="@dnc_user", source="reply", note="must be suppressed", on="2026-12-01",
        )
        self.store.sync_from_stores(now="2026-12-15T08:00:00Z")

        # Add entities with distinct event triggers
        self.store.record_interaction("u-question", platform="github", direction="inbound",
                                      summary="Can you explain config schema?", occurred_at="2026-12-15T08:05:00Z")
        self.store.record_interaction("u-churn", platform="email", direction="system",
                                      summary="No activity for 12 days after activation", feedback_tags=["churn_risk"],
                                      occurred_at="2026-12-15T08:10:00Z")
        self.store.record_interaction("u-activated", platform="github", direction="inbound",
                                      summary="Ran first command smoothly", sentiment="positive",
                                      feedback_tags=["first_success", "praise"], occurred_at="2026-12-15T08:15:00Z")
        self.store.record_interaction("u-optout", platform="x", direction="inbound",
                                      summary="Please unsubscribe me", feedback_tags=["unsubscribe"],
                                      occurred_at="2026-12-15T08:20:00Z")
        # Also test live suppress.txt added AFTER sync/record
        self.store.record_interaction("x:@late_suppressed", platform="x", direction="inbound",
                                      summary="Wait, how does billing work?", occurred_at="2026-12-15T08:25:00Z")
        (self.root / "suppress.txt").write_text("@late_suppressed\n", encoding="utf-8")

        result = self.store.next_operational_tasks(now="2026-12-15T10:00:00Z", limit=20)
        self.assertEqual(TASK_SCHEMA, result["schema"])
        self.assertEqual(4, result["suppressed_skipped"])  # dnc + bounced + optout + late_suppressed

        task_entities = {t["entity_id"] for t in result["tasks"]}
        for forbidden in ("u-optout", "x:@late_suppressed"):
            self.assertNotIn(forbidden, task_entities)
        for t in result["tasks"]:
            self.assertNotIn("dnc", t["entity_name"].lower())
            self.assertNotIn("bounced", t["entity_name"].lower())

        types_in_order = [t["task_type"] for t in result["tasks"]]
        self.assertEqual([
            "unanswered_question",
            "churn_risk_intervention",
            "due_followup",
            "activated_developer_onboarding",
            "testimonial_or_case_study",
        ], types_in_order)

        # Limit respected
        limited = self.store.next_operational_tasks(now="2026-12-15T10:00:00Z", limit=2)
        self.assertEqual(2, len(limited["tasks"]))
        self.assertEqual(5, limited["total"])

    def test_export_askovo_feedback_and_business_summary(self):
        self.store.record_interaction(
            "u-1", platform="github", direction="inbound",
            summary="Pricing feels too rigid for solo devs", sentiment="negative",
            feedback_tags=["objection"], occurred_at="2026-12-15T09:00:00Z", service_id="svc-a",
        )
        self.store.record_interaction(
            "u-2", platform="discord", direction="inbound",
            summary="Need webhook retry visibility in dashboard", sentiment="neutral",
            feedback_tags=["feature_request"], occurred_at="2026-12-15T09:30:00Z", service_id="svc-b",
        )
        self.store.record_interaction(
            "u-3", platform="x", direction="inbound",
            summary="Loved the offline demo!", sentiment="positive",
            feedback_tags=["praise", "activated"], occurred_at="2026-12-15T09:45:00Z", service_id="svc-a",
        )

        bundle_all = self.store.export_askovo_feedback()
        self.assertEqual(ASKOVO_FEEDBACK_SCHEMA, bundle_all["schema"])
        self.assertEqual("askovo", bundle_all["target_consumer"])
        self.assertEqual(2, bundle_all["summary"]["total_signals"])
        self.assertEqual(1, bundle_all["summary"]["by_category"]["objection"])
        self.assertEqual(1, bundle_all["summary"]["by_category"]["feature_request"])
        self.assertTrue(all(s["canonical_evidence"] is False for s in bundle_all["signals"]))

        bundle_a = self.store.export_askovo_feedback(service_id="svc-a")
        self.assertEqual(1, bundle_a["summary"]["total_signals"])
        self.assertEqual("u-1", bundle_a["signals"][0]["entity_id"])

        digest = self.store.summary(now="2026-12-15T12:00:00Z")
        self.assertEqual(SCHEMA, digest["schema"])
        self.assertEqual(3, digest["relationships"]["total"])
        self.assertEqual(3, len(digest["relationships"]["changed_today"]))
        self.assertIn("u-3", digest["growth_opportunities"]["activated_developers"])
        self.assertIn("u-3", digest["growth_opportunities"]["testimonial_candidates"])
        self.assertEqual(1, digest["feedback_highlights"]["objections"])
        self.assertEqual(1, digest["feedback_highlights"]["feature_requests"])

    def test_cli_and_mcp_wiring_keep_task_profile_at_10_tools(self):
        # CLI parser round-trip
        parser = argparse.ArgumentParser()
        growth_cli.register(parser)
        args = parser.parse_args([
            "memory", "record", "--entity", "cli-dev", "--platform", "github",
            "--direction", "inbound", "--summary", "How to install via pipx?",
            "--sentiment", "neutral", "--tags", "question,usability",
        ])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = growth_cli.handle(args, self.root)
        self.assertEqual(0, code)
        rec = json.loads(buf.getvalue())
        self.assertEqual("cli-dev", rec["entity"]["entity_id"])

        # MCP dispatch via mkt_growth (nested + shorthand)
        self.assertEqual(10, len(mcp_server.TASK_TOOL_NAMES))
        with mock.patch.object(mcp_server, "DATA", self.root):
            resp_tasks = mcp_server.handle({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "mkt_growth", "arguments": {"action": "memory", "memory_action": "tasks"}},
            })
            resp_summary = mcp_server.handle({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "mkt_growth", "arguments": {"action": "memory-summary"}},
            })
            resp_export = mcp_server.handle({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "mkt_growth", "arguments": {"action": "memory", "memory_action": "export-feedback"}},
            })
        tasks_payload = json.loads(resp_tasks["result"]["content"][0]["text"])
        summary_payload = json.loads(resp_summary["result"]["content"][0]["text"])
        export_payload = json.loads(resp_export["result"]["content"][0]["text"])
        self.assertEqual(TASK_SCHEMA, tasks_payload["schema"])
        self.assertEqual(1, len(tasks_payload["tasks"]))
        self.assertEqual("unanswered_question", tasks_payload["tasks"][0]["task_type"])
        self.assertEqual(SCHEMA, summary_payload["schema"])
        self.assertEqual(ASKOVO_FEEDBACK_SCHEMA, export_payload["schema"])
        self.assertEqual(1, export_payload["summary"]["by_category"]["usability"])

    def test_fix08_event_dedup_concurrent_writes_and_scoped_question_states(self):
        # 1. Event deduplication: repeating the same interaction MUST NOT increment count or append duplicate event
        first = self.store.record_interaction(
            "dev-dan", platform="github", direction="inbound",
            summary="Install failed on Python 3.9",
            interaction_id="gh-comment-1001", issue_id="issue-101",
            conversation_id="org/repo#101", occurred_at="2026-12-15T08:00:00Z",
        )
        self.assertFalse(first["duplicate"])
        self.assertEqual(1, first["entity"]["interaction_count"])

        dup = self.store.record_interaction(
            "dev-dan", platform="github", direction="inbound",
            summary="Install failed on Python 3.9",
            interaction_id="gh-comment-1001", issue_id="issue-101",
            conversation_id="org/repo#101", occurred_at="2026-12-15T08:00:00Z",
        )
        self.assertTrue(dup["duplicate"])
        self.assertEqual(1, dup["entity"]["interaction_count"])

        # 2. Scoped question closure + 3-state separation (message_sent vs answered vs resolved)
        # Same user opens 2 more issues on the SAME platform (github)
        q2 = self.store.record_interaction(
            "dev-dan", platform="github", direction="inbound",
            summary="CLI throws KeyError on empty config?",
            interaction_id="gh-comment-1002", issue_id="issue-102",
            conversation_id="org/repo#102", occurred_at="2026-12-15T08:05:00Z",
        )
        q3 = self.store.record_interaction(
            "dev-dan", platform="github", direction="inbound",
            summary="Can you add YAML export support?",
            interaction_id="gh-comment-1003", issue_id="issue-103",
            conversation_id="org/repo#103", occurred_at="2026-12-15T08:10:00Z",
        )
        self.assertEqual(3, len(q3["entity"]["open_questions"]))

        # Unlinked generic outbound message on github MUST NOT close ANY of the 3 open questions
        generic_out = self.store.record_interaction(
            "dev-dan", platform="github", direction="outbound",
            summary="Thanks for trying the release!",
            interaction_id="gh-out-generic", occurred_at="2026-12-15T08:15:00Z",
        )
        self.assertEqual("message_sent", generic_out["event"]["delivery_status"])
        self.assertEqual(
            ["open", "open", "open"],
            [q["status"] for q in generic_out["entity"]["open_questions"]],
        )

        # Outbound reply scoped specifically to issue-101 -> ONLY issue-101 becomes answered; 102 & 103 stay open!
        scoped_reply = self.store.record_interaction(
            "dev-dan", platform="github", direction="outbound",
            summary="Fixed Python 3.9 wheel in v1.19.1",
            interaction_id="gh-out-101", issue_id="issue-101",
            reply_to_id=first["event"]["event_id"], occurred_at="2026-12-15T08:20:00Z",
        )
        by_issue = {q["issue_id"]: q for q in scoped_reply["entity"]["open_questions"]}
        self.assertEqual("answered", by_issue["issue-101"]["status"])
        self.assertEqual("open", by_issue["issue-102"]["status"])
        self.assertEqual("open", by_issue["issue-103"]["status"])

        # Outbound with resolution_state="message_sent" on issue-102 does NOT mark it answered
        sent_only = self.store.record_interaction(
            "dev-dan", platform="github", direction="outbound",
            summary="Investigating KeyError, will update soon",
            interaction_id="gh-out-102-ack", issue_id="issue-102",
            resolution_state="message_sent", occurred_at="2026-12-15T08:25:00Z",
        )
        by_issue2 = {q["issue_id"]: q for q in sent_only["entity"]["open_questions"]}
        self.assertEqual("message_sent", by_issue2["issue-102"]["status"])
        self.assertTrue(by_issue2["issue-102"]["message_sent"])

        # Explicit resolve_question moves issue-101 from answered -> resolved
        resolved = self.store.resolve_question("dev-dan", issue_id="issue-101", resolved_by="dev-dan")
        self.assertEqual(1, resolved["resolved_count"])
        by_issue3 = {q["issue_id"]: q for q in resolved["entity"]["open_questions"]}
        self.assertEqual("resolved", by_issue3["issue-101"]["status"])
        self.assertTrue(by_issue3["issue-101"]["resolved_at"])

        # 3. Concurrent updates across threads MUST NOT lose updates
        errors = []

        def worker(idx: int):
            try:
                self.store.record_interaction(
                    "concurrent-user", platform="x", direction="inbound",
                    summary=f"Concurrent note #{idx}",
                    interaction_id=f"conc-evt-{idx}",
                    occurred_at=f"2026-12-15T09:{idx:02d}:00Z",
                )
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)

        self.assertEqual([], errors)
        final_state = self.store.load()
        self.assertEqual(12, final_state["entities"]["concurrent-user"]["interaction_count"])


if __name__ == "__main__":
    unittest.main()
