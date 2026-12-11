"""Consume Folovo's approved ``ovo.content-artifact/1`` instead of rewriting content.

Growovo keeps channel limits, scheduling and receipts; it does not re-author the
draft or second-guess the approval. A missing named approval or content hash is
refused, because a mechanical PASS is not a human approval.
"""
from __future__ import annotations

from typing import Any, Dict

SCHEMA = "ovo.content-artifact/1"
REQUIRED = ("schema", "artifact_id", "artifact_type", "platform", "language",
            "content", "provenance", "checks", "status", "delivery_state")


def accept_folovo_artifact(artifact: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(artifact, dict):
        raise ValueError("content artifact must be an object")
    if artifact.get("schema") != SCHEMA:
        raise ValueError("content artifact schema must be %s" % SCHEMA)
    missing = [key for key in REQUIRED if key not in artifact]
    if missing:
        raise ValueError("content artifact missing %s" % ", ".join(missing))
    content = str(artifact.get("content") or "").strip()
    if not content:
        raise ValueError("content artifact has no approved content")
    approval = artifact.get("approval") or {}
    if not approval.get("actor") or not approval.get("content_sha256"):
        raise ValueError("content artifact requires a named approval and content hash")
    if artifact.get("delivery_state") not in ("not_submitted", "submitted", "accepted"):
        raise ValueError("unknown content artifact delivery_state")
    return {
        "platform": str(artifact.get("platform") or ""),
        "language": str(artifact.get("language") or ""),
        "content": content,
        "artifact_id": str(artifact.get("artifact_id") or ""),
        "provenance": dict(artifact.get("provenance") or {}),
        "approval": dict(approval),
        "status": str(artifact.get("status") or ""),
        "delivery_state": str(artifact.get("delivery_state") or ""),
    }
