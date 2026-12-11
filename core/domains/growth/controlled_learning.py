#!/usr/bin/env python3
"""Compatibility shim for G-04 controlled learning & strategy experiments.

- Production strategy governance & rollback live in ``core.strategy_gate``.
- Statistical review/assessment and controlled experiments live in
  ``ovo_eval.learning_analysis`` and ``ovo_eval.controlled_experiments`` and
  are resolved lazily via ``core.learning_port``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core import learning_port, strategy_gate
from core.experiments import ExperimentError
from core.ledger import Ledger
from core.strategy_gate import (
    TIER_AUTO_SAFE,
    TIER_REAPPROVE,
    TIER_SUGGEST,
    TIERS,
    _AUTO_SAFE_PARAMS,
    _QUOTA_PARAMS,
    _REAPPROVE_PARAMS,
    _SUGGEST_PARAMS,
    apply_changes,
    approve_change,
    change_sha256,
    classify_change,
    guard_extreme_failure,
    record_auto_reduce,
    rollback_changes,
    strategy_hash,
    strategy_view,
)

#: Shared exception type for experiment & strategy callers.
ControlledLearningError = ExperimentError

EXPERIMENT_FIELDS = (
    "hypothesis", "segment", "mechanism", "control_or_baseline",
    "primary_metric", "guardrail", "window", "min_sample_declared",
    "analysis_limitations", "stop_conditions",
)
PLAN_FINGERPRINT_FIELDS = EXPERIMENT_FIELDS + (
    "decision_rule", "randomized", "assignment_ref", "owner",
)
MIN_SUGGEST_SAMPLE = 3
SPIKE_RATIO = 5.0
COMPARISON_ARMS = (
    {"name": "manual_light_ops", "description": "人工轻运营（对照基线）"},
    {"name": "generic_agent", "description": "通用 Agent + 浏览器/第三方发布工具"},
    {"name": "growovo", "description": "Growovo（含全部人工审核）"},
)
FALSIFICATION_FIELDS = (
    "approved_actions", "meaningful_responses", "unique_qualified_prospects",
    "independently_observed_activations", "human_minutes",
    "total_execution_cost", "policy_incidents",
)


def _require_eval(submodule: str):
    mod = learning_port._load_ovo_eval_module(submodule)
    if mod is None:
        raise ControlledLearningError(
            f"需要安装 ovo-lab（ovo_eval.{submodule}）才能执行评测/受控实验操作"
        )
    return mod


def _call_exp(fn_name: str, *args, **kwargs):
    mod = _require_eval("controlled_experiments")
    try:
        return getattr(mod, fn_name)(*args, **kwargs)
    except mod.ControlledExperimentError as exc:
        raise ControlledLearningError(str(exc)) from exc


def review_triggers(
    rows: Sequence[Dict[str, Any]],
    *,
    min_sample: int = MIN_SUGGEST_SAMPLE,
    spike_ratio: float = SPIKE_RATIO,
) -> List[str]:
    mod = _require_eval("learning_analysis")
    return mod.review_triggers(rows, min_sample=min_sample, spike_ratio=spike_ratio)


def assess(
    *,
    sample: int,
    rows: Optional[Sequence[Dict[str, Any]]] = None,
    changes: Optional[Sequence[Dict[str, Any]]] = None,
    declared_min: Optional[int] = None,
    randomized: bool = False,
    feedback: Optional[Sequence[Dict[str, Any]]] = None,
    review_required: Optional[bool] = None,
    review_reasons: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    mod = _require_eval("learning_analysis")
    return mod.assess(
        sample=sample,
        rows=rows,
        changes=changes,
        declared_min=declared_min,
        randomized=randomized,
        feedback=feedback,
        review_required=review_required,
        review_reasons=review_reasons,
    )


def plan_sha256(exp: Dict[str, Any]) -> str:
    return _call_exp("plan_sha256", exp)


def load_experiment(data_dir, exp_id: str) -> Dict[str, Any]:
    return _call_exp("load_experiment", data_dir, exp_id)


def list_experiments(data_dir) -> List[Dict[str, Any]]:
    return _call_exp("list_experiments", data_dir)


def design_experiment(data_dir, **kwargs) -> Dict[str, Any]:
    return _call_exp("design_experiment", data_dir, **kwargs)


def approve_experiment(data_dir, exp_id: str, **kwargs) -> Dict[str, Any]:
    return _call_exp("approve_experiment", data_dir, exp_id, **kwargs)


def start_experiment(data_dir, exp_id: str, **kwargs) -> Dict[str, Any]:
    return _call_exp("start_experiment", data_dir, exp_id, **kwargs)


def record_observation(data_dir, exp_id: str, **kwargs) -> Dict[str, Any]:
    return _call_exp("record_observation", data_dir, exp_id, **kwargs)


def stop_experiment(data_dir, exp_id: str, **kwargs) -> Dict[str, Any]:
    return _call_exp("stop_experiment", data_dir, exp_id, **kwargs)


def analyze_experiment(data_dir, exp_id: str) -> Dict[str, Any]:
    return _call_exp("analyze_experiment", data_dir, exp_id)


def freeze_comparison(data_dir, exp_id: str, **kwargs) -> Dict[str, Any]:
    return _call_exp("freeze_comparison", data_dir, exp_id, **kwargs)


def _text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _belongs(campaign: str, run_id: Optional[str]) -> bool:
    if not run_id:
        return True
    campaign = _text(campaign)
    return campaign == "" or campaign == run_id or campaign.startswith(run_id + "-")


def _in_bounds(value: Any, bounds: Optional[Tuple[str, str]]) -> bool:
    if bounds is None:
        return True
    day = _text(value)[:10]
    if not day:
        return False
    start, end = bounds
    return (not start or day >= start) and (not end or day <= end)


def _growovo_outcome_reader(
    data_dir: Path,
    *,
    run_id: Optional[str] = None,
    window=None,
    bounds: Optional[Tuple[str, str]] = None,
) -> Dict[str, Any]:
    """Read Growovo's execution ledger & G-07 qualified L2/L3 outcome layers."""
    from core import outcome_layers

    approved = 0
    for rec in Ledger(data_dir / "ledger.jsonl").all():
        if _text(rec.get("result")) != "committed":
            continue
        if run_id and not _belongs(_text(rec.get("campaign")), run_id):
            continue
        if not _in_bounds(rec.get("ts"), bounds):
            continue
        approved += 1
    summary = outcome_layers.layer_summary(data_dir, run_id=run_id, window=window)
    l2 = summary.get("L2") or {}
    l3 = summary.get("L3") or {}
    meaningful = (
        int(l2.get("unique_subjects") or 0) if l2.get("state") != "UNKNOWN" else None
    )
    activations = (
        int(l3.get("activation") or 0) if l3.get("source_connected") else None
    )
    events = outcome_layers.read_product_events(
        data_dir, run_id=run_id, window=window
    )
    qualified = None
    if events:
        from core.attribution import OutcomeLedger

        ledger_view = OutcomeLedger(data_dir)
        subjects = set()
        states = outcome_layers.qualification_states(data_dir)
        for rec in events:
            if not states.get(_text(rec.get("event_id")), True):
                continue
            etype = _text(rec.get("event_type"))
            if etype in ("meaningful_conversation", "activation", "paid"):
                subject = _text(rec.get("subject_id"))
                if subject:
                    subjects.add(_text(ledger_view.canonical_subject(subject)))
        qualified = len(subjects)
    return {
        "approved_actions": approved,
        "meaningful_responses": meaningful,
        "unique_qualified_prospects": qualified,
        "independently_observed_activations": activations,
    }


