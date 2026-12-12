"""Safe recovery: arm, resume and reconciliation gates"""
from __future__ import annotations

from .grow_runbook_common import (
    Any,
    C01_ERROR_CODES,
    Callable,
    DEFAULT_ACTIONS_PER_WEEK,
    DEFAULT_TARGET,
    Dict,
    List,
    Optional,
    Path,
    RunbookError,
    STEP_STATES,
    Sequence,
    TASK_RESULT_HEADLINES,
    TASK_RESULT_NEXT_STEPS,
    TASK_RESULT_STATUSES,
    Tuple,
    _DELEGATION_STATE,
    _MATRIX_BY_CODE,
    _PREVIEW_ANGLES,
    _PREVIEW_FORMULAS,
    _STATE_LABELS,
    _auto_channels,
    _auto_hint,
    _belongs,
    _channel_actions,
    _facts_state,
    _identity_state,
    _incident_id,
    _load_run,
    _login_state,
    _matrix,
    _now,
    _parse_day,
    _policy_state,
    _preview_candidates,
    _risk_block,
    _slug,
    _step,
    _text,
    _today,
    date,
    datetime,
    delivery_plan,
    json,
    re,
    run_path_for,
)
from .grow_runbook_status import _read_ledger, _scan, list_incidents

def _resolved_ledger_record(data_dir, run_id: str, incident_id: str
                            ) -> Optional[Dict[str, Any]]:
    """事件已从列表消失时，按稳定 ID 找回它（对应账本行必须已裁决）。"""
    from core.ledger import Ledger
    ledger = Ledger(Path(data_dir) / "ledger.jsonl")
    try:
        resolved = {r.get("ref"): r for r in ledger.all() if r.get("ref")}
        raw = ledger._raw()
    except Exception:  # noqa: BLE001
        return None
    for rec in raw:
        if _text(rec.get("result")) != "indeterminate":
            continue
        if not _belongs(_text(rec.get("campaign")), run_id):
            continue
        key = _text(rec.get("ref")) or f"{rec.get('ts')}|{rec.get('target')}"
        if _incident_id(run_id, "indeterminate_external_action", key) != incident_id:
            continue
        current = resolved.get(rec.get("ref")) or rec
        return {
            "event_id": incident_id, "kind": "indeterminate_external_action",
            "title": _matrix("indeterminate_external_action")["title"],
            "severity": "blocking", "status": "resolved",
            "detail": "外部动作已人工裁决",
            "recovery": "已裁决", "next_command": "",
            "error_code": "INDETERMINATE_EXTERNAL_ACTION",
            "blocks_auto_retry": True,
            "evidence": {"ref": rec.get("ref"),
                         "result": _text(current.get("result")),
                         "resolved_by": _text(current.get("resolved_by"))},
            "detected_at": _text(rec.get("ts")) or _now(),
        }
    return None

def _require_resolution(data_dir, incident: Dict[str, Any]) -> None:
    ref = _text((incident.get("evidence") or {}).get("ref"))
    from core.ledger import Ledger
    ledger = Ledger(Path(data_dir) / "ledger.jsonl")
    try:
        rows = ledger.all()
    except Exception as exc:  # noqa: BLE001
        raise RunbookError("INTERNAL_ERROR",
                           f"账本读不了，无法确认裁决：{exc}") from exc
    for rec in rows:
        if ref and _text(rec.get("ref")) == ref:
            if _text(rec.get("result")) != "indeterminate" and _text(
                    rec.get("resolved_by")):
                return
            break
    raise RunbookError(
        "INDETERMINATE_EXTERNAL_ACTION",
        ("这条外部动作结果未知，未裁决前不能恢复，也不能重试。先人工核对平台后台："
         f"mkt ledger resolve {ref} --result committed|failed --by <谁> "
         "--note <依据>；账本裁决后再"
         f"mkt grow resume <id> --after-reconciliation {incident['event_id']} "
         "--by <operator>"))

def blocking_incidents(data_dir, run_path=None, *, on: Optional[str] = None):
    """arm/resume 共用的阻塞清单：只有 blocking 才拦，warning 不拦。"""
    report = list_incidents(data_dir, run_path, on=on)
    return [row for row in report["incidents"]
            if row.get("severity") == "blocking" and not row.get("resolved")]

