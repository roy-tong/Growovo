"""Read-only feasibility receipts for large scheduled jobs.

AGENTS.md hard rule: a scheduled job with at least 5 waves or 100 external
actions must pass `mkt cycle feasibility` before `jobs-approve`; an INFEASIBLE
plan cannot be signed. This module estimates from the effective policy and the
queue sizes only. It never approves, executes or sends anything.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from . import policy_source, scheduled_scope
from .cycle_scheduler import _load_config
from .engagement_cycle import load_queue

SCHEMA = "growovo.cycle-feasibility/1"
LARGE_WAVES = 5
LARGE_ACTIONS = 100


class FeasibilityError(ValueError):
    def __init__(self, message: str, receipt: Dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.receipt = receipt or {}


def _sha(path) -> str:
    return "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


def job_size(config) -> Dict[str, Any]:
    """Count wave jobs and queued actions; unreadable queues stay explicit."""
    settings = _load_config(config)
    waves = [job for job in settings["jobs"] if job.get("kind") == "wave"]
    actions = 0
    errors: List[Dict[str, str]] = []
    for job in waves:
        if not job.get("queue"):
            errors.append({"job_id": str(job.get("id") or ""),
                           "reason": "scheduled_queue_required"})
            continue
        try:
            actions += len(load_queue(scheduled_scope._queue(config, job)))
        except Exception as exc:  # noqa: BLE001 队列不可读不能静默算 0
            errors.append({"job_id": str(job.get("id") or ""), "reason": str(exc)})
    return {"waves": len(waves), "actions": actions,
            "large": len(waves) >= LARGE_WAVES or actions >= LARGE_ACTIONS,
            "queue_errors": errors}


def receipt_path(data_dir, config) -> Path:
    digest = hashlib.sha256(Path(config).read_bytes()).hexdigest()[:16]
    return Path(data_dir) / "state" / "feasibility" / f"{digest}.json"


def evaluate(data_dir, config) -> Dict[str, Any]:
    """Compute per-wave feasibility and persist a reviewable receipt."""
    data = Path(data_dir)
    settings = _load_config(config)
    waves = [job for job in settings["jobs"] if job.get("kind") == "wave"]
    if not waves:
        raise FeasibilityError("作业配置没有 wave 作业，无法做计划可行性检查")
    jobs: List[Dict[str, Any]] = []
    feasible = True
    for job in waves:
        policy = scheduled_scope.effective_policy(data, job)
        report = policy_source.feasibility(policy)
        if not report["feasible"]:
            feasible = False
        jobs.append({
            "job_id": str(job.get("id") or ""),
            "feasible": report["feasible"],
            "window_hours": report["window_hours"],
            "gaps": report["gaps"],
            "policy_sha256": policy_source.canonical_sha256(policy),
        })
    size = job_size(config)
    determinate = not size["queue_errors"]
    if not determinate:
        feasible = False
    receipt = {
        "schema": SCHEMA,
        "status": "INDETERMINATE" if not determinate else ("FEASIBLE" if feasible else "INFEASIBLE"),
        "feasible": feasible,
        "determinate": determinate,
        "config": str(Path(config).resolve()),
        "config_sha256": _sha(config),
        "waves": size["waves"],
        "actions": size["actions"],
        "large": size["large"],
        "queue_errors": size["queue_errors"],
        "jobs": jobs,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "boundary": "只读配置级估算；不替代授权、供给、平台风控与真实执行回执",
    }
    path = receipt_path(data, config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return receipt, path


def require_feasible(data_dir, config) -> Dict[str, Any]:
    """Gate large jobs on feasibility; unreadable queues fail closed at any size."""
    size = job_size(config)
    if size["queue_errors"]:
        receipt, _ = evaluate(data_dir, config)
        raise FeasibilityError("INDETERMINATE: %d 个队列缺失或不可读" %
                               len(size["queue_errors"]), receipt)
    if not size["large"]:
        return {"schema": SCHEMA, "status": "NOT_REQUIRED",
                "large": False, **size}
    receipt, _ = evaluate(data_dir, config)
    if not receipt["feasible"]:
        gaps = sum(len(job["gaps"]) for job in receipt["jobs"])
        raise FeasibilityError("INFEASIBLE: %d 个目标缺口" % gaps, receipt)
    return receipt
