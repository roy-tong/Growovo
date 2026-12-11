#!/usr/bin/env python3
"""Compatibility shim for daily post-metrics & learning analysis.

Production metric I/O and artifact persistence live in ``core.learning_ledger``;
bucket analysis and rendering are delegated through ``core.learning_port`` to
``ovo_eval.learning_analysis``.
"""
from __future__ import annotations

from typing import Any, Dict

from core import learning_ledger, learning_port
from core.learning_ledger import (
    MIN_SAMPLE,
    NUM_RE,
    VIEW_RE,
    LearningError,
    _index_key,
    _number,
    _read_post_metrics_cdp,
    _resolve_post_url_cdp,
    append_metrics,
    collect,
    latest_metrics,
    latest_proposal,
    load_metrics,
    match_own_article,
    parse_post_metrics,
    read_post_metrics,
    resolve_post_url,
    write_learning,
)


def analyze(data_dir, run_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Export pure-dict snapshot and delegate bucket analysis to ``ovo_eval``."""
    return learning_port.run_learning_analysis(
        data_dir, run_id, data, min_sample=MIN_SAMPLE
    )


def render(payload: Dict[str, Any]) -> str:
    """Delegate markdown rendering to ``ovo_eval.learning_analysis``."""
    return learning_port.render_learning(payload)


__all__ = [
    "MIN_SAMPLE",
    "NUM_RE",
    "VIEW_RE",
    "LearningError",
    "parse_post_metrics",
    "read_post_metrics",
    "match_own_article",
    "resolve_post_url",
    "load_metrics",
    "append_metrics",
    "collect",
    "latest_metrics",
    "write_learning",
    "latest_proposal",
    "analyze",
    "render",
    "learning_ledger",
]