def arm_run(data_dir, run_path, *, by: str = "", on: Optional[str] = None
            ) -> Dict[str, Any]:
    """显式人工开闸：署名 + 有效授权 + 无 blocking 告警，缺一不可。

    与 resume 分开：arm 不消费 indeterminate，也不改任何事件；它只是把
    ready_to_arm/未开闸的 run 推到 active，并留下谁在何时按下的记录。
    """
    from core.grow_v2 import GrowRunV2
    operator = _text(by)
    if not operator:
        raise RunbookError(
            "AUTH_REQUIRED",
            "arm 必须带 --by <operator> 署名；开闸是人的决定，Agent 不能自签")
    run = GrowRunV2(Path(run_path))
    data = run.load()
    blocking = blocking_incidents(data_dir, Path(run_path), on=on)
    if blocking:
        first = blocking[0]
        details = "；".join(
            f"{row['event_id']} {row['title']}（{row['recovery']}）"
            for row in blocking[:3])
        raise RunbookError(
            first.get("error_code") or "REVIEW_REQUIRED",
            f"还有 {len(blocking)} 条阻塞告警，不能开闸：{details}")
    return run.arm(by=operator, data_dir=Path(data_dir))

def resume_run(data_dir, run_path, *, by: str = "", note: str = "",
               after_reconciliation: str = "", on: Optional[str] = None
               ) -> Dict[str, Any]:
    """resume 的唯一入口：默认路径也必须先过 indeterminate/blocking 扫描。

    - 带 --after-reconciliation：走人工核对路径（要求该事件已 resolved）；
    - 不带：先看有没有 blocking 告警；有就拒绝并给出下一步，不碰 status；
    - 只有干净（warning 可留）才回到 active。
    """
    if _text(after_reconciliation):
        return resume_after_reconciliation(
            data_dir, run_path, after_reconciliation, by=by, note=note)
    from core.grow_v2 import GrowRunV2
    operator = _text(by)
    if not operator:
        raise RunbookError(
            "AUTH_REQUIRED", "resume 必须署名（--by）：恢复是人的决定")
    run = GrowRunV2(Path(run_path))
    data = run.load()
    if data.get("status") not in ("needs_attention", "paused"):
        return {"resumed": False, "status": data.get("status"),
                "reason": "当前状态不需要恢复"}
    blocking = blocking_incidents(data_dir, Path(run_path), on=on)
    if blocking:
        first = blocking[0]
        code = first.get("error_code") or "REVIEW_REQUIRED"
        details = "；".join(
            f"{row['event_id']} {row['title']}（{row['recovery']}）"
            for row in blocking[:3])
        hint = (f"mkt grow resume {data.get('id')} --after-reconciliation "
                f"{first['event_id']} --by <operator> --note <依据>")
        next_step = _text(first.get("next_command"))
        raise RunbookError(
            code,
            f"还有 {len(blocking)} 条阻塞告警，不能恢复：{details}。"
            f"先执行：{next_step or hint}；核对后再 {hint}")
    out = run.resume(note=note, by=operator)
    return {"resumed": True, "status": out.get("status"),
            "go": out.get("go"), "run": out.get("id"),
            "note": "警告级告警不拦恢复；暂停闸与执行门照旧生效"}

def resume_after_reconciliation(data_dir, run_path=None, incident_id: str = "",
                                *, by: str, run_id: str = "", note: str = "",
                                now: Optional[str] = None) -> Dict[str, Any]:
    """恢复 needs_attention/paused 的 run；indeterminate 必须先有裁决记录。"""
    from core.grow_v2 import GrowRunV2

    data_dir = Path(data_dir)
    by = _text(by)
    if not by:
        raise RunbookError("INPUT_REQUIRED",
                           "恢复必须由人署名（--by）：机器不能替人确认外部动作")
    incident_id = _text(incident_id)
    if not incident_id:
        raise RunbookError(
            "INPUT_REQUIRED",
            "resume 需要 --after-reconciliation <事件 ID>：先 mkt grow incident "
            "<run> --list 拿到 INC-…")
    run, data = _load_run(data_dir, run_path, run_id)
    status = _text(data.get("status"))
    if status not in ("needs_attention", "paused"):
        return {"resumed": False, "status": status, "incident": None,
                "reason": f"当前 status={status}，不需要恢复"}
    scan = _scan(data_dir, run.path, now=now)
    incidents = scan["incidents"]
    target = next((i for i in incidents if i["event_id"] == incident_id), None)
    if target is None:
        target = _resolved_ledger_record(data_dir, _text(data.get("id")),
                                         incident_id)
        if target is None:
            raise RunbookError(
                "INPUT_REQUIRED",
                f"没有这个事件 ID：{incident_id}；先 mkt grow incident "
                f"{_text(data.get('id'))} --list 确认")
    elif target.get("blocks_auto_retry"):
        _require_resolution(data_dir, target)
    elif target.get("severity") == "blocking":
        raise RunbookError(
            target["error_code"],
            f"{target['title']} 还没处理：{target['recovery']}")
    remaining = [i for i in incidents
                 if i.get("severity") == "blocking"
                 and i["event_id"] != incident_id]
    if remaining:
        other = remaining[0]
        raise RunbookError(
            "REVIEW_REQUIRED",
            f"还有未处理的阻断告警 {other['event_id']}（{other['title']}）："
            f"先处理它：{other['next_command']}")
    data["status"] = "active"
    data.setdefault("history", []).append({
        "at": _today(), "kind": "resume", "by": by,
        "note": _text(note)[:300] or "人工核对后恢复",
        "after_reconciliation": incident_id})
    run.save(data)
    return {"resumed": True, "status": "active", "incident": target,
            "next_action": "已恢复 active；暂停总闸与执行门禁照旧生效",
            "external_actions_unchanged": True}

