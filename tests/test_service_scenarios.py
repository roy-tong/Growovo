"""Comprehensive unit tests for GRW-02 Growth Service Scenarios."""
from __future__ import annotations

import argparse
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import mcp_server
from core import growth_cli
from core.domains.growth.service_scenarios import (
    EVALUATION_SCHEMA,
    RECOMMENDATION_SCHEMA,
    SCENARIOS,
    SCHEMA,
    evaluate_outcomes,
    get_scenario,
    list_scenarios,
    recommend_scenario,
)


class ServiceScenariosTest(unittest.TestCase):
    def test_six_first_class_scenarios_and_exact_primary_outcomes(self):
        rows = list_scenarios()
        self.assertEqual(6, len(rows))
        expected = {
            "developer_growth": ["first_success", "real_adoption", "repeat_usage", "star_fork_pr"],
            "community_operations": ["issue_resolved", "meaningful_reply", "community_relationship_retained"],
            "content_growth": ["qualified_reach", "qualified_visit", "target_user_conversion"],
            "b2b_sales_development": ["qualified_lead", "opportunity", "attended_meeting"],
            "lifecycle_growth": ["activation", "retention", "reactivation"],
            "distribution_intelligence": ["channel_discovered", "distribution_efficiency", "install_to_first_success"],
        }
        self.assertEqual(set(expected.keys()), set(SCENARIOS.keys()))
        for row in rows:
            sid = row["scenario_id"]
            self.assertEqual(SCHEMA, row["schema"])
            self.assertEqual(expected[sid], row["primary_outcomes"])
            self.assertIn("raw_send_count", row["anti_metrics"])
            self.assertTrue(row["display_name"])
            self.assertTrue(row["default_risk_tier"])
            self.assertGreater(row["attribution_window_days"], 0)
            self.assertTrue(row["recommended_motions"])
            self.assertTrue(row["acceptance_criteria"])

    def test_evaluate_outcomes_verdicts_and_anti_metric_guard(self):
        # PASS: developer growth meets >= 2 primary outcomes within 14d
        dev_pass = evaluate_outcomes("developer_growth", {
            "first_success": 3, "real_adoption": 2, "star_fork_pr": 5, "raw_send_count": 10,
        })
        self.assertEqual(EVALUATION_SCHEMA, dev_pass["schema"])
        self.assertEqual("PASS", dev_pass["verdict"])
        self.assertFalse(dev_pass["attribution_summary"]["anti_metric_warning"])

        # PASS_WITH_GAP: partial progress (only 1 primary outcome hit)
        dev_gap = evaluate_outcomes("developer_growth", {"first_success": 1, "real_adoption": 0})
        self.assertEqual("PASS_WITH_GAP", dev_gap["verdict"])

        # PASS_WITH_GAP: window exceeded despite meeting counts
        dev_late = evaluate_outcomes("developer_growth", {
            "first_success": 2, "real_adoption": 2, "attribution_window_days": 30,
        })
        self.assertEqual("PASS_WITH_GAP", dev_late["verdict"])
        self.assertFalse(dev_late["attribution_summary"]["window_within_bound"])

        # FAIL: 73 raw sends with zero primary outcomes
        b2b_fail = evaluate_outcomes("b2b_sales_development", {
            "qualified_lead": 0, "opportunity": 0, "attended_meeting": 0, "raw_send_count": 73,
        })
        self.assertEqual("FAIL", b2b_fail["verdict"])
        self.assertTrue(b2b_fail["attribution_summary"]["anti_metric_warning"])

        # UNPROVEN: only anti-metrics reported, no primary outcomes measured
        unproven = evaluate_outcomes("content_growth", {"raw_send_count": 50, "raw_post_count": 20})
        self.assertEqual("UNPROVEN", unproven["verdict"])
        self.assertTrue(unproven["attribution_summary"]["anti_metric_warning"])

        with self.assertRaises(ValueError):
            get_scenario("unknown_scenario")

    def test_recommend_scenario_deterministic_across_all_six_scenarios(self):
        cases = [
            ("Grow GitHub stars, forks, PRs and first developer adoption", "open_source", "developer_growth"),
            ("开源项目获取开发者首用、Star 和 PR", "cli", "developer_growth"),
            ("Triage GitHub issues, reply to Discord community support questions", "community", "community_operations"),
            ("Grow organic reach and qualified visits from technical articles and X threads", "content", "content_growth"),
            ("Build B2B enterprise sales pipeline and book attended meetings", "b2b_saas", "b2b_sales_development"),
            ("Reduce churn, improve cohort retention and reactivate dormant users", "saas", "lifecycle_growth"),
            ("Audit SEO/GEO discoverability and benchmark agent install_to_first_success", "mcp", "distribution_intelligence"),
        ]
        for goal_text, ptype, expected_primary in cases:
            rec = recommend_scenario(goal_text, product_type=ptype)
            self.assertEqual(RECOMMENDATION_SCHEMA, rec["schema"])
            self.assertEqual(expected_primary, rec["primary_scenario"]["scenario_id"], f"goal={goal_text}")
            self.assertTrue(len(rec["secondary_scenarios"]) >= 1)
            # Determinism check
            self.assertEqual(rec, recommend_scenario(goal_text, product_type=ptype))

        with self.assertRaises(ValueError):
            recommend_scenario("", product_type="")

    def test_cli_and_mcp_scenario_dispatch_keep_10_task_tools(self):
        parser = argparse.ArgumentParser()
        growth_cli.register(parser)
        with tempfile.TemporaryDirectory() as tmp:
            # CLI list
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = growth_cli.handle(parser.parse_args(["scenario", "list"]), tmp)
            self.assertEqual(0, code)
            self.assertEqual(6, json.loads(buf.getvalue())["count"])

            # CLI evaluate with JSON string
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = growth_cli.handle(parser.parse_args([
                    "scenario", "evaluate", "community_operations",
                    "--metrics", json.dumps({"issue_resolved": 2, "meaningful_reply": 4}),
                ]), tmp)
            self.assertEqual(0, code)
            self.assertEqual("PASS", json.loads(buf.getvalue())["verdict"])

            # MCP dispatch
            self.assertEqual(10, len(mcp_server.TASK_TOOL_NAMES))
            with mock.patch.object(mcp_server, "DATA", tmp):
                r_show = mcp_server.handle({
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "mkt_growth", "arguments": {
                        "action": "scenario", "scenario_action": "show", "scenario_id": "developer_growth",
                    }},
                })
                r_rec = mcp_server.handle({
                    "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "mkt_growth", "arguments": {
                        "action": "scenario-recommend", "goal": "book enterprise B2B sales meetings",
                        "product_type": "b2b_saas",
                    }},
                })
                r_eval = mcp_server.handle({
                    "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "mkt_growth", "arguments": {
                        "action": "scenario", "scenario_action": "evaluate",
                        "scenario_id": "lifecycle_growth",
                        "metrics": {"activation": 3, "retention": 2},
                    }},
                })
            self.assertEqual("developer_growth", json.loads(r_show["result"]["content"][0]["text"])["scenario_id"])
            self.assertEqual("b2b_sales_development", json.loads(r_rec["result"]["content"][0]["text"])["primary_scenario"]["scenario_id"])
            self.assertEqual("PASS", json.loads(r_eval["result"]["content"][0]["text"])["verdict"])

    def test_readme_preserves_hero_slogans_and_lists_six_scenarios(self):
        repo = Path(__file__).resolve().parents[1]
        zh = (repo / "README.md").read_text(encoding="utf-8")
        en = (repo / "README.en.md").read_text(encoding="utf-8")
        self.assertIn("找到真正的用户，推动产品增长", zh)
        self.assertIn("Find users. Grow adoption.", zh)
        self.assertIn("Find users. Grow adoption.", en)
        for name in ("Developer Growth", "Community Operations", "Content Growth",
                     "B2B Sales Development", "Lifecycle Growth", "Distribution Intelligence"):
            self.assertIn(name, zh)
            self.assertIn(name, en)


if __name__ == "__main__":
    unittest.main()
