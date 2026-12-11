"""Unit tests for T2-4 learning decoupling: ledger, strategy_gate, learning_port, and zero-eval-coupling."""
from __future__ import annotations

import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import learning_ledger, learning_port, strategy_gate

GROW_V2_PATH = (
    Path(__file__).resolve().parents[1]
    / "core"
    / "domains"
    / "growth"
    / "grow_v2.py"
)


class ZeroEvalCouplingTests(unittest.TestCase):
    def test_grow_v2_has_zero_imports_of_eval_or_legacy_learning(self):
        tree = ast.parse(GROW_V2_PATH.read_text(encoding="utf-8"))
        forbidden = {"grow_learning", "controlled_learning", "ovo_eval"}
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = set(alias.name.split("."))
                    if parts & forbidden:
                        found.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if set(mod.split(".")) & forbidden:
                    found.append(mod)
                for alias in node.names:
                    if alias.name in forbidden:
                        found.append(f"{mod}.{alias.name}")
        self.assertEqual([], found)

    def test_learning_port_does_not_import_ovo_eval_at_module_top_level(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "core"
            / "domains"
            / "growth"
            / "learning_port.py"
        )
        tree = ast.parse(path.read_text(encoding="utf-8"))
        top_imports = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_imports.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_imports.append(node.module)
        self.assertFalse(any("ovo_eval" in name for name in top_imports))


class LearningLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_emit_and_load_learning_events(self):
        ev = learning_ledger.emit_learning_event(
            self.dir, "g1", "learn", {"sample": 4}, on="2026-11-10"
        )
        self.assertEqual("learn", ev["event_type"])
        events = learning_ledger.load_learning_events(self.dir, "g1")
        self.assertEqual(1, len(events))
        self.assertEqual(4, events[0]["payload"]["sample"])

    def test_snapshot_for_eval_returns_pure_dict(self):
        learning_ledger.append_metrics(
            self.dir,
            "g1",
            [{"target": "tweet:https://x.com/a/status/1", "views": 120, "replies": 4}],
        )
        snap = learning_ledger.snapshot_for_eval(
            self.dir,
            "g1",
            {"content_index": {"tweet:https://x.com/a/status/1": {"formula": "reply.a"}}},
        )
        self.assertEqual("g1", snap["run_id"])
        self.assertEqual(1, len(snap["metric_rows"]))
        self.assertIn("https://x.com/a/status/1", snap["content_index"])
        self.assertIn("business_summary", snap)
        json.dumps(snap)  # Pure JSON-serializable dict

    def test_read_post_metrics_webbridge_path_uses_parse_post_metrics(self):
        fake_rows = [
            {
                "url": "https://x.com/me/status/99",
                "text": "hello · 320 views",
                "labels": ["4 replies", "11 likes"],
            }
        ]
        with patch("core.x_read_bridge.legacy_enabled", return_value=False), \
                patch("core.x_read_bridge.open_x", return_value=("att", "tab")), \
                patch("core.x_read_bridge.navigate"), \
                patch("core.x_read_bridge.assert_ready"), \
                patch("core.x_read_bridge.read_articles", return_value=fake_rows):
            res = learning_ledger.read_post_metrics(
                "https://x.com/me/status/99", data_dir=self.dir
            )
        self.assertEqual(320, res["views"])
        self.assertEqual(4, res["replies"])
        self.assertEqual(11, res["likes"])


class StrategyGateTests(unittest.TestCase):
    def test_evaluate_proposal_readiness_honors_precomputed_and_fallback(self):
        pre = strategy_gate.evaluate_proposal_readiness(
            {"sample": 1, "assessment": {"can_optimize": False, "analysis_mode": "custom"}}
        )
        self.assertEqual("custom", pre["analysis_mode"])
        self.assertFalse(pre["can_optimize"])

        thin = strategy_gate.evaluate_proposal_readiness({"sample": 2})
        self.assertEqual("insufficient", thin["analysis_mode"])
        self.assertFalse(thin["can_optimize"])

        rev = strategy_gate.evaluate_proposal_readiness(
            {"sample": 5, "review_required": True, "review_reasons": ["爆量"]}
        )
        self.assertFalse(rev["can_optimize"])
        self.assertIn("爆量", rev["next_action"])

        ok = strategy_gate.evaluate_proposal_readiness({"sample": 5})
        self.assertEqual("exploration", ok["analysis_mode"])
        self.assertTrue(ok["can_optimize"])


class LearningPortTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_graceful_fallback_when_ovo_eval_absent(self):
        with patch.object(learning_port, "_load_ovo_eval_module", return_value=None):
            analysis = learning_port.run_learning_analysis(self.dir, "g1", {})
            self.assertEqual("eval_unavailable", analysis["analysis_mode"])
            self.assertEqual([], analysis["changes"])

            assessment = learning_port.assess_proposal({"sample": 10, "changes": [{"param": "target.audience"}]})
            self.assertEqual("eval_unavailable", assessment["analysis_mode"])
            self.assertFalse(assessment["can_optimize"])

            rendered = learning_port.render_learning(analysis)
            self.assertIn("内容学习", rendered)
            self.assertIn("边界", rendered)

    def test_injected_analyzer_is_used(self):
        class StubAnalyzer:
            def analyze_buckets(self, rows, content_index=None, *, business=None, run_id="", min_sample=3):
                return {"sample": len(rows), "changes": [], "analysis_mode": "stub", "run_id": run_id}

            def assess(self, *, sample, **kwargs):
                return {"analysis_mode": "stub", "sample": sample, "can_optimize": False, "next_action": "hold"}

            def render_learning(self, payload):
                return "stub-rendered"

        stub = StubAnalyzer()
        res = learning_port.run_learning_analysis(self.dir, "g1", {}, analyzer=stub)
        self.assertEqual("stub", res["analysis_mode"])
        ass = learning_port.assess_proposal({"sample": 5}, analyzer=stub)
        self.assertEqual("stub", ass["analysis_mode"])
        self.assertEqual("stub-rendered", learning_port.render_learning(res, analyzer=stub))


if __name__ == "__main__":
    unittest.main()
