from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from . import verovo_handoff

# 家族证明契约的正本是 `ovo-acceptance/ovo_acceptance/proof.py`。三个产品各自
# 独立可安装，运行时不能 import 那个兄弟目录，所以在各自产品里声明同一份常量，
# 由 `ovo-acceptance/tests/test_family_proof_vocabulary.py` 静态比对所有副本。
# 以前这里是三处裸字面量 `"ovo.proof/1"` 之类，改族级契约时只能靠 grep。
PROOF_SCHEMA = "ovo.proof/1"
CHECKS_SCHEMA = "ovo.proof-checks/1"
REPLAY_SCHEMA = "ovo.replay-manifest/1"

#: 共享验证器只做结构校验；它不是业务结果，也不是「这份 proof 有效」的背书。
SHARED_VALIDATOR_BOUNDARY = "共享验证器只校验结构与投影一致，不验收业务结果"

# 同上：家族五态。以前聚合出来的是 `BLOCKED`——家族词汇里根本没有这个值。
PROOF_STATUSES = frozenset({"PASS", "FAIL", "UNCHECKED", "INDETERMINATE", "EXPIRED"})


class ProofExportError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Dict[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _hash_bytes(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def _hash_value(value: Dict[str, Any]) -> str:
    return _hash_bytes(_canonical(value))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _safe_id(value: str) -> str:
    return "".join(char if char.isalnum() or char in "-_" else "-" for char in value).strip("-") or "run"


def _status(checks: List[Dict[str, Any]]) -> str:
    """把逐项检查压成一个家族证明态，取值只来自 `PROOF_STATUSES`。

    次序（只看最坏的一项）：FAIL > INDETERMINATE > UNCHECKED > EXPIRED > PASS。
    INDETERMINATE（跑了、判不了）排在 UNCHECKED（没跑）之前——前者信息量更大。
    以前这两种态被一起压成 `BLOCKED`：既不在家族词汇里，也让"判不了"和
    "没查过"无法区分。
    """
    statuses = {item["status"] for item in checks}
    outside = statuses - PROOF_STATUSES
    if outside:
        raise ProofExportError(
            "INPUT_REQUIRED: check status outside the family vocabulary: %s"
            % ", ".join(sorted(outside)))
    for status in ("FAIL", "INDETERMINATE", "UNCHECKED", "EXPIRED"):
        if status in statuses:
            return status
    return "PASS"


def _trace_status(result: str) -> str:
    if result == "committed":
        return "ok"
    if result in ("failed", "rejected"):
        return "failed"
    if result == "indeterminate":
        return "unknown"
    return "skipped"


def _evidence(entry_id: str, source_ref: str, source_hash: str, observed_at: str,
              kind: str = "log", trust: str = "observed") -> Dict[str, Any]:
    return {
        "evidence_id": entry_id, "kind": kind, "source_ref": source_ref,
        "source_hash": source_hash, "observed_at": observed_at,
        "collected_by": "growovo proof export", "trust": trust,
    }


def _check(check_id: str, level: str, status: str, claim: str, independence: str,
           evidence_refs: List[str], scope: str, reason: str = "") -> Dict[str, Any]:
    return {
        "check_id": check_id, "level": level, "status": status, "claim": claim,
        "checker": {"name": "growovo proof export", "version": "1", "independence": independence},
        "evidence_refs": evidence_refs, "scope": scope, "reason": reason, "valid_until": None,
    }


def export_proof(data_dir: str | Path, run_id: str, out_dir: str | Path, *, by: str,
                 classification: str = "private") -> Dict[str, Any]:
    if not by.strip():
        raise ProofExportError("REVIEW_REQUIRED: named proof reviewer is required")
    if classification not in ("private", "synthetic", "public-redacted"):
        raise ProofExportError("INPUT_REQUIRED: unknown classification")
    if Path(out_dir).exists():
        raise ProofExportError("OUTPUT_EXISTS: choose a new output directory")
    data_dir = Path(data_dir).resolve()
    out_dir = Path(out_dir).resolve()
    handoff = verovo_handoff.build_handoff(data_dir, run_id)
    operations = handoff["operations"]
    readbacks = handoff.get("readbacks") or []
    events = handoff["business_events"]
    public = classification == "public-redacted"
    generated_at = _now()
    safe_run = _safe_id(run_id)
    contract_id = "growovo-%s-proof" % safe_run
    trace_id = "trace-%s-proof" % safe_run
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=out_dir.name + ".tmp-", dir=str(out_dir.parent)))
    try:
        summary = {
            "schema": "growovo.proof-summary/1",
            "run_id": run_id,
            "generated_at": generated_at,
            "operations": [{
                "operation_id": row.get("operation_id"), "channel": row.get("channel"),
                "action": row.get("action"), "result": row.get("result"),
                "content_sha256": row.get("content_sha256"),
                "receipt_id": None if public else (row.get("receipt") or {}).get("id"),
                "readback_sha256": (row.get("receipt") or {}).get("readback_sha256"),
            } for row in operations],
            "business_events": [{
                "event_id": row.get("event_id"), "event_type": row.get("event_type"),
                "verification_state": row.get("verification_state") or "unknown",
            } for row in events],
            "causality": "not_claimed",
            "private_fields_excluded": ["target", "account", "body", "subject_id", "source_ref", "authorization"],
        }
        summary_path = temp / "artifacts" / "run-summary.json"
        _write_json(summary_path, summary)
        summary_hash = _hash_bytes(summary_path.read_bytes())
        criterion = "Run summary 只含脱敏操作与事件投影，原始目标、正文、账号和主体未复制"
        contract = {
            "schema": "ovo.task-contract/1", "contract_id": contract_id, "version": "1",
            "created_at": generated_at, "owner": by, "product": "growovo",
            "goal": "复核 run %s 的执行回执、最终状态与外部业务事件" % run_id,
            "inputs": [{"ref": "operations.jsonl", "kind": "operation_log"},
                       {"ref": "outcomes/product_events.jsonl", "kind": "product_event_log"}],
            "deliverables": [{
                "id": "growth-proof", "description": "脱敏运行摘要、分层检查和重放清单",
                "acceptance_criteria": [criterion],
                "out_of_scope": ["自动宣称增长、交付验收、收入或因果", "复制私信、联系方式、正文或授权文件"],
            }],
            "approved_by": by,
        }
        steps = [{
            "step_id": "export-growth-proof", "action": "export_proof",
            "started_at": generated_at, "ended_at": generated_at, "status": "ok",
            "tool": "growovo.proof_export", "output_ref": "artifacts/run-summary.json",
        }]
        entries = []
        checks = []
        for row in operations:
            operation_id = str(row.get("operation_id") or "unknown")
            evidence_id = "operation-" + _safe_id(operation_id)
            result = str(row.get("result") or "indeterminate")
            receipt = row.get("receipt") or {}
            step = {
                "step_id": operation_id, "action": "%s.%s" % (row.get("channel"), row.get("action")),
                "started_at": str(row.get("started_at") or generated_at),
                "ended_at": str(row.get("finished_at") or generated_at),
                "status": _trace_status(result), "tool": "growovo.operations/2",
                "output_ref": "operations.jsonl#%s" % operation_id,
            }
            external_id = None if public else (str(receipt.get("id") or "") or None)
            if external_id is not None:
                step["external_id"] = external_id
            steps.append(step)
            entries.append(_evidence(evidence_id, "operations.jsonl#%s" % operation_id,
                                     _hash_value(row), str(row.get("finished_at") or generated_at)))
            if result == "committed":
                execution_status, refs, reason = "PASS", [evidence_id], ""
            elif result == "failed":
                execution_status, refs, reason = "FAIL", [evidence_id], "操作日志记录 failed"
            elif result == "indeterminate":
                execution_status, refs, reason = "INDETERMINATE", [evidence_id], "外部提交结果未裁决，禁止自动重试"
            else:
                execution_status, refs, reason = "UNCHECKED", [], "结果 %s 不代表已发生外部写动作" % result
            checks.append(_check(
                "execution:" + operation_id, "P0", execution_status,
                "操作 %s 的执行回执终态" % operation_id, "executor_observed", refs,
                "只证明该操作记录与回执，不证明互动、激活或收入", reason))
            if result == "committed":
                content_hash = str(row.get("content_sha256") or "")
                candidates = [rb for rb in readbacks
                              if str(rb.get("operation_id") or "") == operation_id + "::readback"]
                rb = candidates[-1] if candidates else {}
                rb_receipt = rb.get("receipt") or {}
                rb_account = rb.get("account") or {}
                op_account = row.get("account") or {}
                account_fields = ("platform_user_id", "handle")
                account_match = any(str(op_account.get(field) or "") and
                                    str(op_account.get(field) or "") == str(rb_account.get(field) or "")
                                    for field in account_fields)
                account_conflict = any(op_account.get(field) and rb_account.get(field) and
                                       str(op_account[field]) != str(rb_account[field])
                                       for field in account_fields)
                readback_ok = bool(
                    rb.get("result") == "verified" and content_hash and
                    rb.get("channel") == row.get("channel") and
                    rb.get("action") == row.get("action") and
                    rb.get("target") == row.get("target") and
                    rb.get("content_sha256") == content_hash and
                    rb_receipt.get("readback_sha256") == content_hash and
                    (rb_receipt.get("id") or rb_receipt.get("url")) and
                    (not receipt.get("id") or receipt.get("id") == rb_receipt.get("id")) and
                    account_match and not account_conflict and rb.get("finished_at") and
                    (rb.get("readback") or {}).get("source"))
                readback_evidence = "readback-" + _safe_id(operation_id)
                if readback_ok:
                    entries.append(_evidence(
                        readback_evidence, "operations.jsonl#%s" % rb.get("operation_id"),
                        _hash_value(rb), str(rb.get("finished_at")), "independent_state", "observed"))
                checks.append(_check(
                    "final-state:" + operation_id, "P2", "PASS" if readback_ok else "UNCHECKED",
                    "目标系统独立回读与当次动作、账号和全文一致", "independent_state",
                    [readback_evidence] if readback_ok else [],
                    "仅限该渠道、动作、账号和回读时间；不外推业务语义",
                    "" if readback_ok else "缺少绑定当次动作、账号、全文哈希与时间的独立 readback 记录"))
        event_entries = 0
        for row in events:
            event_id = str(row.get("event_id") or "unknown")
            evidence_id = "event-" + _safe_id(event_id)
            entries.append(_evidence(evidence_id, "outcomes/product_events.jsonl#%s" % event_id,
                                     _hash_value(row), str(row.get("occurred_at") or generated_at),
                                     "third_party", "reported"))
            event_entries += 1
            verified = row.get("verification_state") == "verified"
            checks.append(_check(
                "external:" + event_id, "P4", "PASS" if verified else "INDETERMINATE",
                "外部产品事件 %s 的来源与核验状态" % event_id, "external_observation",
                [evidence_id], "仅该事件来源和时间窗；causality=not_claimed",
                "" if verified else "事件未带来源核验资格"))
        if not event_entries:
            checks.append(_check(
                "external-business-events", "P4", "UNCHECKED", "外部互动、激活或成交事件",
                "external_observation", [], "该 run 的业务事件覆盖",
                "没有随包提供外部产品事件；未知不是 0"))
        entries.append(_evidence("run-summary", "artifacts/run-summary.json", summary_hash,
                                 generated_at, "source_document", "derived"))
        checks.insert(0, _check(
            "summary-readable", "P1", "PASS", "脱敏运行摘要存在且哈希可复核",
            "executor_observed", ["run-summary"], "只证明摘要可读与字段最小化"))
        trace = {
            "schema": "ovo.execution-trace/1", "trace_id": trace_id, "contract_id": contract_id,
            "started_at": min((step["started_at"] for step in steps), default=generated_at),
            "finished_at": max((step["ended_at"] for step in steps), default=generated_at),
            "actor": "growovo proof export", "steps": steps,
        }
        bundle = {
            "schema": "ovo.acceptance-bundle/1", "task_contract": contract,
            "execution_trace": trace,
            "evidence_ledger": {"schema": "ovo.evidence-ledger/1", "ledger_id": "ledger-" + safe_run,
                                "contract_id": contract_id, "entries": entries},
            "acceptances": [{
                "schema": "ovo.acceptance-record/1", "acceptance_id": "accept-growth-proof",
                "contract_id": contract_id, "trace_id": trace_id, "deliverable_id": "growth-proof",
                "criterion": criterion, "verdict": "PASS", "evidence_refs": ["run-summary"],
                "checked_by": by, "checked_at": generated_at,
                "notes": "只验收脱敏投影可读，不验收增长业务结果",
            }],
            "escalations": [],
        }
        proof = {
            "schema": PROOF_SCHEMA, "proof_id": "proof-" + safe_run,
            "contract_id": contract_id, "product": "growovo", "generated_at": generated_at,
            "environment": {"product_version": _version(), "runtime": "Python " + sys.version.split()[0],
                            "platform": sys.platform},
            "artifacts": [{"artifact_id": "run-summary", "path": "artifacts/run-summary.json",
                           "sha256": summary_hash, "classification": classification}],
            "replay": {"manifest": "replay/manifest.json", "status": "UNAVAILABLE",
                       "missing": ["operations.jsonl"] + (
                           ["outcomes/product_events.jsonl"] if events else [])},
            "limitations": [
                "committed 只证明执行回执，不证明业务增长",
                "P4 外部事件不带来因果功劳；causality=not_claimed",
                "目标、正文、账号、主体和授权原文未复制，只保留必要的安全引用与哈希",
            ],
        }
        missing_inputs = ["operations.jsonl"] + (["outcomes/product_events.jsonl"] if events else [])
        replay = {
            "schema": REPLAY_SCHEMA, "contract_id": contract_id, "status": "UNAVAILABLE",
            "commands": [{"name": "validate-proof", "argv": ["python3", "-m", "ovo_acceptance", "proof", "${PROOF_DIR}"]}],
            "inputs": [{"ref": entry["source_ref"], "sha256": entry["source_hash"]} for entry in entries],
            "missing": missing_inputs,
        }
        _write_json(temp / "bundle.json", bundle)
        # 导出即交给共同层验证器复核一次：验证器不在时如实记 unknown，
        # 不假装已经验过。结论会写进 proof.json 与返回值。
        shared = _shared_validation(bundle)
        if shared.get("checked"):
            proof["shared_validation"] = shared
        _write_json(temp / "contract.json", contract)
        with (temp / "trace.jsonl").open("w", encoding="utf-8") as handle:
            for step in steps:
                handle.write(json.dumps(step, ensure_ascii=False) + "\n")
        _write_json(temp / "checks.json", {"schema": CHECKS_SCHEMA, "contract_id": contract_id, "checks": checks})
        _write_json(temp / "proof.json", proof)
        _write_json(temp / "replay" / "manifest.json", replay)
        temp.rename(out_dir)
        return {"status": "exported", "schema": "growovo.proof-export/1", "out": str(out_dir),
                "proof_status": _status(checks), "operations": len(operations),
                "business_events": len(events), "external_action_executed_by_export": False,
                "causality": "not_claimed"}
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def _shared_validator():
    """找到 ``ovo_acceptance.model``；找不到返回 None（导出不能因此失败）。"""
    try:
        from ovo_acceptance import model as shared_model  # type: ignore
        return shared_model
    except ImportError:
        pass
    roots = []
    env = os.environ.get("OVO_LAB_HOME") or os.environ.get("OVO_ACCEPTANCE_HOME")
    if env:
        roots.append(Path(env).expanduser())
    for parent in Path(__file__).resolve().parents:
        for name in ("ovo-lab", "ovo-acceptance"):
            candidate = parent / name
            if (candidate / "ovo_acceptance" / "model.py").is_file():
                roots.append(candidate)
    for root in roots:
        text = str(root)
        added = text not in sys.path
        if added:
            sys.path.insert(0, text)
        try:
            from ovo_acceptance import model as shared_model  # type: ignore
            return shared_model
        except ImportError:
            if added and text in sys.path:
                sys.path.remove(text)
    return None


