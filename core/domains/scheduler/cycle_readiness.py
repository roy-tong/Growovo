"""Read-only preflight that separates scheduled, approved and actually started work."""
from __future__ import annotations

from collections import Counter
import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List

from core import engagement_cycle, run_manifest, scheduled_scope

SCHEMA = "growovo.cycle-readiness/1"
EVIDENCE_SCHEMA = "growovo.readiness-evidence/1"

_NEXT_ACTIONS = {
    "SOURCE_BASELINE_CHANGED": (
        "Owner: prefer a signed job on the current build; if this manual day baseline "
        "must continue, rotate it explicitly with by, reason and expected-current. "
        "Do not claim the task is running before a committed receipt."
    ),
    "SOURCE_BASELINE_NOT_INITIALIZED": (
        "Run one reviewed dry-run to establish the day baseline, then reassess. "
        "Readiness never writes the baseline."
    ),
    "SOURCE_BASELINE_INVALID": (
        "The day baseline is unreadable. Do not delete it blindly; inspect the path, "
        "preserve evidence and let the owner decide whether to recreate or rotate it."
    ),
    "NO_ELIGIBLE_ACTIONS": (
        "Fill or replace eligible queue items, then rerun readiness. "
        "An empty plan is not a started task."
    ),
    "SCHEDULE_PREVIEW_FAILED": (
        "Fix the schedule, queue, accounts or executable dependencies before asking for approval."
    ),
    "JOB_WINDOW_EXPIRED": (
        "Create a new job with a current execution window, then run readiness and ask the owner to approve it."
    ),
    "JOB_NOT_FOUND": "Choose an existing job id from the schedule.",
}


def _blocker(code: str, fact: str) -> Dict[str, str]:
    return {"code": code, "fact": fact, "next_action": _NEXT_ACTIONS.get(code, "")}


def _jobs_file(data_dir: Path, jobs_file, job_id: str, now: dt.datetime,
               source: Dict[str, Any]) -> Dict[str, Any]:
    from core.cycle_scheduler import _load_config
    config_path = Path(jobs_file).resolve()
    blockers = []
    warnings = []
    try:
        settings = _load_config(config_path)
        preview = scheduled_scope.approve(data_dir, config_path, preview=True)
    except (OSError, ValueError, RuntimeError) as exc:
        return _result(
            "BLOCKED", source, {"required": True, "present": False},
            {"planned": 0, "by_channel_action": {}, "jobs": {}},
            [_blocker("SCHEDULE_PREVIEW_FAILED", str(exc))], [])
    jobs = [row for row in settings.get("jobs") or [] if row.get("kind") == "wave"]
    if job_id:
        jobs = [row for row in jobs if str(row.get("id") or "") == str(job_id)]
        if not jobs:
            return _result(
                "BLOCKED", source, {"required": True, "present": False},
                {"planned": 0, "by_channel_action": {}, "jobs": {}},
                [_blocker("JOB_NOT_FOUND", "job id is not present in the schedule")], [])
    capacity = preview.get("capacity") or {}
    selected = {str(row.get("id")): capacity.get(str(row.get("id"))) or {} for row in jobs}
    for row in jobs:
        try:
            start = dt.datetime.fromisoformat(str(row.get("at")).replace("Z", "+00:00"))
            end = start + dt.timedelta(seconds=int(
                row.get("expire_after_sec", row.get("budget_sec", 3000))))
        except (TypeError, ValueError):
            blockers.append(_blocker("SCHEDULE_PREVIEW_FAILED",
                                     "job %s has no valid execution window" % row.get("id")))
            continue
        if now >= end:
            blockers.append(_blocker(
                "JOB_WINDOW_EXPIRED",
                "job %s expired at %s" % (row.get("id"), end.isoformat(timespec="seconds"))))
    approved = all(scheduled_scope.has_approval(data_dir, config_path, row) for row in jobs)
    if any(row.get("policy_overrides") for row in jobs):
        warnings.append({
            "code": "JOB_POLICY_OVERRIDE",
            "fact": "选中的作业带 policy_overrides，执行时优先于策略文件；"
                    "顶层 policy.effective 显示的是文件口径",
        })
    planned = 0
    action_counts: Counter = Counter()
    for item in selected.values():
        for key, value in (item.get("eligible") or {}).items():
            planned += int(value or 0)
            action_counts[key] += int(value or 0)
        for key, value in ((item.get("preparation") or {}).get("shortfall") or {}).items():
            if int(value or 0):
                warnings.append({"code": "SUPPLY_SHORTFALL", "action": key,
                                 "count": int(value), "fact": "%s has a %s-item gap" % (key, value)})
    if planned == 0:
        blockers.append(_blocker("NO_ELIGIBLE_ACTIONS",
                                 "the preview contains no eligible scheduled action"))
    phase = "BLOCKED" if blockers else (
        "READY_TO_RUN" if approved else "READY_FOR_OWNER_APPROVAL")
    return _result(
        phase, source, {"required": True, "present": approved,
                        "status": "present" if approved else "missing"},
        {"planned": planned, "by_channel_action": dict(sorted(action_counts.items())),
         "jobs": selected}, blockers, warnings)


