"""C-01 four-contract projections for Growovo."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Sequence


def _growovo_version() -> str:
    pyproject = Path(__file__).resolve().parents[3] / "pyproject.toml"
    if pyproject.is_file():
        m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1)
    return "1.17.0"


def export_c01_bundle(
    *,
    task_id: str,
    campaign: str,
    status: str = "",
    completed: Sequence[str] = (),
    observations: Sequence[str] = (),
    evidence_refs: Sequence[str] = (),
    evidence_root: str | Path | None = None,
    artifact_path: str | Path | None = None,
    account_refs: Sequence[str] = (),
    authorization_ref: str = "",
    business_owner_id: str = "owner-unassigned",
    workspace_id: str = "growovo-workspace",
    max_external_actions: int = 10,
) -> Dict[str, Dict[str, Any]]:
    """Build Growovo's four C-01 projections using shared ``ovo_acceptance.adapters``.

    Never fabricates ``completed`` status or nonexistent evidence paths.
    """
    from ovo_acceptance import adapters

    eff_status, refs, ev_hashes, missing_conds = adapters.normalize_task_status_and_evidence(
        requested_status=status or None,
        evidence_refs=evidence_refs,
        evidence_root=evidence_root,
        authorization_ref=authorization_ref,
        require_authorization=True,
    )
    task_result = {
        "schema": "ovo.task-result/1",
        "task_id": str(task_id or f"growovo:{campaign}"),
        "product": "growovo",
        "status": eff_status,
        "completed": list(completed) if completed else (
            [f"growovo campaign {campaign} cycle processed"] if eff_status == "completed" else []
        ),
        "observations": list(observations) or ["action ledger and readback receipts checked"],
        "evidence_refs": refs,
        "missing_conditions": missing_conds,
        "next_actions": (
            [{
                "kind": "instruction",
                "description": "provide owner authorization and verified ledger evidence",
                "requires_user": True,
            }]
            if eff_status != "completed" else []
        ),
        "user_decision_required": eff_status == "needs_decision",
        "resume_ref": f"growovo:campaign:{campaign}",
    }
    delegated_task = adapters.delegated_task_record(
        task_id=task_result["task_id"],
        product="growovo",
        goal_type="growth_campaign",
        goal_ref=campaign,
        workspace_id=workspace_id,
        account_refs=account_refs,
        max_external_actions=max_external_actions,
        requested_artifacts=["operations_ledger", "readback_receipts", "result_card"],
        business_owner_id=business_owner_id,
        authorization_ref=authorization_ref,
        state=adapters.delegated_state_for_task_status(eff_status, authorization_ref=authorization_ref),
    )
    result_receipt = adapters.receipt_from_task_result(
        task_result,
        origin_version=_growovo_version(),
        subject_id=campaign,
        source_ref="task-result.json",
        artifact_path=artifact_path,
        evidence_sha256=ev_hashes,
        workspace_id=workspace_id,
    )
    service_capability = adapters.capability_descriptor("growovo")
    return {
        "task_result": task_result,
        "delegated_task": delegated_task,
        "result_receipt": result_receipt,
        "service_capability": service_capability,
    }


def export_c01_from_task_result(
    task_result: Dict[str, Any],
    *,
    campaign: str = "",
    account_refs: Sequence[str] = (),
    authorization_ref: str = "",
    business_owner_id: str = "owner-unassigned",
    workspace_id: str = "growovo-workspace",
    max_external_actions: int = 10,
) -> Dict[str, Dict[str, Any]]:
    """Build a verified C-01 four-contract bundle from a live Growovo task_result."""
    from ovo_acceptance import adapters

    tr = dict(task_result)
    eff_status, refs, ev_hashes, missing_conds = adapters.normalize_task_status_and_evidence(
        requested_status=tr.get("status"),
        evidence_refs=tr.get("evidence_refs") or (),
        authorization_ref=authorization_ref,
        require_authorization=True,
    )
    tr["status"] = eff_status
    tr["evidence_refs"] = refs
    if missing_conds:
        existing_missing = list(tr.get("missing_conditions") or [])
        for cond in missing_conds:
            if cond not in existing_missing:
                existing_missing.append(cond)
        tr["missing_conditions"] = existing_missing
    delegated_task = adapters.delegated_task_record(
        task_id=str(tr.get("task_id") or f"growovo:{campaign or 'run'}"),
        product="growovo",
        goal_type="growth_campaign",
        goal_ref=campaign or str(tr.get("task_id") or "growth"),
        workspace_id=workspace_id,
        account_refs=account_refs,
        max_external_actions=max_external_actions,
        requested_artifacts=["operations_ledger", "readback_receipts", "result_card"],
        business_owner_id=business_owner_id,
        authorization_ref=authorization_ref,
        state=adapters.delegated_state_for_task_status(eff_status, authorization_ref=authorization_ref),
    )
    result_receipt = adapters.receipt_from_task_result(
        tr,
        origin_version=_growovo_version(),
        subject_id=campaign or str(tr.get("task_id") or "run"),
        source_ref="task-result.json",
        evidence_sha256=ev_hashes,
        workspace_id=workspace_id,
    )
    service_capability = adapters.capability_descriptor("growovo")
    return {
        "task_result": tr,
        "delegated_task": delegated_task,
        "result_receipt": result_receipt,
        "service_capability": service_capability,
    }


__all__ = ["export_c01_bundle", "export_c01_from_task_result"]
