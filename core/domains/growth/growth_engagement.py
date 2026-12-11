from __future__ import annotations

import copy
import datetime as dt
import re
from pathlib import Path

from core import growth_runtime, growth_service
from core.ledger import Ledger


OPEN = {"needs_draft", "drafted", "planned", "needs_reconciliation"}
TERMINAL = {"committed", "dismissed"}


def _now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _instant(value):
    stamp = dt.datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("received_at 必须包含时区")
    return stamp


def _path(data_dir, service_id):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-_]*", str(service_id or "")):
        raise ValueError("service_id 格式不正确")
    from pathlib import Path
    return Path(data_dir) / "state" / "growth-engagement" / f"{service_id}.json"


def _load(data_dir, service_id):
    return growth_runtime.load_engagement(data_dir, service_id)


def _save(data_dir, service_id, payload):
    snapshot = copy.deepcopy(payload)

    def replace(current):
        current.clear()
        current.update(snapshot)
        return current

    return growth_runtime.update_domain_state(
        data_dir, "growth_engagement", service_id, _path(data_dir, service_id), replace)


def _conversation_id(row):
    source = re.sub(r"[^a-z0-9]+", "-", row["source"].lower()).strip("-")
    external_value = str(row.get("conversation_key") or row["external_id"])
    external = re.sub(r"[^a-zA-Z0-9_-]+", "-", external_value).strip("-")
    return f"conv-{source}-{external}"


def _message(raw):
    message = {}
    for key in ("external_id", "author", "actor_id", "body", "url", "received_at",
                "source_event_id", "external_object_type"):
        if raw.get(key) is not None:
            message[key] = copy.deepcopy(raw[key])
    return message


def import_interactions(data_dir, service_id, rows, connection=None):
    if not isinstance(rows, list):
        raise ValueError("interactions 必须是数组")

    def mutate(payload):
        added = 0
        for raw in rows:
            for key in ("source", "external_id", "author", "body", "received_at"):
                if not isinstance(raw, dict) or not raw.get(key):
                    raise ValueError(f"interaction.{key} 必填")
            _instant(raw["received_at"])
            cid = _conversation_id(raw)
            existing = next((row for row in payload["conversations"] if row["id"] == cid), None)
            if existing:
                interaction_ids = set(existing.get("interaction_ids") or [existing["external_id"]])
                if raw["external_id"] in interaction_ids:
                    continue
                existing["interaction_ids"] = sorted(interaction_ids | {raw["external_id"]})
                existing.setdefault("messages", []).append(_message(raw))
                for key in ("external_id", "author", "body", "url", "received_at"):
                    existing[key] = copy.deepcopy(raw.get(key) or "")
                existing["status"] = "needs_draft"
                existing["draft"] = ""
                existing["history"].append({"at": _now(), "status": "needs_draft",
                                            "reason": "new_interaction", "external_id": raw["external_id"]})
                added += 1
                continue
            conversation = {
                "id": cid, "service_id": service_id, "source": raw["source"],
                "external_id": raw["external_id"], "parent_id": str(raw.get("parent_id") or ""),
                "author": raw["author"], "body": raw["body"], "url": str(raw.get("url") or ""),
                "received_at": raw["received_at"], "existing_user": raw.get("existing_user") is True,
                "status": "needs_draft", "draft": "", "interaction_ids": [raw["external_id"]],
                "messages": [_message(raw)],
                "history": [{"at": _now(), "status": "needs_draft", "reason": "imported"}],
            }
            for key in ("repository", "installation_id", "actor_id", "source_event_id",
                        "external_object_type", "trust", "conversation_key", "email_account",
                        "thread_id", "rfc_message_id", "subject"):
                if raw.get(key) is not None:
                    conversation[key] = copy.deepcopy(raw[key])
            payload["conversations"].append(conversation)
            added += 1
        return {"added": added, "duplicates": len(rows) - added}

    return growth_runtime.update_engagement(
        data_dir, service_id, mutate, connection=connection)


def list_conversations(data_dir, service_id):
    return _load(data_dir, service_id)["conversations"]


def _get(data_dir, service_id, conversation_id):
    payload = _load(data_dir, service_id)
    row = next((row for row in payload["conversations"] if row["id"] == conversation_id), None)
    if row is None:
        raise ValueError(f"未知会话 {conversation_id}")
    return payload, row


def next_action(data_dir, service_id):
    rows = [row for row in list_conversations(data_dir, service_id) if row["status"] in OPEN]
    if not rows:
        return None
    rows.sort(key=lambda row: (not row["existing_user"], row["received_at"], row["id"]))
    row = rows[0]
    return {
        "id": "inbox:" + row["id"],
        "kind": "inbox",
        "conversation_id": row["id"],
        "priority": 120 if row["existing_user"] else 100,
        "next_step": "draft" if row["status"] == "needs_draft" else row["status"],
        "human_level": "L1",
        "body": row["body"],
        "author": row["author"],
        "url": row["url"],
        "execution": {"intent": "live"},
    }