def _queue_only(data_dir: Path, queue_path, wave: str, now: dt.datetime,
                budget_sec: int, max_actions: int, source_dir: Path) -> Dict[str, Any]:
    night = now.date().isoformat()
    source = run_manifest.source_baseline_status(data_dir, night=night, source_dir=source_dir)
    source["applies_to"] = "manual_unsigned_wave"
    queue = Path(queue_path) if queue_path else data_dir / "state" / "engagement-queue.json"
    blockers = []
    warnings = []
    if source["status"] != "current":
        code = {"changed": "SOURCE_BASELINE_CHANGED",
                "invalid": "SOURCE_BASELINE_INVALID"}.get(
                    source["status"], "SOURCE_BASELINE_NOT_INITIALIZED")
        if source["status"] == "changed":
            fact = "day baseline %s differs from current %s" % (
                source.get("baseline_sha256"), source.get("source_sha256"))
        elif source["status"] == "invalid":
            fact = "day baseline is unreadable: %s" % source.get("error", "invalid JSON")
        else:
            fact = "no day source baseline exists yet"
        blockers.append(_blocker(code, fact))
        return _result(
            "BLOCKED", source, {"required": False, "present": False},
            {"planned": 0, "by_channel_action": {}, "queue": str(queue)},
            blockers, [])
    try:
        preview = engagement_cycle.run(
            data_dir, go=False, queue_path=queue, wave_id=wave or "readiness",
            budget_sec=budget_sec, max_actions=max_actions, now=now,
            auto_inbox=False, log=lambda *_: None)
    except (OSError, ValueError, RuntimeError) as exc:
        return _result(
            "BLOCKED", source, {"required": False, "present": False},
            {"planned": 0, "by_channel_action": {}, "queue": str(queue)},
            [_blocker("SCHEDULE_PREVIEW_FAILED", str(exc))], [])
    if not preview.get("ok"):
        reason = str(preview.get("reason") or "")
        code = "SOURCE_BASELINE_CHANGED" if reason == "source_version_changed" else "SCHEDULE_PREVIEW_FAILED"
        return _result(
            "BLOCKED", source, {"required": False, "present": False},
            {"planned": 0, "by_channel_action": {}, "queue": str(queue)},
            [_blocker(code, reason or "queue preview failed")], [])
    planned = int(preview.get("planned") or 0)
    if planned == 0:
        blockers.append(_blocker("NO_ELIGIBLE_ACTIONS",
                                 "the queue preview contains no eligible action"))
    wave_limit = preview.get("wave_limit") or {}
    if wave_limit.get("targets_exceed_cap"):
        warnings.append({
            "code": "WAVE_LIMIT_CAPPED",
            "fact": "configured wave targets total %s but max_actions_per_wave is %s, "
                    "so %s eligible actions per wave cannot be scheduled"
                    % (wave_limit.get("configured_targets"), wave_limit.get("max_actions"),
                       max(0, int(wave_limit.get("configured_targets") or 0)
                           - int(wave_limit.get("max_actions") or 0))),
        })
    return _result(
        "BLOCKED" if blockers else "READY_FOR_CANARY",
        source, {"required": False, "present": False},
        {"planned": planned,
         "by_channel_action": dict(sorted(Counter(
             "%s/%s" % (row.get("channel"), row.get("action"))
             for row in preview.get("scheduled") or []).items())),
         "queue": str(queue), "content_text": preview.get("content_text")},
        blockers, [])


