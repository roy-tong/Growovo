from __future__ import annotations

import sys
from pathlib import Path
from unittest import TestCase

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core import strategy_intelligence
from core.domains.misc import strategy_portfolio as sp


class StrategySearchPilotTest(TestCase):
    def test_compact_search_supports_host_query_expansion_and_full_catalog(self) -> None:
        context = {"goal": "acquire early users", "channels": ["X", "Reddit"], "risk_max": "white", "paid_allowed": False}
        mechs = strategy_intelligence.mechanism_cards() if hasattr(strategy_intelligence, "mechanism_cards") else []
        if not mechs:
            from core import tactics
            mechs = [{"id": m, "principle": m, "missing_inputs": [], "ask": "", "evidence_refs": []}
                     for m in {t["mechanism"] for t in tactics.TACTICS.values()}]
        res = sp.search(
            "隔壁把月费翻了一倍，老买家都在找便宜替代品",
            context,
            mechs,
            expanded_queries=["竞品涨价", "迁移"],
            limit=6,
        )
        self.assertEqual(res["mode"], "compact_search")
        self.assertTrue(res["full_catalog_available"])
        self.assertLessEqual(len(res["candidates"]), 6)
        self.assertGreater(len(res["candidates"]), 0)
        full = sp.search("", context, mechs, full_catalog=True)
        self.assertEqual(full["mode"], "full_catalog")
        self.assertGreater(full["total"], len(res["candidates"]))

    def test_bounded_experiment_unlocks_soft_missing_but_blocks_hard_reasons(self) -> None:
        from core import tactics
        context = {"goal": "test", "channels": ["X"], "risk_max": "white", "paid_allowed": False}
        mechs = [
            {
                "id": m,
                "principle": m,
                "missing_inputs": ["historical_baseline"] if idx == 0 else [],
                "ask": "baseline?",
                "evidence_refs": ["ref:1"],
            }
            for idx, m in enumerate(sorted({t["mechanism"] for t in tactics.TACTICS.values()}))
        ]
        target_mech = mechs[0]["id"]
        req = sp.prepare(context, mechs)
        base_phase = {
            "scope": "small pilot",
            "start_when": "now",
            "choices": [target_mech],
            "rationale": "bounded probe",
            "observe": "reply rate",
            "stop_if": "0 replies after 10 posts",
        }
        proposal = {
            "producer_id": "host",
            "basis": req["basis"],
            "decision": "plan",
            "reason": "test",
            "alternative": "wait",
            "revisit_when": "after 7 days",
            "phases": [base_phase],
        }
        # Default mode still rejects missing prerequisites
        with self.assertRaises(ValueError):
            sp.validate(req, proposal)
        # Explicit bounded_experiment mode succeeds and records soft_missing + stop_if
        proposal["phases"] = [dict(base_phase, mode="bounded_experiment")]
        validated = sp.validate(req, proposal)
        self.assertEqual(len(validated["phases"][0]["bounded_experiments"]), 1)
        self.assertEqual(validated["phases"][0]["bounded_experiments"][0]["soft_missing"], ["historical_baseline"])
        # Hard block (paid_not_allowed) is STILL rejected even in bounded_experiment mode
        paid_ids = [cid for cid, meta in req["catalog"].items() if "paid_not_allowed" in (meta.get("missing") or [])]
        if paid_ids:
            proposal["phases"] = [dict(base_phase, choices=[paid_ids[0]], mode="bounded_experiment")]
            with self.assertRaises(ValueError):
                sp.validate(req, proposal)
