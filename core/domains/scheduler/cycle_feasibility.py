"""Read-only feasibility receipts for large scheduled jobs.

AGENTS.md hard rule: a scheduled job with at least 5 waves or 100 external
actions must pass `mkt cycle feasibility` before `jobs-approve`; an INFEASIBLE
plan cannot be signed. This module separates policy self-consistency, chronological
actual-queue capacity and assumption-bound business targets. Projections never
reserve quota, append ledger rows, approve, execute or send anything.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from core import policy_lint, policy_source, scheduled_scope
from core.cycle_scheduler import _load_config
from core.engagement_cycle import load_queue, night_start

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
    """Project actual queues read-only; keep policy and business targets separate."""
    data = Path(data_dir)
    settings = _load_config(config)
    waves = [job for job in settings["jobs"] if job.get("kind") == "wave"]
    if not waves:
        raise FeasibilityError("作业配置没有 wave 作业，无法做计划可行性检查")
    size = job_size(config)
    jobs: List[Dict[str, Any]] = []
    errors = list(size["queue_errors"])
    preview = None
    try:
        for job in waves:
            policy = scheduled_scope.effective_policy(data, job)
            report = policy_source.feasibility(policy)
            facts = policy_source.self_check(policy)
            jobs.append({
                "job_id": str(job.get("id") or ""),
                "feasible": report["feasible"] and not facts,
                "window_hours": report["window_hours"],
                "gaps": report["gaps"], "facts": facts,
                "policy_sha256": policy_source.canonical_sha256(policy),
            })
        if not errors:
            preview = scheduled_scope.approve(data, config, preview=True)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        errors.append({"job_id": "", "reason": str(exc)})

    projected = {row["job_id"]: row for row in (preview or {}).get("projection", [])}
    capacity_reasons = {"wave_budget", "hour_quota_exhausted", "night_quota_exhausted",
                        "daily_quota_exhausted", "safety_cap_exhausted", "wave_cap"}
    queue_jobs = []
    business_gaps = []
    business_windows = {}
    actual_keys = {item["channel"] + "/" + item["action"]
                   for row in projected.values()
                   for item in (row.get("scheduled") or []) + (row.get("skipped") or [])}
    for job, policy_job in zip(waves, jobs):
        job_id = policy_job["job_id"]
        row = projected.get(job_id, {})
        blockers = (row.get("capacity") or {}).get("blockers") or {}
        shortfalls = {reason: count for reason, count in blockers.items()
                      if reason in capacity_reasons and count}
        skipped = row.get("skipped") or []
        skip_counts = {}
        for item in skipped:
            reason = str(item.get("reason") or "")
            skip_counts[reason] = skip_counts.get(reason, 0) + 1
        non_capacity = {reason: count for reason, count in skip_counts.items()
                        if reason and reason not in capacity_reasons
                        and reason not in ("reserved_by_earlier_job", "wave_target_met",
                                           "already_done", "duplicate_in_queue",
                                           "actor_cap", "wave_cap")}
        scheduled = len(row.get("scheduled") or [])
        queued = int(row.get("queued") or 0)
        executable = scheduled > 0 if queued else True
        queue_jobs.append({"job_id": job_id, "queued": queued,
                           "scheduled": scheduled,
                           "shortfalls": shortfalls,
                           "non_capacity_skips": non_capacity,
                           "executable": executable,
                           "feasible": not shortfalls and not errors})
        try:
            ovo = job.get("ovo") or {}
            if not isinstance(ovo, dict):
                raise ValueError("invalid_scheduled_targets")
            explicit = ovo.get("business_targets") or job.get("business_targets") or job.get("targets") or {}
            if (not isinstance(explicit, dict) or any(
                    type(value) is not int or value < 0 for value in explicit.values())):
                raise ValueError("invalid_scheduled_targets")
        except (TypeError, ValueError, AttributeError) as exc:
            errors.append({"job_id": job_id, "reason": str(exc)})
            explicit = {}
        eligible = (row.get("capacity") or {}).get("eligible") or {}
        for key, target in explicit.items():
            gap = max(0, target - int(eligible.get(key, 0)))
            if gap:
                business_gaps.append({"job_id": job_id, "key": key,
                                      "target": target, "gap": gap, "source": "job"})
        policy = scheduled_scope.effective_policy(data, job)
        report = policy_source.feasibility(policy)
        when = datetime.fromisoformat(str(job["at"]).replace("Z", "+00:00"))
        window = night_start(when, policy)
        window_id = window.isoformat() if window else "unwindowed:" + job_id
        group_key = (policy_job["policy_sha256"], window_id)
        group = business_windows.setdefault(group_key, {"targets": {}, "scheduled": {}})
        for key, action in (report.get("actions") or {}).items():
            if key in actual_keys:
                group["targets"][key] = int(action["nightly_target"])
        for item in row.get("scheduled") or []:
            key = item["channel"] + "/" + item["action"]
            group["scheduled"][key] = group["scheduled"].get(key, 0) + 1
    scheduled_total = sum(len(row.get("scheduled") or []) for row in projected.values())
    for (policy_sha256, window_id), group in business_windows.items():
        for key, target in group["targets"].items():
            gap = max(0, target - group["scheduled"].get(key, 0))
            if gap:
                business_gaps.append({"job_id": "", "key": key, "target": target,
                                      "gap": gap, "source": "policy_assumption",
                                      "window": window_id, "policy_sha256": policy_sha256})
    lint = policy_lint.lint(data)
    determinate = not errors
    queue_feasible = determinate and all(row["feasible"] for row in queue_jobs)
    execution_feasible = determinate and all(row["executable"] for row in queue_jobs)
    overall_feasible = queue_feasible and execution_feasible
    receipt = {
        "schema": SCHEMA,
        "status": "INDETERMINATE" if not determinate else ("FEASIBLE" if overall_feasible else "INFEASIBLE"),
        "feasible": overall_feasible,
        "determinate": determinate,
        "config": str(Path(config).resolve()),
        "config_sha256": _sha(config),
        "waves": size["waves"],
        "actions": size["actions"],
        "large": size["large"],
        "queue_errors": errors,
        "policy_lint": lint,
        "jobs": jobs,
        "projection_sha256": (preview or {}).get("projection_sha256"),
        "layers": {
            "policy": {"status": "FEASIBLE" if all(row["feasible"] for row in jobs) else "INFEASIBLE",
                       "feasible": all(row["feasible"] for row in jobs), "jobs": jobs},
            "queue": {"status": "INDETERMINATE" if not determinate else
                      ("FEASIBLE" if queue_feasible else "INFEASIBLE"),
                      "feasible": queue_feasible, "queued": sum(row["queued"] for row in queue_jobs),
                      "scheduled": scheduled_total, "jobs": queue_jobs},
            "execution": {
                "status": "INDETERMINATE" if not determinate else
                          ("FEASIBLE" if execution_feasible else "INFEASIBLE"),
                "feasible": execution_feasible,
                "jobs": [{"job_id": row["job_id"], "executable": row["executable"],
                          "non_capacity_skips": row["non_capacity_skips"]}
                         for row in queue_jobs],
                "rule": "所有队列行都被非容量原因跳过时，计划不能当作可执行",
            },
            "business": {"status": "ASSUMPTION_BOUND", "feasible": not business_gaps,
                         "configured_target": sum(sum(group["targets"].values())
                                                  for group in business_windows.values()),
                         "gaps": business_gaps,
                         "assumptions": ["目标可达性不代表真实业务结果", "供给、授权与平台风控仍由执行门禁判定"]},
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "boundary": "只读实际队列投影；不预留额度、不写账本，不替代真实执行回执",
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
    lint = receipt.get("policy_lint") or {}
    if lint.get("errors"):
        raise FeasibilityError("INFEASIBLE: policy lint 有 %d 个冲突" % len(lint["errors"]),
                               receipt)
    if not receipt["feasible"]:
        if receipt.get("status") == "INDETERMINATE":
            raise FeasibilityError("INDETERMINATE: 队列、额度或目标输入不可判定", receipt)
        gaps = sum(sum(job["shortfalls"].values())
                   for job in receipt["layers"]["queue"]["jobs"])
        raise FeasibilityError("INFEASIBLE: %d 条实际队列容量缺口" % gaps, receipt)
    return receipt


EXECUTION_BLOCKING_REASONS = {
    "account_authorization_required", "approval_required", "channel_not_allowed",
    "safety_cap_missing", "text_empty", "target_required", "queue_text_missing",
    "business_baseline_missing", "manual_resume_required", "unsupported",
}


def recheck_execution(prepared: Dict[str, Any], approved_targets: Dict[str, int],
                      *, max_actions: int = 0) -> Dict[str, Any]:
    """Replan-time capacity check before a wave sends anything.

    Approval does not reserve quota. The fresh plan can therefore differ from
    the approved targets when another job consumed quota, authorization
    expired, or content went missing. Hard blockers stop the wave; pure
    capacity shortfalls stay visible as DEGRADED.
    """
    from collections import Counter
    planned = Counter(str(row.get("channel") or "") + "/" + str(row.get("action") or "")
                      for row in prepared.get("scheduled") or [])
    targets = {str(key): int(value) for key, value in (approved_targets or {}).items()}
    shortfalls = {key: value - planned.get(key, 0) for key, value in targets.items()
                  if planned.get(key, 0) < value}
    skip_counts = Counter(str(row.get("reason") or "") for row in prepared.get("skipped") or [])
    blocking = {reason: count for reason, count in skip_counts.items()
                if reason in EXECUTION_BLOCKING_REASONS}
    if not targets:
        status = "NOT_REQUIRED"
    elif blocking:
        status = "BLOCKED"
    elif shortfalls and int(max_actions or 0) <= 0:
        status = "DEGRADED"
    else:
        status = "PASS"
    return {
        "schema": "growovo.execution-recheck/1",
        "status": status,
        "approved_targets": targets,
        "planned": dict(planned),
        "shortfalls": shortfalls,
        "blocking_reasons": blocking,
        "skipped": dict(skip_counts),
        "max_actions": int(max_actions or 0),
        "boundary": ("执行前按当前额度、授权与队列重算；不预留额度，"
                     "不替代执行回执或业务结果"),
    }
