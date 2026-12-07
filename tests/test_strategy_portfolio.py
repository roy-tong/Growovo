import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import strategy_intelligence as engine, strategy_portfolio as portfolios, tactics
from core.ledger import Ledger


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.context = {"portfolio_id": "demo", "goal": "learn what users can reproduce",
                        "channels": ["x"], "intent": "adoption", "quality_score": 82,
                        "incompatible_pairs": [["trust_nodes", "volume_probability"]]}

    def select(self, **kwargs):
        return engine.select_strategy(self.context, data=self.data, with_examples=False, **kwargs)["portfolio"]

    def proposal(self):
        request = self.select()["request"]
        def phase(ids, trigger):
            return dict(scope="one cohort", start_when=trigger, choices=ids, rationale="test a specific need",
                        observe="independently confirmed use", stop_if="no consent")
        return dict(basis=request["basis"], producer_id="local-reviewer", decision="plan",
                    reason="help one reader", alternative="wait", revisit_when="first verified use",
                    phases=[phase(["trust_nodes", "x-active-discussion"], "now"),
                            phase(["compound_loop"], "a real first use is confirmed")])

    def test_catalog_keeps_unranked_options_and_hard_constraints_visible(self):
        cards = self.select()["request"]["catalog"]
        self.assertEqual(len(tactics.TACTICS), sum(row["kind"] == "tactic" for row in cards.values()))
        self.assertIn("channel_access_required", cards["github-diagnosis"]["missing"])
        self.assertIn("paid_not_allowed", cards["paid_amplify"]["missing"])
        self.assertTrue(self.select()["request"]["usage"]["without_attributed_receipts"])

    def test_new_outcomes_enable_a_later_phase_only_on_new_decision(self):
        chosen = self.select(proposal=self.proposal(), persist=True)["plan"]
        self.assertIn("accepted_results_required", chosen["phases"][1]["missing_prerequisites"]["compound_loop"])
        observations = {"accepted_results": 1, "second_use": 0, "for_decision": chosen["decision_id"]}
        request = self.select(outcomes=observations)["request"]
        self.assertEqual(chosen["decision_id"], request["previous"]["decision_id"])
        proposal = self.proposal()
        proposal.update(basis=request["basis"], phases=[dict(proposal["phases"][0], choices=["compound_loop"])])
        result = self.select(outcomes=observations, proposal=proposal, persist=True)
        self.assertFalse(result["send_authorized"])
        usage = portfolios.usage(self.data)["by_strategy"]
        self.assertEqual(1, usage["trust_nodes"]["observed_as_part_of_plan"])
        self.assertEqual(1, usage["compound_loop"]["chosen_now"])
        self.assertEqual(1, usage["compound_loop"]["proposed_later"])

    def test_stale_context_illegal_phase_and_semantic_tension_are_rejected(self):
        p = self.proposal()
        self.context["goal"] = "different"
        with self.assertRaisesRegex(ValueError, "stale"):
            self.select(proposal=p)
        p = self.proposal()
        for ids in (["trust_nodes", "volume_probability"], ["compound_loop"], ["invented"]):
            p["phases"][0]["choices"] = ids
            with self.assertRaises(ValueError):
                self.select(proposal=p, persist=True)
        p["phases"][0]["choices"] = ["trust_nodes", "x-active-discussion"]
        p["tensions"] = [dict(choices=p["phases"][0]["choices"], reason="this audience requested a private review")]
        with self.assertRaisesRegex(ValueError, "incompatible"):
            self.select(proposal=p)
        self.assertEqual([], portfolios.history(self.data, "demo"))

    def test_wait_is_idempotent_and_retry_cannot_overwrite_later_revision(self):
        p = dict(self.proposal(), decision="wait", phases=[])
        self.select(proposal=p, persist=True)
        self.assertTrue(self.select(proposal=p, persist=True)["replayed"])
        self.select(proposal=self.proposal(), persist=True)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.select(proposal=p, persist=True)
        self.assertEqual(2, len(portfolios.history(self.data, "demo")))

    def test_drafts_and_ambiguous_campaigns_are_not_execution(self):
        directory = self.data / "tactics"
        directory.mkdir()
        def run(name, tactic):
            (directory / name).write_text(json.dumps({"tactic": {"id": tactic}, "campaign": "c",
                                                       "drafts": [{}], "metric_logs": []}))
        run("a.json", "koc-first")
        Ledger(self.data / "ledger.jsonl").append(channel="x", action="reply", target="demo",
                                                  result="committed", campaign="c")
        self.assertEqual(1, portfolios.usage(self.data)["by_strategy"]["koc-first"]["committed_receipts"])
        run("b.json", "x-reply-guy")
        got = portfolios.usage(self.data)
        self.assertIn("koc-first", got["without_attributed_receipts"])
        self.assertEqual("ambiguous tactic attribution", got["issues"][0]["reason"])

    def test_missing_reading_does_not_trigger_no_response_rule(self):
        decision = engine.recommend(self.context, {"actions": 45}, with_examples=False)
        self.assertNotEqual("switch_audience_or_hook", decision["adjustment"]["action"])
        self.assertIsNone(decision["adjustment"]["evidence"]["qualified_interactions"])

    def test_concrete_channel_extends_mechanism_beyond_initial_channel_tags(self):
        self.context["channels"] = ["ai-directories"]
        cards = self.select()["request"]["catalog"]
        self.assertEqual([], cards["ai-directory-submit"]["missing"])
        self.assertIn("channel_access_required", cards["x-reply-guy"]["missing"])

    def test_reviewed_experience_reaches_host_and_stale_file_cancels_save(self):
        from core import experience
        expected = {row.get("canonical_url") for row in experience.load()
                    if experience.assess_eligibility(row, purpose="strategy")["eligible"]}
        request = self.select()["request"]
        self.assertEqual(expected, {row.get("canonical_url") for row in request["reviewed_experience"]})
        def changed():
            raise ValueError("strategy inputs changed")
        with patch.object(portfolios.growth_host, "load_adapter"), patch.object(
                portfolios.growth_host, "request_decision", return_value=self.proposal()):
            with self.assertRaisesRegex(ValueError, "inputs changed"):
                self.select(adapter="local", persist=True, verify_inputs=changed)
        self.assertEqual([], portfolios.history(self.data, "demo"))

    def test_selection_receipt_and_window_review_are_distinct(self):
        from core.storage import AppendOnlyJSONL, AtomicJSONStore
        log = AppendOnlyJSONL(self.data / "state/window-dispatch/demo/decisions.jsonl")
        choice = {"job_id": "signed-1", "strategy_id": "x-reply-guy"}
        log.append({"decision": choice, "phase": "selected"})
        log.append({"decision": {"candidate_id": "item", "strategy_id": "x-active-discussion"}, "review": "PASS"})
        got = portfolios.usage(self.data)["by_strategy"]
        self.assertNotIn("x-reply-guy", got)
        self.assertEqual({"local_candidate_reviews": 1}, got["x-active-discussion"])
        for _ in range(2):
            log.append({"decision": choice, "result": {"executed": 1}})
        AtomicJSONStore(self.data / "state/cycle-jobs-state.json").save(
            {"jobs": {"signed-1": {"business_result": {"job_id": "signed-1", "execution": {"committed": 2}}}}})
        got = portfolios.usage(self.data)["by_strategy"]["x-reply-guy"]
        self.assertEqual({"dispatched_jobs": 1, "window_committed_actions": 2}, got)

    def test_window_only_accepts_current_phase_and_reloads_revised_plan(self):
        import datetime as dt
        from core import window_dispatch
        now = dt.datetime.now().astimezone()
        manifest = self.data / "window.json"
        spec = {"mode": "adaptive_window", "goal": "review synthetic candidate",
                "start": (now - dt.timedelta(minutes=1)).isoformat(), "end": (now + dt.timedelta(minutes=2)).isoformat(),
                "batches_dir": "batches", "strategy_context": self.context}
        manifest.write_text(json.dumps(spec))
        folder = self.data / "batches/candidates"
        folder.mkdir(parents=True)
        example = Path(__file__).resolve().parents[1] / "examples/reply-growth-review.json"
        (folder / "candidate.json").write_bytes(example.read_bytes())
        self.select(proposal=self.proposal(), persist=True)
        snap, _ = window_dispatch.snapshot(self.data, manifest, spec, now)
        self.assertEqual(["x-active-discussion"], snap["candidates"][0]["allowed_strategies"])
        self.select(proposal=dict(self.proposal(), decision="stop", phases=[]), persist=True)
        stopped, bindings = window_dispatch.snapshot(self.data, manifest, spec, now)
        self.assertEqual({}, bindings)
        self.assertEqual([], stopped["candidates"])
