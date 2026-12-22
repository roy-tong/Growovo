"""Structural architecture invariants for Growovo.

Prevents regressions of declaration-vs-implementation drift, silent wrong-action
dispatch, and duplicated ledger/action enums without a Single Source of Truth.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from channels import REGISTRY
from core import action_gateway, action_runner
from core.domains.business import operations_log
from core.domains.campaigns import engagement_cycle, run_detail, supply_pool, workflows
from core.domains.growth import scorecard
from core.domains.infra import ledger
from core.domains.misc import result, transports


class GrowovoArchitectureInvariantsTest(unittest.TestCase):
    def test_every_registry_action_has_transport_capability(self):
        all_actions = set()
        for entry in REGISTRY.values():
            all_actions.update(entry.get("actions") or ())
        missing = all_actions - set(transports.ACTION_CAPABILITY)
        self.assertEqual(set(), missing, f"Actions declared in channels.REGISTRY missing from ACTION_CAPABILITY: {missing}")

        for action in ("quote", "article"):
            sel = transports.selection("x", action)
            self.assertEqual("browser-attach", (sel.get("selected") or {}).get("adapter_id"),
                             f"x/{action} should resolve to browser-attach, got {sel}")

    def test_x_browser_attach_actions_single_source_of_truth(self):
        expected = {a for ch, a in action_runner._BROWSER_WRITE_ACTIONS if ch == "x"}
        self.assertEqual(expected, set(action_gateway._X_BROWSER_ATTACH_ACTIONS))
        self.assertIn("engage", action_gateway._X_BROWSER_ATTACH_ACTIONS)
        self.assertIn("quote", action_gateway._X_BROWSER_ATTACH_ACTIONS)
        self.assertIn("article", action_gateway._X_BROWSER_ATTACH_ACTIONS)

    def test_x_stats_is_read_only_and_rejected_by_run_action(self):
        self.assertIn("stats", action_runner.READ_ACTIONS)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(action_runner.ActionError):
                action_runner._dispatch_action_inner(
                    channel="x", action="stats", data_dir=Path(td), go=False
                )

    def test_unsupported_channel_actions_never_silently_fallback_to_wrong_adapter(self):
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            for channel, bad_action in (
                ("reddit", "message"),
                ("linkedin", "publish"),
                ("linkedin", "reply"),
            ):
                with self.subTest(channel=channel, action=bad_action):
                    with self.assertRaises(action_runner.ActionError) as ctx:
                        action_runner._dispatch_action_inner(
                            channel=channel,
                            action=bad_action,
                            data_dir=data_dir,
                            go=False,
                            target="https://example.com/u/demo",
                            text="hello",
                        )
                    self.assertIn("不支持", str(ctx.exception))

    def test_ledger_no_retry_and_target_blocked_ssot_parity(self):
        target_blocked = set(ledger.TARGET_BLOCKED)
        self.assertTrue(target_blocked <= set(ledger.NO_RETRY_CODES))
        self.assertTrue(target_blocked <= set(result.BAD))
        self.assertTrue(target_blocked <= set(scorecard.FAILED))
        self.assertTrue(set(ledger.NO_RETRY_CODES) <= set(supply_pool.TOUCHED_RESULTS))
        self.assertEqual(set(ledger.NO_RETRY_CODES), set(run_detail.NO_RETRY_RESULTS))
        self.assertTrue(set(ledger.NO_RETRY_CODES) <= set(workflows.RESULT_STOP))

        # Behavioral check: target_rejected must NOT be bucketed as unknown or other.
        proj = result.platform_layer([
            {"result": "target_rejected"},
            {"result": "unavailable_or_unrenderable"},
        ])
        self.assertEqual(2, proj["failed"])
        self.assertEqual(0, proj["unknown"])
        self.assertEqual("failed", scorecard._bucket("target_rejected"))
        self.assertEqual("failed", scorecard._bucket("unavailable_or_unrenderable"))

    def test_content_bearing_write_actions_ssot_parity(self):
        self.assertEqual(
            set(operations_log.CONTENT_BEARING_WRITE_ACTIONS),
            set(engagement_cycle.TEXT_REQUIRED_ACTIONS),
        )
        self.assertTrue({"publish", "reply", "message", "quote", "article"} <= set(operations_log.CONTENT_BEARING_WRITE_ACTIONS))

    def test_every_platform_strategy_detector_is_referenced_by_a_live_gate(self):
        from core.domains.campaigns import content_ops
        from core.domains.channels import platform_strategy

        used = set()
        for card in platform_strategy.STRATEGY.values():
            for gate in card.get("gates") or ():
                if gate.get("detector"):
                    used.add(gate["detector"])
        unused = set(platform_strategy.DETECTORS) - used
        self.assertEqual(set(), unused, f"Dead/unreferenced platform_strategy.DETECTORS: {unused}")
        self.assertEqual(set(platform_strategy.DETECTORS), set(content_ops.DETECTOR_IMPL))

    def test_mcp_tool_enums_match_content_channels_and_action_capabilities(self):
        import mcp_server
        from core.domains.campaigns import content_ops

        tools = {t["name"]: t for t in mcp_server.TOOLS}
        content_ch = tools["mkt_content"]["inputSchema"]["properties"]["channel"]["enum"]
        self.assertEqual(set(content_ops.CHANNELS.keys()), set(content_ch))
        action_props = tools["mkt_action"]["inputSchema"]["properties"]
        self.assertIn("discord", action_props["channel"]["enum"])
        self.assertTrue({"quote", "article"} <= set(action_props["action"]["enum"]))


if __name__ == "__main__":
    unittest.main()