def falsification_metrics(
    data_dir, *, run_id: Optional[str] = None, window=None
) -> Dict[str, Any]:
    return _call_exp(
        "falsification_metrics",
        data_dir,
        run_id=run_id,
        window=window,
        outcome_reader=_growovo_outcome_reader,
    )


def render_falsification(metrics: Dict[str, Any]) -> str:
    return _call_exp("render_falsification", metrics)


__all__ = [
    "ControlledLearningError",
    "EXPERIMENT_FIELDS",
    "PLAN_FINGERPRINT_FIELDS",
    "TIER_SUGGEST",
    "TIER_REAPPROVE",
    "TIER_AUTO_SAFE",
    "TIERS",
    "MIN_SUGGEST_SAMPLE",
    "SPIKE_RATIO",
    "COMPARISON_ARMS",
    "FALSIFICATION_FIELDS",
    "strategy_view",
    "strategy_hash",
    "change_sha256",
    "classify_change",
    "approve_change",
    "apply_changes",
    "record_auto_reduce",
    "guard_extreme_failure",
    "rollback_changes",
    "review_triggers",
    "assess",
    "plan_sha256",
    "load_experiment",
    "list_experiments",
    "design_experiment",
    "approve_experiment",
    "start_experiment",
    "record_observation",
    "stop_experiment",
    "analyze_experiment",
    "freeze_comparison",
    "falsification_metrics",
    "render_falsification",
    "strategy_gate",
]
