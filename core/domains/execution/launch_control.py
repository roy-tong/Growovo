"""Canonical launch projection across readiness, approval, execution and outcomes."""
from __future__ import annotations

from collections import Counter
import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any, Dict

from core import cycle_readiness, cycle_scheduler, engagement_cycle, scheduled_scope
from core.ledger import Ledger

SCHEMA = "growovo.launch-control/1"
PROJECTION_SCHEMA = "growovo.launch-projection/1"


def projection_sha256(projection: Dict[str, Any]) -> str:
    payload = {key: value for key, value in projection.items()
               if key not in {"projection", "evidence"}}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def save_projection(data_dir, projection: Dict[str, Any], *, now=None) -> Dict[str, Any]:
    from core.storage import atomic_write_text
    now = now or dt.datetime.now().astimezone()
    sha = projection_sha256(projection)
    path = Path(data_dir) / "state" / "launch" / (sha + ".json")
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps({
            "schema_version": PROJECTION_SCHEMA,
            "sha256": sha,
            "saved_at": now.isoformat(timespec="seconds"),
            "projection": projection,
        }, ensure_ascii=False, sort_keys=True))
    return {"schema_version": PROJECTION_SCHEMA, "sha256": sha,
            "path": str(path), "saved_at": now.isoformat(timespec="seconds")}


def derive_launch_state(*, readiness_phase: str, approval_present: bool,
                        job_status: str, counts: Dict[str, Any],
                        window_expired: bool = False) -> Dict[str, Any]:
    """Derive one state without treating approval, schedule or preview as execution."""
    committed = int(counts.get("committed") or 0)
    claim_started = committed > 0
    if (job_status == "expired" or window_expired) and not claim_started:
        state = "EXPIRED"
    elif committed:
        if job_status == "succeeded":
            state = "COMPLETED"
        elif job_status in {"completed_with_errors", "failed", "needs_reconciliation"}:
            state = "PARTIAL"
        else:
            state = "RUNNING"
    elif job_status in {"failed", "completed_with_errors"}:
        state = "FAILED"
    elif job_status == "needs_reconciliation":
        state = "UNKNOWN"
    elif readiness_phase == "BLOCKED":
        state = "BLOCKED"
    elif not approval_present:
        state = "AWAITING_APPROVAL"
    else:
        state = "READY_TO_RUN"
    return {"state": state, "claim_started": claim_started,
            "counts": dict(counts),
            "reason": "first committed receipt exists" if claim_started
            else "no committed receipt in this campaign"}


def _job_campaign(job, policy):
    when = dt.datetime.fromisoformat(str(job["at"]).replace("Z", "+00:00"))
    start = engagement_cycle.night_start(when, policy)
    night = engagement_cycle.night_key(start) if start else when.date().isoformat()
    wave = str(job.get("wave") or job.get("id") or "")
    return "night-%s-w%s" % (night, wave), night


def _job_ledger(data_dir, job, policy):
    campaign, _ = _job_campaign(job, policy)
    rows = Ledger(data_dir / "ledger.jsonl").results(campaign=campaign)
    counts = Counter(str(row.get("result") or "unknown") for row in rows)
    committed_times = sorted(str(row.get("ts") or "") for row in rows
                              if row.get("result") == "committed")
    return {
        "campaign": campaign,
        "counts": {key: counts.get(key, 0) for key in
                   ("committed", "failed", "indeterminate", "rejected", "blocked")},
        "first_committed_at": committed_times[0] if committed_times else None,
        "last_committed_at": committed_times[-1] if committed_times else None,
    }


