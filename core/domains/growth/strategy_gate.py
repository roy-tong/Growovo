#!/usr/bin/env python3
"""Production strategy governance, permission tiers, approval & rollback (G-04).

Owns Growovo's runtime strategy mutation guardrails:
- Fail-closed change tier classification (``suggest`` / ``reapprove`` / ``auto_safe``)
- Single-use approval consumption + revocation on rollback
- Idempotent retry (``_already_at_target`` checked before approval consumption)
- Evidence-hash deduplication & G15 suppression refusal
- Rollback verification against ``before_hash`` (never touches ``ledger.jsonl``)
- Lightweight production proposal readiness gate without importing ``ovo_eval``
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.experiments import ExperimentError

#: Strategy governance exception — aliased to ExperimentError for compatibility.
StrategyGateError = ExperimentError

TIER_SUGGEST = "suggest"
TIER_REAPPROVE = "reapprove"
TIER_AUTO_SAFE = "auto_safe"
TIERS = (TIER_SUGGEST, TIER_REAPPROVE, TIER_AUTO_SAFE)

_SUGGEST_PARAMS = frozenset({
    "target.audience", "audience", "target.queries", "queries",
    "target.koc_share", "koc_share",
    "content.mix_weights", "content.formula", "content.weights",
})
_REAPPROVE_PARAMS = frozenset({
    "channels", "channels.add", "channel.add", "channels.remove",
    "account", "account.change", "guards.account_id",
    "suppression.lift", "suppression", "dnc", "dnc.lift",
    "automation.scope", "scope", "send_scope", "actions",
    "automation.enabled", "go", "live",
})
_AUTO_SAFE_PARAMS = frozenset({
    "status", "stop", "pause", "status.stop", "status.pause",
})
_QUOTA_PARAMS = frozenset({
    "actions_per_week", "quota.actions_per_week",
    "quota.max_per_day", "daily_cap", "quota.daily_cap",
})


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _sha(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _norm(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _norm(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def strategy_view(data: Dict[str, Any]) -> Dict[str, Any]:
    """策略只读快照：只有这些字段变化才算「换了策略」。"""
    plan = data.get("plan") if isinstance(data.get("plan"), dict) else {}
    quota = data.get("quota") if isinstance(data.get("quota"), dict) else {}
    guards = data.get("guards") if isinstance(data.get("guards"), dict) else {}
    content = data.get("content") if isinstance(data.get("content"), dict) else {}
    automation = data.get("automation") if isinstance(data.get("automation"), dict) else {}
    return {
        "id": _text(data.get("id")),
        "channels": sorted(str(c) for c in data.get("channels") or []),
        "actions": sorted(str(a) for a in data.get("actions") or []),
        "plan_actions_per_week": _norm(plan.get("actions_per_week")),
        "quota": {
            "actions_per_week": _norm(quota.get("actions_per_week")),
            "action_weights": _norm(quota.get("action_weights") or {}),
            "max_per_day": _norm(quota.get("max_per_day")),
        },
        "account": _text(guards.get("account_id")),
        "growth_strategy": _norm(data.get("growth_strategy") or {}),
        "content_weights": _norm(content.get("formula_weights") or {}),
        "content_formula": _text(content.get("formula")),
        "targeting": _norm(data.get("targeting") or {}),
        "automation_scope": _norm(automation.get("scope") or {}),
        "windows": _norm(data.get("windows") or {}),
    }


def strategy_hash(data: Dict[str, Any]) -> str:
    return _sha(strategy_view(data))


def change_sha256(change: Dict[str, Any]) -> str:
    """一项改动的指纹：参数 + 改前 + 改后。批准绑定它，改一项就失效。"""
    change = change if isinstance(change, dict) else {}
    return _sha({"param": _text(change.get("param")),
                 "from": _norm(change.get("from")), "to": _norm(change.get("to"))})


def _rebuild_briefs(data: Dict[str, Any]) -> None:
    briefs = (data.get("supply") or {}).get("briefs")
    if not briefs:
        return
    from core import grow_content
    weights = (data.get("content") or {}).get("formula_weights")
    family = _text((data.get("goal") or {}).get("family"))
    data.setdefault("supply", {})["briefs"] = [
        grow_content.enrich_brief(
            {k: v for k, v in brief.items() if k not in ("formulas", "mix", "rules")},
            goal_family=family, formula_weights=weights)
        for brief in briefs]


def _restore_view(data: Dict[str, Any], view: Dict[str, Any]) -> None:
    """把策略面恢复到快照（不碰状态、账本、外部动作）。"""
    data["channels"] = list(view.get("channels") or [])
    data["actions"] = list(view.get("actions") or [])
    data.setdefault("plan", {})["actions_per_week"] = view.get("plan_actions_per_week")
    quota = data.setdefault("quota", {})
    qv = view.get("quota") or {}
    quota["actions_per_week"] = qv.get("actions_per_week")
    quota["action_weights"] = copy.deepcopy(qv.get("action_weights") or {})
    if qv.get("max_per_day") is None:
        quota.pop("max_per_day", None)
    else:
        quota["max_per_day"] = qv["max_per_day"]
    data.setdefault("guards", {})["account_id"] = _text(view.get("account"))
    data["growth_strategy"] = copy.deepcopy(view.get("growth_strategy") or {})
    content = data.setdefault("content", {})
    content["formula_weights"] = copy.deepcopy(view.get("content_weights") or {})
    if view.get("content_formula"):
        content["formula"] = view["content_formula"]
    else:
        content.pop("formula", None)
    data["targeting"] = copy.deepcopy(view.get("targeting") or {})
    automation = data.setdefault("automation", {})
    if view.get("automation_scope"):
        automation["scope"] = copy.deepcopy(view["automation_scope"])
    else:
        automation.pop("scope", None)
    data["windows"] = copy.deepcopy(view.get("windows") or {})
    _rebuild_briefs(data)


def classify_change(change: Dict[str, Any]) -> Dict[str, Any]:
    """判定一项策略改动的权限等级。未知参数按高风险处理（fail closed）。"""
    change = change if isinstance(change, dict) else {}
    param = _text(change.get("param"))
    if not param:
        raise StrategyGateError("改动必须写 param（改什么）")
    before, after = _number(change.get("from")), _number(change.get("to"))

    def result(tier: str, direction: str, reason: str) -> Dict[str, Any]:
        return {
            "param": param, "tier": tier, "direction": direction,
            "requires_human_reapproval": tier == TIER_REAPPROVE,
            "auto_allowed_on_extreme_failure": tier == TIER_AUTO_SAFE
            or (tier == TIER_SUGGEST and param in _QUOTA_PARAMS and direction == "decrease"),
            "reason": reason,
        }

    if param in _AUTO_SAFE_PARAMS:
        return result(TIER_AUTO_SAFE, "stop", "停机/暂停属于安全动作：极端失败可自动执行")
    if param in _QUOTA_PARAMS:
        if before is not None and after is not None and after <= before:
            return result(TIER_SUGGEST, "decrease",
                          "减少配额是低风险方向：Agent 可建议，极端失败可自动执行")
        return result(TIER_REAPPROVE, "increase",
                      "增加单日/单周上限会扩大外部动作量：必须重新人审")
    if param in _REAPPROVE_PARAMS:
        return result(TIER_REAPPROVE, "change",
                      "扩渠道/换账号/解除抑制/改自动发送范围属于权限变更：必须重新人审")
    if param in _SUGGEST_PARAMS:
        return result(TIER_SUGGEST, "change",
                      "受众/查询词/文案公式属于低风险调整：Agent 可以建议，由人决定")
    return result(TIER_REAPPROVE, "change",
                  "未登记的改动参数按高风险处理：必须重新人审（fail closed）")


def _approval_key(record: Dict[str, Any]) -> Tuple[str, str, str, str]:
    return (_text(record.get("change_sha256")), _text(record.get("before_hash")),
            _text(record.get("by")), _text(record.get("at")))


def _find_approval(data: Dict[str, Any], change: Dict[str, Any],
                   approval: Optional[Dict[str, Any]],
                   before_hash: str) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """批准必须匹配改动 + 改前 hash，并且没有被消费/回滚作废。"""
    target = change_sha256(change)
    stored = [r for r in (data.get("change_approvals") or []) if isinstance(r, dict)]
    stored_keys = {_approval_key(r) for r in stored}
    records: List[Dict[str, Any]] = []
    if isinstance(approval, dict) and _approval_key(approval) not in stored_keys:
        records.append(approval)
    records.extend(stored)
    stale = consumed = revoked = False
    for rec in reversed(records):
        if _text(rec.get("change_sha256")) != target or not _text(rec.get("by")):
            continue
        if _text(rec.get("consumed_at")):
            consumed = True
            continue
        if _text(rec.get("revoked_by_rollback")):
            revoked = True
            continue
        if _text(rec.get("before_hash")) != before_hash:
            stale = True
            continue
        return True, rec, ""
    if consumed:
        return False, None, "批准已被消费：每次升权都要重新批准（同一份批准不能复用）"
    if revoked:
        return False, None, "批准已被回滚作废：回滚后重新批准才能再升权"
    if stale:
        return False, None, "批准已失效：策略在批准之后变过，需要按当前策略重新批准"
    return False, None, "这项改动还没有人审批准：先 mkt grow change approve 再应用"


def _consume_approval(data: Dict[str, Any], record: Dict[str, Any],
                      change_id: str, by: str) -> None:
    stamp = {"consumed_at": _now(), "consumed_by_change": change_id,
             "consumed_by": _text(by) or "human"}
    target_key = _approval_key(record)
    for stored in data.get("change_approvals") or []:
        if isinstance(stored, dict) and _approval_key(stored) == target_key:
            stored.update(stamp)
            return
    record.update(stamp)


def approve_change(data: Dict[str, Any], change: Dict[str, Any], *,
                   by: str, on: str = "", note: str = "") -> Dict[str, Any]:
    """记录一次人审批准（append-only）。只批准，不应用。"""
    if not _text(by):
        raise StrategyGateError(
            "批准必须署名（by）：机器不能替人背书，Agent 自报的 approved_by 不算")
    info = classify_change(change)
    record = {
        "at": _now(), "on": on or date.today().isoformat(),
        "by": _text(by), "note": _text(note),
        "param": info["param"], "tier": info["tier"],
        "change_sha256": change_sha256(change), "before_hash": strategy_hash(data),
        "summary": _text(change.get("detail"))
        or f"{info['param']}：{change.get('from')} → {change.get('to')}",
    }
    data.setdefault("change_approvals", []).append(record)
    return record


def _next_change_id(data: Dict[str, Any]) -> str:
    return "chg-%04d" % (len(data.get("strategy_changes") or []) + 1)


def _apply_one(data: Dict[str, Any], change: Dict[str, Any]) -> Tuple[bool, str]:
    """执行一项策略改动的落点。返回 (是否改动, 需要人工完成的事项)。"""
    param, target = _text(change.get("param")), change.get("to")
    if param in _QUOTA_PARAMS or param == "actions_per_week":
        value = _number(target)
        if value is None:
            return False, ""
        if param in ("quota.max_per_day", "daily_cap", "quota.daily_cap"):
            data.setdefault("quota", {})["max_per_day"] = int(value)
            return True, ""
        value = max(1, int(value))
        data.setdefault("plan", {})["actions_per_week"] = value
        data.setdefault("quota", {})["actions_per_week"] = value
        return True, ""
    if param == "channels":
        data["channels"] = [str(c) for c in (target or [])]
        return True, ""
    if param in ("channels.add", "channel.add"):
        channels = [str(c) for c in (data.get("channels") or [])]
        add = target if isinstance(target, (list, tuple)) else [target]
        for ch in add:
            ch = _text(ch)
            if ch and ch not in channels:
                channels.append(ch)
        data["channels"] = channels
        return True, ""
    if param in ("account", "account.change", "guards.account_id"):
        data.setdefault("guards", {})["account_id"] = _text(target)
        return True, ""
    if param in ("suppression", "suppression.lift", "dnc", "dnc.lift"):
        return False, ("解除抑制必须由人在 contacts.jsonl / suppress.txt 里操作；"
                       "本模块不会自动解除 DNC（批准记录已留存）")
    if param in ("automation.scope", "scope", "send_scope"):
        data.setdefault("automation", {})["scope"] = copy.deepcopy(target)
        return True, ""
    if param in ("automation.enabled", "go", "live"):
        data.setdefault("automation", {})["enabled"] = bool(target)
        return True, ""
    if param in ("target.audience", "audience"):
        data.setdefault("targeting", {})["audience"] = _text(target)
        return True, ""
    if param in ("target.queries", "queries"):
        queries = target if isinstance(target, (list, tuple)) else [target]
        data.setdefault("targeting", {})["queries"] = [_text(q) for q in queries if _text(q)]
        return True, ""
    if param in ("target.koc_share", "koc_share"):
        raw = target.get("koc_share") if isinstance(target, dict) else target
        share = _number(raw)
        if share is None:
            return False, ""
        data.setdefault("growth_strategy", {})["koc_share_target"] = max(0.3, min(0.9, float(share)))
        return True, ""
    if param == "content.formula":
        data.setdefault("content", {})["formula"] = _text(target)
        return True, ""
    if param in ("content.mix_weights", "content.weights"):
        payload = target if isinstance(target, dict) else {}
        boost, reduce = _text(payload.get("boost")), _text(payload.get("reduce"))
        if not boost or not reduce:
            return False, ""
        from core import grow_content
        content = data.setdefault("content", {})
        content["formula_weights"] = grow_content.apply_weights(
            content.get("formula_weights"), boost=boost, reduce=reduce)
        _rebuild_briefs(data)
        return True, ""
    if param in _AUTO_SAFE_PARAMS:
        data["status"] = "paused"
        return True, ""
    return False, f"{param} 没有自动落点：批准记录已留存，请在对应配置里人工执行"


def _already_at_target(data: Dict[str, Any], change: Dict[str, Any]) -> bool:
    probe = copy.deepcopy(data)
    mutated, manual = _apply_one(probe, change)
    return (not manual) and mutated and strategy_hash(probe) == strategy_hash(data)


def apply_changes(data: Dict[str, Any], changes: Sequence[Dict[str, Any]], *,
                  actor: str, evidence_hash: str = "",
                  approval: Optional[Dict[str, Any]] = None,
                  extreme_failure: bool = False, by: str = "",
                  on: str = "", note: str = "") -> Dict[str, Any]:
    """按权限分级应用策略改动；不满足条件的一律 held（不改任何字段）。"""
    if actor not in ("agent", "human"):
        raise StrategyGateError("actor 只允许 agent / human（谁在改策略）")
    data = data if isinstance(data, dict) else {}
    before_hash = strategy_hash(data)
    if evidence_hash and evidence_hash in (data.get("applied_evidence") or []):
        return {
            "applied": [], "held": [], "manual_actions": [], "no_op": True,
            "reason": "evidence_already_applied", "evidence_hash": evidence_hash,
            "before_hash": before_hash, "after_hash": before_hash,
            "status": "no_op", "suggestion_only": False, "next_actor": None,
        }

    applied, held, already, manual = [], [], [], []
    for change in changes or []:
        if not isinstance(change, dict):
            continue
        info = classify_change(change)
        csha = change_sha256(change)
        if _already_at_target(data, change):
            already.append({"change": change, "tier": info["tier"],
                            "change_sha256": csha, "detail": "目标值已等于 to，策略 hash 未变"})
            continue
        allowed, reason_code, detail, used_approval = False, None, "", None
        if actor == "agent":
            if info["auto_allowed_on_extreme_failure"] and extreme_failure:
                allowed = True
            elif info["auto_allowed_on_extreme_failure"]:
                reason_code, detail = "POLICY_DENIED", "自动停机/减量只在极端失败时执行；平时仍需人决定"
            elif info["tier"] == TIER_REAPPROVE:
                reason_code, detail = "POLICY_DENIED", "Agent 不能申请升权；请把改动交给人审"
            else:
                detail = "Agent 只能建议：改动等人工决定后才会生效"
            if not allowed:
                held.append({"change": change, "tier": info["tier"], "reason_code": reason_code,
                             "detail": detail, "change_sha256": csha, "next_actor": "human"})
                continue
        else:
            if info["tier"] == TIER_REAPPROVE:
                ok, rec, why = _find_approval(data, change, approval, before_hash)
                if ok:
                    allowed, used_approval = True, rec
                    detail = "人审批准：" + _text((rec or {}).get("by"))
                else:
                    reason_code, detail = "REVIEW_REQUIRED", why
            else:
                allowed = True
        if not allowed:
            held.append({"change": change, "tier": info["tier"],
                         "reason_code": reason_code or "REVIEW_REQUIRED",
                         "detail": detail, "change_sha256": csha, "next_actor": "human"})
            continue

        change_before_view = copy.deepcopy(strategy_view(data))
        change_before_hash = strategy_hash(data)
        mutated, manual_note = _apply_one(data, change)
        if manual_note:
            manual.append(manual_note)
        if not mutated:
            held.append({"change": change, "tier": info["tier"], "reason_code": "REVIEW_REQUIRED",
                         "detail": manual_note or "这项改动没有自动落点，必须人工执行",
                         "change_sha256": csha, "next_actor": "human"})
            continue
        after_hash = strategy_hash(data)
        record = {
            "change_id": _next_change_id(data),
            "kind": ("auto_safety" if actor != "human"
                     else ("reapproval" if info["tier"] == TIER_REAPPROVE else "decision")),
            "at": _now(), "on": on or date.today().isoformat(),
            "by": _text(by) or actor, "actor": actor,
            "param": info["param"], "tier": info["tier"],
            "from": _norm(change.get("from")), "to": _norm(change.get("to")),
            "detail": _text(change.get("detail")), "evidence_hash": evidence_hash,
            "before_hash": change_before_hash, "after_hash": after_hash,
            "before": change_before_view, "after": copy.deepcopy(strategy_view(data)),
            "approved_by": _text(by) if actor == "human" else "",
            "external_actions_changed": False,
        }
        if used_approval is not None:
            _consume_approval(data, used_approval, record["change_id"], _text(by) or actor)
        data.setdefault("strategy_changes", []).append(record)
        data.setdefault("adjustments", []).append({
            "on": record["on"], "kind": record["kind"], "param": record["param"],
            "from": record["from"], "to": record["to"], "detail": record["detail"],
            "rollback": change.get("rollback", change_before_view.get("plan_actions_per_week")),
            "change_id": record["change_id"], "before_hash": record["before_hash"],
            "after_hash": record["after_hash"],
        })
        applied.append(dict(change, change_id=record["change_id"],
                            before_hash=record["before_hash"], after_hash=record["after_hash"]))
        if evidence_hash:
            data.setdefault("applied_evidence", []).append(evidence_hash)

    after_hash = strategy_hash(data)
    just_duplicates = bool(already) and not applied and not held
    status = ("no_op" if just_duplicates else
              ("no_change" if not applied and not held else
               ("needs_review" if held and not applied else
                ("partial" if held else "applied"))))
    return {
        "applied": applied, "held": held, "manual_actions": manual,
        "already_applied": already, "no_op": just_duplicates,
        "reason": "already_applied" if just_duplicates else "",
        "evidence_hash": evidence_hash, "before_hash": before_hash,
        "after_hash": after_hash, "status": status,
        "suggestion_only": actor == "agent" and bool(held),
        "next_actor": "human" if held else None,
    }


def record_auto_reduce(data: Dict[str, Any], *, param: str, from_value: int,
                       to_value: int, reason: str, on: str = "") -> Dict[str, Any]:
    """极端失败/账号健康触发的自动减量：只允许向下，永不升权。"""
    if int(to_value) >= int(from_value):
        raise StrategyGateError("自动减量只能把配额调低；自动升权一律拒绝（G-04）")
    outcome = apply_changes(
        data, [{"param": param, "from": int(from_value), "to": int(to_value), "detail": reason}],
        actor="agent", extreme_failure=True, by="system", on=on)
    if not outcome["applied"]:
        raise StrategyGateError(
            "自动减量没有落地：" + "；".join(h.get("detail", "") for h in outcome["held"]))
    return outcome["applied"][0]


def guard_extreme_failure(data: Dict[str, Any], *, failed: int = 0,
                          indeterminate: int = 0, zero_interaction_days: int = 0,
                          on: str = "") -> Dict[str, Any]:
    """极端失败守卫：只允许停机（或先减量），永不自动升权。"""
    failed, indeterminate, zero = int(failed or 0), int(indeterminate or 0), int(zero_interaction_days or 0)
    reasons: List[str] = []
    if failed + indeterminate >= 3:
        reasons.append(f"失败/未知回执 {failed + indeterminate} 次：先停机，人工裁决后再继续")
    if zero >= 3:
        reasons.append(f"连续 {zero} 天零互动：先停机复审内容与目标人群")
    if not reasons:
        return {"action": "none", "reason": "", "applied": False, "external_actions_unchanged": True}
    data["status"] = "paused"
    view = copy.deepcopy(strategy_view(data))
    h = strategy_hash(data)
    record = {
        "change_id": _next_change_id(data), "kind": "auto_stop", "at": _now(),
        "on": on or date.today().isoformat(), "by": "system", "actor": "system",
        "param": "status", "tier": TIER_AUTO_SAFE, "from": "active", "to": "paused",
        "detail": "；".join(reasons), "evidence_hash": "", "before_hash": h, "after_hash": h,
        "before": view, "after": copy.deepcopy(view), "external_actions_changed": False,
    }
    data.setdefault("strategy_changes", []).append(record)
    return {"action": "stop", "reason": "；".join(reasons), "applied": True,
            "record": record, "external_actions_unchanged": True, "auto_allowed": True}


def _eligible_rollback(data: Dict[str, Any], change_id: str) -> Optional[Dict[str, Any]]:
    records = [r for r in (data.get("strategy_changes") or []) if isinstance(r, dict)]
    if change_id:
        for record in reversed(records):
            if _text(record.get("change_id")) == change_id:
                return None if _text(record.get("kind")) == "rollback" else record
        return None
    if not records:
        return None
    last = records[-1]
    if _text(last.get("kind")) in ("rollback", "auto_safety", "auto_stop"):
        return None
    return None if _text(last.get("param")) in _AUTO_SAFE_PARAMS else last


def rollback_changes(data: Dict[str, Any], *, by: str, on: str = "",
                     change_id: str = "", note: str = "") -> Dict[str, Any]:
    """恢复前一份策略快照。只改策略面，不撤销已发外部动作、不删历史。"""
    data = data if isinstance(data, dict) else {}
    if not _text(by):
        raise StrategyGateError("回滚必须署名（by）：撤销是人对策略的决定，不能匿名")
    target = _eligible_rollback(data, _text(change_id))
    reversed_ids = {_text(r.get("reverses")) for r in (data.get("strategy_changes") or [])
                    if isinstance(r, dict) and _text(r.get("kind")) == "rollback"}
    if target is not None and _text(target.get("change_id")) in reversed_ids:
        return {"rolled_back": False, "external_actions_unchanged": True, "record": None,
                "reason": "这项改动已被回滚过：不能重复回滚；要重新升权请重新批准"}
    if target is None:
        return {"rolled_back": False, "external_actions_unchanged": True, "record": None,
                "reason": "没有可撤销的人工策略改动（最近一次是自动安全动作、回滚，或根本没有改动）"}
    current_view, current_hash = copy.deepcopy(strategy_view(data)), strategy_hash(data)
    candidate = copy.deepcopy(data)
    _restore_view(candidate, target.get("before") or {})
    restored_hash = strategy_hash(candidate)
    expected = _text(target.get("before_hash"))
    if expected and restored_hash != expected:
        return {"rolled_back": False, "external_actions_unchanged": True, "record": None,
                "reason": ("策略面已被外部改动，无法精确恢复到上一份批准策略；"
                           "请人工核对后重做，不要用一个错位的 hash 冒充回滚")}
    data.clear()
    data.update(candidate)
    record = {
        "change_id": _next_change_id(data), "kind": "rollback", "at": _now(),
        "on": on or date.today().isoformat(), "by": _text(by), "actor": "human",
        "param": _text(target.get("param")), "tier": "rollback",
        "from": current_hash, "to": restored_hash, "reverses": _text(target.get("change_id")),
        "detail": _text(note) or f"撤销 {target.get('change_id')}，恢复前一份策略",
        "evidence_hash": "", "before_hash": current_hash, "after_hash": restored_hash,
        "before": current_view, "after": copy.deepcopy(strategy_view(data)),
        "external_actions_changed": False,
    }
    for rec in data.get("change_approvals") or []:
        if not isinstance(rec, dict) or _text(rec.get("consumed_at")):
            continue
        if _text(rec.get("before_hash")) != restored_hash:
            continue
        if _text(rec.get("at")) > _text(record.get("at")):
            continue
        rec["revoked_by_rollback"] = record["change_id"]
        rec["revoked_at"] = record.get("at")
    data.setdefault("strategy_changes", []).append(record)
    return {"rolled_back": True, "from_hash": current_hash, "restored_hash": restored_hash,
            "record": record, "external_actions_unchanged": True, "reason": ""}


def evaluate_proposal_readiness(proposal: Dict[str, Any], *,
                                min_sample: int = 3) -> Dict[str, Any]:
    """Deterministic production gate for learning proposals (no ovo_eval import)."""
    proposal = proposal if isinstance(proposal, dict) else {}
    existing = proposal.get("assessment")
    if isinstance(existing, dict) and "can_optimize" in existing:
        return dict(existing)
    sample = int(proposal.get("sample") or 0)
    declared_min = proposal.get("min_sample_declared")
    review_required = bool(proposal.get("review_required"))
    review_reasons = list(proposal.get("review_reasons") or [])
    if sample <= 0:
        mode, can_optimize = "no_data", False
        next_action = "没有样本也没有来源：先采集帖子指标或业务事件；不自动优化，也不写「效果为 0」"
    elif sample < min_sample:
        mode, can_optimize = "insufficient", False
        next_action = f"有效样本 {sample} 条 < {min_sample}：继续采集，不自动优化"
    elif review_required:
        mode, can_optimize = "exploration", False
        next_action = "先复审：" + ("；".join(review_reasons) or "需要人工复审")
    else:
        mode, can_optimize = "exploration", True
        next_action = (
            f"样本 {sample} < 预声明 {declared_min}：只做探索性调整，不宣称策略胜出"
            if declared_min and sample < int(declared_min)
            else "无随机分组：只能做描述性前后对照，不宣称策略胜出")
    return {
        "analysis_mode": mode, "sample": sample,
        "declared_min": int(declared_min) if declared_min else None,
        "randomized": False, "can_optimize": bool(can_optimize),
        "can_claim_winner": False, "can_claim_causality": False,
        "review_required": review_required, "review_reasons": review_reasons,
        "next_action": next_action,
    }