def _result(phase: str, source, approval, execution, blockers, warnings) -> Dict[str, Any]:
    next_action = ""
    if blockers:
        next_action = blockers[0].get("next_action", "")
    elif phase == "READY_FOR_OWNER_APPROVAL":
        next_action = "Owner reviews the preview and runs cycle jobs-approve. Approval is not execution."
    elif phase == "READY_TO_RUN":
        next_action = "Run the approved job id. First committed receipt is still required before claiming started."
    elif phase == "READY_FOR_CANARY":
        next_action = "Run one canary. Readiness or dry-run is not a started task."
    return {
        "schema_version": SCHEMA,
        "phase": phase,
        "ok": phase != "BLOCKED",
        "read_only": True,
        "writes": 0,
        "sends": 0,
        "claim": {
            "can_claim_started": False,
            "reason": "requires_first_committed_receipt",
        },
        "source": source,
        "approval": approval,
        "execution": execution,
        "blockers": blockers,
        "warnings": warnings,
        "next_action": next_action,
    }


def report_sha256(report: Dict[str, Any]) -> str:
    payload = {key: value for key, value in report.items() if key != "evidence"}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def save_report(data_dir, report: Dict[str, Any], *, now=None) -> Dict[str, Any]:
    """Persist an immutable readiness report; never approves or executes."""
    from core.storage import atomic_write_text
    data_dir = Path(data_dir)
    now = now or dt.datetime.now().astimezone()
    sha = report_sha256(report)
    directory = data_dir / "state" / "readiness"
    path = directory / (sha + ".json")
    if not path.is_file():
        directory.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps({
            "schema_version": EVIDENCE_SCHEMA,
            "saved_at": now.isoformat(timespec="seconds"),
            "sha256": sha,
            "report": report,
        }, ensure_ascii=False, sort_keys=True))
    return {"schema_version": EVIDENCE_SCHEMA, "sha256": sha, "path": str(path),
            "saved_at": now.isoformat(timespec="seconds"), "writes": 1}


def _policy_block(data_dir: Path, warnings: List[Dict[str, Any]]) -> Dict[str, Any]:
    """生效节奏与来源哈希：这一波究竟按哪份策略、哪几个键还是代码缺省。"""
    from core import policy_lint, policy_source
    block = policy_source.display(data_dir)
    lint = policy_lint.lint(data_dir)
    block["lint"] = lint
    for row in lint["errors"]:
        warnings.append({
            "code": "POLICY_CONFLICT:" + str(row.get("code") or ""),
            "fact": str(row.get("detail") or ""),
        })
    for row in lint["warnings"]:
        warnings.append({
            "code": "POLICY_WARNING:" + str(row.get("code") or ""),
            "fact": str(row.get("detail") or ""),
        })
    if block["status"] in ("invalid", "unreadable"):
        warnings.append({
            "code": "POLICY_FILE_UNUSABLE",
            "fact": "策略文件读不出来，本波按内置下限跑：%s" % block["path"],
        })
    if block["defaults"]:
        warnings.append({
            "code": "POLICY_FILE_MISSING",
            "fact": "没有策略文件，全部节奏取内置下限：%s" % block["path"],
        })
    for row in block["floors_applied"]:
        warnings.append({
            "code": "POLICY_BELOW_FLOOR",
            "fact": "%s=%s 低于事故下限 %s，已抬到下限" % (
                row["key"], row["was"], row["floor"]),
        })
    return block


def assess(data_dir, *, queue_path=None, jobs_file=None, job_id: str = "",
           wave: str = "", now=None, budget_sec: int = 3000,
           max_actions: int = 0, source_dir=None) -> Dict[str, Any]:
    """Assess a queue or jobs file without approving, writing state or sending."""
    data_dir = Path(data_dir)
    now = now or dt.datetime.now().astimezone()
    source_dir = Path(source_dir) if source_dir else Path(__file__).resolve().parents[3]
    warnings: List[Dict[str, Any]] = []
    policy = _policy_block(data_dir, warnings)
    if jobs_file:
        night = now.date().isoformat()
        source = run_manifest.source_baseline_status(data_dir, night=night, source_dir=source_dir)
        source["applies_to"] = "signed_job"
        got = _jobs_file(data_dir, jobs_file, job_id, now, source)
    else:
        got = _queue_only(data_dir, queue_path, wave, now, budget_sec, max_actions, source_dir)
    out: Dict[str, Any] = {}
    for key, value in got.items():
        out[key] = value
        if key == "source":
            out["policy"] = policy
    out.setdefault("policy", policy)
    if warnings:
        out["warnings"] = list(out.get("warnings") or []) + warnings
    return out