def assess(data_dir, *, jobs_file, job_id: str = "", now=None,
           source_dir=None, save: bool = False) -> Dict[str, Any]:
    data_dir = Path(data_dir)
    now = now or dt.datetime.now().astimezone()
    readiness = cycle_readiness.assess(
        data_dir, jobs_file=jobs_file, job_id=job_id, now=now, source_dir=source_dir)
    if save:
        evidence = cycle_readiness.save_report(data_dir, readiness, now=now)
        readiness = dict(readiness, evidence=evidence,
                         sha256=evidence["sha256"], path=evidence["path"])
    else:
        readiness = dict(readiness, sha256=cycle_readiness.report_sha256(readiness))
    config_path = Path(jobs_file).resolve()
    settings = cycle_scheduler._load_config(config_path)
    policy = scheduled_scope.effective_policy(data_dir)
    scheduler = cycle_scheduler.status(data_dir, config_path, now=now)
    selected = [row for row in scheduler.get("jobs") or []
                if row.get("kind") == "wave" and (not job_id or row.get("id") == job_id)]
    raw_by_id = {str(row.get("id")): row for row in settings.get("jobs") or []}
    jobs = []
    aggregate = Counter()
    any_committed = False
    for view in selected:
        raw = raw_by_id.get(str(view.get("id"))) or view
        approval = view.get("approval") or scheduled_scope.approval_state(
            data_dir, config_path, raw)
        ledger = _job_ledger(data_dir, raw, policy)
        capacity = ((readiness.get("execution") or {}).get("jobs") or {}).get(
            str(view.get("id"))) or {}
        planned = sum(int(value or 0) for value in (capacity.get("eligible") or {}).values())
        derived = derive_launch_state(
            readiness_phase=str(readiness.get("phase") or ""),
            approval_present=approval.get("status") == "valid",
            job_status=str(view.get("status") or "pending"),
            counts=ledger["counts"],
            window_expired=bool((view.get("execution_window") or {}).get("expired")))
        any_committed = any_committed or derived["claim_started"]
        aggregate.update(ledger["counts"])
        jobs.append({
            "id": str(view.get("id") or ""),
            "status": str(view.get("status") or "pending"),
            "launch_state": derived["state"],
            "claim_started": derived["claim_started"],
            "planned": planned,
            "approval": approval,
            "execution_window": view.get("execution_window") or {},
            "campaign": ledger["campaign"],
            "counts": ledger["counts"],
            "first_committed_at": ledger["first_committed_at"],
            "business_result": view.get("business_result"),
            "requires_reapproval": approval.get("status") != "valid",
            "approval_reason": approval.get("status"),
        })
    if not jobs:
        overall = "BLOCKED"
    else:
        states = [row["launch_state"] for row in jobs]
        if "PARTIAL" in states:
            overall = "PARTIAL"
        elif any_committed:
            overall = "COMPLETED" if all(state == "COMPLETED" for state in states) else "RUNNING"
        elif "EXPIRED" in states:
            overall = "EXPIRED"
        elif "UNKNOWN" in states:
            overall = "UNKNOWN"
        elif "FAILED" in states:
            overall = "FAILED"
        elif all(state == "COMPLETED" for state in states):
            overall = "COMPLETED"
        elif "READY_TO_RUN" in states:
            overall = "READY_TO_RUN"
        else:
            overall = "AWAITING_APPROVAL"
    business_values = [str(((row.get("business_result") or {}).get("business_outcome"))
                           or "").strip() for row in jobs]
    if any(value in {"verified", "measured", "observed"} for value in business_values):
        business_status = "OBSERVED"
    else:
        business_status = "NOT_MEASURED"
    blockers = list(readiness.get("blockers") or [])
    result = {
        "schema_version": SCHEMA,
        "ok": readiness.get("phase") != "BLOCKED" and overall not in {
            "BLOCKED", "FAILED", "UNKNOWN"},
        "read_only": not save,
        "writes": 1 if save else 0,
        "sends": 0,
        "jobs_file": str(config_path),
        "as_of": now.isoformat(timespec="seconds"),
        "readiness": readiness,
        "launch": {
            "state": overall,
            "claim_started": any_committed,
            "reason": "first committed receipt exists" if any_committed
            else "no committed receipt in the selected campaign",
            "counts": dict(aggregate),
        },
        "jobs": jobs,
        "release_compatibility": {
            "status": "PASS" if not any(row["requires_reapproval"] for row in jobs) else "NEEDS_REAPPROVAL",
            "jobs": [{"id": row["id"], "approval_status": row["approval_reason"],
                      "requires_reapproval": row["requires_reapproval"],
                      "window_expired": bool(row["execution_window"].get("expired")),
                      "build": row["approval"].get("build"),
                      "source_sha256": row["approval"].get("source_sha256"),
                      "current_source_sha256": row["approval"].get("current_source_sha256")}
                     for row in jobs],
        },
        "layers": {
            "artifact": {"layer": "artifact", "status": "READY" if jobs else "BLOCKED",
                         "readiness_sha256": readiness.get("sha256"),
                         "readiness_path": readiness.get("path")},
            "approval": {"layer": "approval",
                         "status": "PRESENT" if jobs and all(
                             not row["requires_reapproval"] for row in jobs) else "MISSING",
                         "jobs": [{"id": row["id"],
                                   "status": row["approval_reason"],
                                   "approved_by": row["approval"].get("approved_by")}
                                  for row in jobs]},
            "execution": {"layer": "execution", "status": overall,
                          "planned": sum(row["planned"] for row in jobs),
                          "counts": dict(aggregate),
                          "claim_started": any_committed},
            "business": {"layer": "business", "status": business_status,
                         "note": "Committed execution is not activation, retention or revenue."},
            "adoption": {"layer": "adoption", "status": "UNKNOWN",
                         "note": "External first use and second use require separate evidence."},
        },
        "blockers": blockers,
        "next_action": readiness.get("next_action") or (
            "Review and approve the job, then run it." if overall == "AWAITING_APPROVAL"
            else "Wait for a terminal job state or inspect the first committed receipt."),
    }
    if save:
        result["projection"] = save_projection(data_dir, result, now=now)
        result["writes"] = 2
    return result