def draft(data_dir, service_id, conversation_id, text, by):
    if not str(text or "").strip():
        raise ValueError("回复正文不能为空")
    if not str(by or "").strip():
        raise ValueError("by 必填")
    def mutate(payload):
        row = next((item for item in payload["conversations"] if item["id"] == conversation_id), None)
        if row is None:
            raise ValueError(f"未知会话 {conversation_id}")
        if row["status"] in TERMINAL:
            raise ValueError(f"终态会话 {conversation_id} 不能再补写")
        row["draft"] = str(text).strip()
        row["status"] = "drafted"
        row["history"].append({"at": _now(), "status": "drafted", "by": by})
        return copy.deepcopy(row)

    return growth_runtime.update_engagement(data_dir, service_id, mutate)


def _conversation_target(conversation, channel):
    if channel == "github":
        parent = str(conversation.get("parent_id") or conversation.get("conversation_key") or "")
        if "/discussion#" in parent:
            repository, number = parent.rsplit("/discussion#", 1)
            return f"discussion:{repository}#{number}"
        if "#" in parent:
            repository, number = parent.rsplit("#", 1)
            return f"issue:{repository}#{number}"
        match = re.search(r"github\.com/([^/]+/[^/]+)/(issues|discussions)/(\d+)",
                          str(conversation.get("url") or ""))
        if match:
            kind = "issue" if match.group(2) == "issues" else "discussion"
            return f"{kind}:{match.group(1)}#{match.group(3)}"
    if channel == "email":
        from email.utils import parseaddr
        author = str(conversation.get("author") or "").strip()
        return parseaddr(author)[1] or author
    return ""


def _verified_completion(data_dir, service_id, service, conversation, receipt_ref, by):
    source = str(conversation.get("source") or "").lower()
    channel = {"github_app": "github", "gmail": "email"}.get(source, source)
    matches = []
    for row in Ledger(Path(data_dir) / "ledger.jsonl").all():
        if (row.get("result") != "committed"
                or str(row.get("campaign") or "") != str(service_id)
                or str(row.get("channel") or "").lower() != channel
                or str(row.get("evidence") or "") != receipt_ref):
            continue
        receipt = {
            "action_id": str(row.get("growth_action_id") or ""),
            "channel": str(row.get("channel") or ""),
            "attempt_id": str(row.get("attempt_id") or ""),
            "account": str(row.get("account") or ""),
            "target": str(row.get("target") or ""),
            "sent_at": str(row.get("finished_at") or row.get("ts") or ""),
            "idempotency_key": str(row.get("claim_key") or ""),
            "readback": receipt_ref,
        }
        if all(receipt.values()):
            matches.append((row, receipt))
    if len(matches) != 1:
        raise ValueError("committed 需要唯一且完整绑定 attempt/account/target/readback 的 committed 账本")
    ledger_row, receipt = matches[0]
    action = next((row for row in service.get("actions") or []
                   if row.get("id") == receipt["action_id"]), None)
    attempt_ids = {str((action or {}).get("last_attempt_id") or ""),
                   str((action or {}).get("active_attempt_id") or "")}
    if action is None or receipt["attempt_id"] not in attempt_ids:
        raise ValueError("verified receipt 未绑定 durable action 的 frozen attempt")
    frozen = action.get("attempt_payload") if isinstance(action.get("attempt_payload"), dict) else {}
    expected_target = str(frozen.get("target") or action.get("target") or "")
    expected_account = str(frozen.get("account") or service.get("account") or "default")
    if not expected_account or receipt["account"] != expected_account:
        raise ValueError("verified receipt account 与 frozen attempt 不一致")
    if not expected_target or receipt["target"] != expected_target:
        raise ValueError("verified receipt target 与 frozen attempt 不一致")
    conversation_target = _conversation_target(conversation, channel)
    if not conversation_target or conversation_target != expected_target:
        raise ValueError("verified receipt target 与 durable conversation 不一致；无绑定旧记录只能 attested_manual")
    if str(conversation.get("email_account") or expected_account) != expected_account:
        raise ValueError("verified receipt account 与 durable conversation 不一致")
    receipt["ledger_ref"] = str(ledger_row.get("ref") or "")
    return {"kind": "verified", "verified": True, "receipt": receipt, "at": _now(), "by": str(by)}


