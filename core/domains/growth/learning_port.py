#!/usr/bin/env python3
"""Production port isolating Growovo from ``ovo_eval`` evaluation modules.

Never imports ``ovo_eval`` at module import time. When ``run_learning_analysis``
or ``assess_proposal`` is called, resolves an injected analyzer or lazily loads
``ovo_eval.learning_analysis`` (installed wheel -> ``OVO_LAB_HOME`` -> sibling
``ovo-lab``). If ``ovo_eval`` is absent (e.g. standalone wheel install), returns
a deterministic conservative hold (``analysis_mode="eval_unavailable"``) instead
of crashing.
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Protocol, Sequence

from core import learning_ledger

MIN_SAMPLE = learning_ledger.MIN_SAMPLE


class LearningAnalyzerPort(Protocol):
    def analyze_buckets(
        self,
        rows: Sequence[Dict[str, Any]],
        content_index: Optional[Dict[str, Any]] = None,
        *,
        business: Optional[Dict[str, Any]] = None,
        run_id: str = "",
        min_sample: int = MIN_SAMPLE,
    ) -> Dict[str, Any]: ...

    def assess(
        self,
        *,
        sample: int,
        rows: Optional[Sequence[Dict[str, Any]]] = None,
        changes: Optional[Sequence[Dict[str, Any]]] = None,
        declared_min: Optional[int] = None,
        randomized: bool = False,
        feedback: Optional[Sequence[Dict[str, Any]]] = None,
        review_required: Optional[bool] = None,
        review_reasons: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]: ...

    def render_learning(self, payload: Dict[str, Any]) -> str: ...


def _load_ovo_eval_module(submodule: str):
    """Lazily locate and import ``ovo_eval.<submodule>``; returns None if absent."""
    full_name = f"ovo_eval.{submodule}"
    try:
        return importlib.import_module(full_name)
    except ImportError:
        pass
    candidates = []
    env = os.environ.get("OVO_LAB_HOME") or os.environ.get("OVO_ACCEPTANCE_HOME")
    if env:
        candidates.append(Path(env).expanduser())
    for parent in Path(__file__).resolve().parents:
        candidates.append(parent / "ovo-lab")
    for root in candidates:
        if (root / "ovo_eval" / f"{submodule}.py").is_file():
            text = str(root)
            if text not in sys.path:
                sys.path.insert(0, text)
            try:
                return importlib.import_module(full_name)
            except ImportError:
                return None
    return None


def resolve_analyzer(
    analyzer: Optional[LearningAnalyzerPort] = None,
) -> Optional[LearningAnalyzerPort]:
    """Return an explicitly injected analyzer or lazily load ``ovo_eval.learning_analysis``."""
    if analyzer is not None:
        return analyzer
    return _load_ovo_eval_module("learning_analysis")


def run_learning_analysis(
    data_dir,
    run_id: str,
    run_data: Dict[str, Any],
    *,
    analyzer: Optional[LearningAnalyzerPort] = None,
    min_sample: int = MIN_SAMPLE,
) -> Dict[str, Any]:
    """Export pure-dict snapshot and delegate bucket analysis to the analyzer port."""
    snap = learning_ledger.snapshot_for_eval(data_dir, run_id, run_data)
    mod = resolve_analyzer(analyzer)
    if mod is not None:
        return mod.analyze_buckets(
            snap["metric_rows"],
            snap["content_index"],
            business=snap["business_summary"],
            run_id=run_id,
            min_sample=min_sample,
        )
    return {
        "sample": len(snap["metric_rows"]),
        "buckets": {},
        "changes": [],
        "recommendation": "评测层未安装（eval_unavailable）：保持当前策略，等待离线评测分析",
        "min_sample": min_sample,
        "analysis_mode": "eval_unavailable",
        "exploration_only": True,
        "review_required": False,
        "review_reasons": [],
        "limitations": [
            "ovo_eval 未安装：生产运行时保持当前策略，不做自动参数调整"
        ],
        "business": snap["business_summary"],
    }


def assess_proposal(
    proposal: Dict[str, Any],
    *,
    rows: Optional[Sequence[Dict[str, Any]]] = None,
    declared_min: Optional[int] = None,
    randomized: bool = False,
    feedback: Optional[Sequence[Dict[str, Any]]] = None,
    analyzer: Optional[LearningAnalyzerPort] = None,
) -> Dict[str, Any]:
    """Assess a learning proposal via the analyzer port; conservative hold if unavailable."""
    proposal = proposal if isinstance(proposal, dict) else {}
    sample = int(proposal.get("sample") or 0)
    effective_min = (
        declared_min
        if declared_min is not None
        else proposal.get("min_sample_declared")
    )
    mod = resolve_analyzer(analyzer)
    if mod is not None:
        return mod.assess(
            sample=sample,
            rows=rows,
            changes=proposal.get("changes") or [],
            declared_min=effective_min,
            randomized=randomized,
            feedback=feedback,
            review_required=proposal.get("review_required"),
            review_reasons=proposal.get("review_reasons"),
        )
    return {
        "analysis_mode": "eval_unavailable",
        "sample": sample,
        "declared_min": int(effective_min) if effective_min else None,
        "randomized": bool(randomized),
        "can_optimize": False,
        "can_claim_winner": False,
        "can_claim_causality": False,
        "review_required": bool(proposal.get("review_required")),
        "review_reasons": list(proposal.get("review_reasons") or []),
        "suggest_stop": False,
        "must_not": [],
        "auto_changes": [],
        "limitations": ["ovo_eval 未安装：生产运行时保守保持当前策略"],
        "next_action": "评测层未安装（eval_unavailable）：保持当前策略，不自动优化",
        "wording": "评测层未安装：保守保持当前策略，不能宣称任何策略胜出",
    }


def render_learning(
    payload: Dict[str, Any],
    *,
    analyzer: Optional[LearningAnalyzerPort] = None,
) -> str:
    """Render a learning payload via the analyzer port, with a safe standalone fallback."""
    mod = resolve_analyzer(analyzer)
    if mod is not None:
        return mod.render_learning(payload)
    lines = [
        "# 内容学习（样本驱动，非因果）",
        "",
        f"样本：{payload.get('sample', 0)} 条帖子｜"
        f"最小分组样本 {payload.get('min_sample', MIN_SAMPLE)}",
        "",
        f"建议：{payload.get('recommendation', '')}",
        f"口径：{payload.get('analysis_mode', 'eval_unavailable')}"
        "（相关不等于因果，不宣称策略胜出）",
        "",
        "边界：公开指标是相关不是因果；评测层未安装时保守保持当前策略。",
        "",
    ]
    return "\n".join(lines)
