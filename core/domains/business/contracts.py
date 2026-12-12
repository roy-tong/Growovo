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
    status: str = "completed",
    completed: Sequence[str] = (),
    observations: Sequence[str] = (),
    evidence_refs: Sequence[str] = (),
    account_refs: Sequence[str] = (),
    authorization_ref: str = "",
    business_owner_id: str = "owner-unassigned",
    workspace_id: str = "growovo-workspace",
    max_external_actions: int = 10,
) -> Dict[str, Dict[str, Any]]:
    """Build Growovo's four C-01 projections using shared ``ovo_acceptance.adapters``."""
    from ovo_acceptance import adapters

    task_result = {
        "schema": "ovo.task-result/1",
        "task_id": str(task_id or f"growovo:{campaign}"),
        "product": "growovo",
        "status": str(status or "completed"),
        "completed": list(completed) or [f"growovo campaign {campaign} cycle processed"],
        "observations": list(observations) or ["action ledger and readback receipts recorded"],
        "evidence_refs": list(evidence_refs) or [f"campaigns/{campaign}/ledger.jsonl"],
        "missing_conditions": [],
        "next_actions": [],
        "user_decision_required": False,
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
        state="delivered" if status == "completed" else "running",
    )
    result_receipt = adapters.receipt_from_task_result(
        task_result,
        origin_version=_growovo_version(),
        subject_id=campaign,
        source_ref=f"campaigns/{campaign}/ledger.jsonl",
        workspace_id=workspace_id,
    )
    service_capability = adapters.capability_descriptor("growovo")
    return {
        "task_result": task_result,
        "delegated_task": delegated_task,
        "result_receipt": result_receipt,
        "service_capability": service_capability,
    }


__all__ = ["export_c01_bundle"]