def _reject_conversation_replay(payload, conversation_id, receipt):
    for row in payload.get("conversations") or []:
        if row.get("id") == conversation_id:
            continue
        completion = row.get("completion") or {}
        other = completion.get("receipt") or {}
        if completion.get("kind") != "verified":
            continue
        if (other.get("readback") == receipt.get("readback")
                or (other.get("attempt_id") and other.get("attempt_id") == receipt.get("attempt_id"))):
            raise ValueError("verified attempt/readback 已被其他会话使用")


def record_terminal(data_dir, service_id, conversation_id, status, by,
                    reason="", receipt_ref="", completion=None):
    if status not in {"committed", "dismissed", "needs_reconciliation"}:
        raise ValueError("status 必须是 committed/dismissed/needs_reconciliation")
    if completion is not None and not isinstance(completion, dict):
        raise ValueError("completion 必须是对象")
    requested = completion or {}
    kind = str(requested.get("kind") or "verified")
    supplied = requested.get("receipt") or {}
    if status == "committed" and kind not in {"verified", "attested_manual"}:
        raise ValueError("completion.kind 必须是 verified 或 attested_manual")
    if not isinstance(supplied, dict):
        raise ValueError("verified receipt 必须是对象")
    supplied_ref = str(supplied.get("readback") or "").strip()
    resolved_receipt = str(receipt_ref or "").strip()
    if supplied_ref and resolved_receipt and supplied_ref != resolved_receipt:
        raise ValueError("verified receipt.readback 与 receipt_ref 不一致")
    resolved_receipt = resolved_receipt or supplied_ref
    durable_service = None
    if status == "committed" and kind == "verified" and resolved_receipt:
        durable_service = growth_service.load(data_dir, service_id)
    def mutate(payload):
        row = next((item for item in payload["conversations"] if item["id"] == conversation_id), None)
        if row is None:
            raise ValueError(f"未知会话 {conversation_id}")
        if row["status"] in TERMINAL:
            existing = row.get("completion") or {}
            existing_receipt = existing.get("receipt") or {}
            if (status == row["status"] == "committed" and kind == "verified"
                    and existing.get("kind") == "verified" and resolved_receipt
                    and resolved_receipt == existing_receipt.get("readback")):
                for key, value in supplied.items():
                    if str(existing_receipt.get(key) or "") != str(value or ""):
                        raise ValueError(f"verified receipt.{key} 与已结算记录不一致")
                return copy.deepcopy(row)
            raise ValueError(f"终态会话 {conversation_id} 不能重复结算")
        block = None
        if status == "committed":
            if not str(by or "").strip():
                raise ValueError("by 必填")
            if not row.get("draft"):
                raise ValueError("没有已审正文，不能记 committed")
            if kind == "attested_manual":
                if resolved_receipt:
                    raise ValueError("人工 attested_manual 与 verified receipt_ref 必须分开")
                attestation_reason = str(requested.get("reason") or reason or "").strip()
                if not attestation_reason:
                    raise ValueError("attested_manual 完成需要说明人工完成原因")
                block = {"kind": "attested_manual", "verified": False,
                         "reason": attestation_reason, "at": _now(), "by": str(by)}
            elif kind == "verified":
                if not resolved_receipt:
                    raise ValueError("committed 必须提供真实 receipt_ref")
                block = _verified_completion(
                    data_dir, service_id, durable_service, row, resolved_receipt, by)
                _reject_conversation_replay(payload, conversation_id, block["receipt"])
                for key, value in block["receipt"].items():
                    if key in supplied and str(supplied[key] or "") != str(value):
                        raise ValueError(f"verified receipt.{key} 与 committed 账本不一致")
            else:
                raise ValueError("completion.kind 必须是 verified 或 attested_manual")
        elif not str(reason or "").strip():
            raise ValueError("reason 必填")
        row["status"] = status
        if status == "dismissed":
            row["not_replied_reason"] = reason
        if block is not None:
            row["completion"] = block
            if block["kind"] == "verified":
                row["receipt_ref"] = block["receipt"]["readback"]
        row["history"].append({"at": _now(), "status": status, "by": by,
                               "reason": reason, "receipt_ref": resolved_receipt,
                               "completion_kind": (block or {}).get("kind", "")})
        return copy.deepcopy(row)

    return growth_runtime.update_engagement(data_dir, service_id, mutate)


def status(data_dir, service_id, now=None, stale_minutes=60):
    moment = _instant(now) if now else dt.datetime.now().astimezone()
    counts = {}
    stale = []
    for row in list_conversations(data_dir, service_id):
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        if row["status"] in OPEN:
            age = (moment - _instant(row["received_at"])).total_seconds() / 60
            if age > stale_minutes:
                stale.append(row["id"])
    return {"counts": counts, "stale": stale, "stale_minutes": stale_minutes}