def render_incidents(report: Dict[str, Any]) -> str:
    incidents = report.get("incidents") or []
    lines = [f"# 运行告警 · {report.get('run')}（{len(incidents)} 条）", ""]
    if not incidents:
        lines.append("没有告警。")
        return "\n".join(lines)
    for incident in incidents:
        lines.append(f"- {incident['event_id']}｜{incident['title']}"
                     f"｜{incident['severity']}")
        lines.append(f"  详情：{incident['detail']}")
        lines.append(f"  恢复建议：{incident['recovery']}")
        if incident.get("next_command"):
            lines.append(f"  命令：{incident['next_command']}")
    return "\n".join(lines)

def render_status(explain: Dict[str, Any]) -> str:
    quota = explain.get("quota_remaining") or {}
    goal = explain.get("goal_status") or {}
    result = explain.get("task_result") or {}
    status = str(result.get("status") or "unable_to_complete")
    headlines = TASK_RESULT_HEADLINES
    lines = [
        f"# 增长业务汇报 · {explain.get('run')}",
        "",
        "## 业务结果",
        headlines[status],
        f"- 目标进展：{goal.get('target_text') or goal.get('metric') or '未设置'}；"
        f"当前 {goal.get('current') if goal.get('current') is not None else '暂时无法判断'}",
        f"- 今日运营：计划 {quota.get('planned', 0)} 项，已确认完成 {quota.get('used', 0)} 项，"
        f"剩余 {quota.get('remaining', 0)} 项",
    ]
    completed = result.get("completed") or []
    if completed:
        lines.extend(f"- {row}" for row in completed)
    else:
        lines.append("- 今天还没有已确认的运营成果；计划不会被视为业务结果。")

    missing = result.get("missing_conditions") or []
    if missing:
        lines += ["", "## 尚未完成"]
        messages = []
        for row in missing:
            code = str(row.get("code") or "")
            if code == "PRODUCT_EVENT_SOURCE_MISSING":
                text = "激活与留存暂时无法判断；这不影响其他运营工作继续推进。"
            elif code == "CONTENT_SUPPLY_GAP":
                text = "部分内容还需要准备；不会为了补齐数量重复使用过期内容。"
            elif code == "INDETERMINATE_EXTERNAL_ACTION":
                text = "有外部动作结果未知；先核对平台结果，不重复发送。"
            elif code == "AUTH_REQUIRED":
                text = "需要确认本次运营授权范围。"
            elif code == "INPUT_REQUIRED":
                text = "需要补齐产品资料、账号或授权。"
            elif code == "REVIEW_REQUIRED":
                text = "需要确认是否恢复这项运营委托。"
            else:
                text = "部分运营条件尚未满足；已确认的成果不受影响。"
            if text not in messages:
                messages.append(text)
        lines.extend(f"- {row}" for row in messages)

    next_steps = TASK_RESULT_NEXT_STEPS
    lines += ["", "## 下一步", next_steps[status]]
    if not result.get("user_decision_required") and status not in ("waiting_external", "needs_decision"):
        lines += ["", "当前没有需要你处理的经营决策。"]
    lines += ["", f"业务过程、技术状态与恢复入口：`mkt grow status {explain.get('run')} --explain --json`", ""]
    return "\n".join(lines)