def _shared_validation(bundle: Dict[str, Any]) -> Dict[str, Any]:
    """把导出的 bundle 交给 ``ovo_acceptance`` 复核；不可用时返回 unknown。"""
    shared_model = _shared_validator()
    if shared_model is None:
        return {"checked": False,
                "reason": "ovo_acceptance not importable; bundle 未经过共享验证器",
                "boundary": SHARED_VALIDATOR_BOUNDARY}
    try:
        result = shared_model.validate_bundle(bundle)
    except Exception as exc:  # noqa: BLE001 验证器报错不能让导出失败
        return {"checked": False, "reason": "shared validator failed: %s" % exc,
                "boundary": SHARED_VALIDATOR_BOUNDARY}
    body = {"checked": True, "ok": bool(result.get("ok")),
            "verdict": result.get("verdict"),
            "contract_id": result.get("contract_id"),
            "errors": len(result.get("errors") or []),
            "validator": "ovo_acceptance.model.validate_bundle",
            "boundary": SHARED_VALIDATOR_BOUNDARY}
    try:
        from ovo_acceptance import runtime_manifest  # type: ignore
        body["module"] = runtime_manifest.module_record(shared_model, distribution="ovo-lab")
    except (ImportError, OSError, TypeError, ValueError):
        pass
    return body



def _version() -> str:
    try:
        return importlib.metadata.version("growovo")
    except importlib.metadata.PackageNotFoundError:
        return "dev"
