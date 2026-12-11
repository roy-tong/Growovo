"""Business-first facade over the existing Growth Service and growth cycle state."""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
from pathlib import Path

from core import growth_intake, growth_lifecycle, growth_runtime, growth_service


MANDATE_SCHEMA = "growovo.business-mandate/1"
STATUS_SCHEMA = "growovo.business-status/1"
DIAGNOSIS_SCHEMA = "growovo.growth-diagnosis/1"
MODES = {"immediate", "target", "ongoing"}
CHANNELS = ("x", "github", "email")
DIAGNOSIS_LABELS = {
    "measurement_gap": "当前还没有足够的真实业务观察，无法判断是受众、内容、首次使用还是留存问题。",
    "audience_or_channel": "已有运营动作，但还没有形成有效互动；先判断目标人群和渠道是否匹配。",
    "offer_or_entry": "已有真实互动，但还没有用户开始试用；先检查价值表达和首次使用入口。",
    "first_use": "已有用户开始使用，但还没有完成首次有效结果；先解决上手障碍。",
    "retention": "已有用户完成首次价值，但还没有复用证据；先判断持续价值是否成立。",
    "scale_validated_path": "已经出现可复用的真实结果；可以扩大经过验证的运营方式，但不要用发送量替代业务结果。",
}
NEXT_LABELS = {
    "diagnose-product": ("完成专业诊断", "检查产品、市场、测量条件和当前增长阶段。"),
    "baseline-observe": ("采集真实业务基线", "读取已授权渠道的当前真实数据，建立可比较的起点。"),
    "asset-prepare": ("准备可复现价值资产", "确保感兴趣用户能够完成第一次真实使用。"),
    "final-observe": ("观察真实业务结果", "在约定窗口内读取结果，不把执行量当成增长。"),
    "goal-evaluate": ("评估业务目标", "比较基线和结果，区分达成、未达成与未知。"),
    "next-experiment": ("设计下一轮增长实验", "把本轮结果转成下一项可验证的业务动作。"),
    "x-publish": ("开展 X 内容运营", "在已授权账号和目标范围内执行经过审核的内容。"),
    "x-reply": ("跟进 X 真实互动", "回应相关讨论，并把有兴趣的人推进到真实试用。"),
    "github-engage": ("开展 GitHub 社区运营", "在相关 Issue 和讨论中提供真实价值，并记录实际回应。"),
    "github-reply": ("跟进 GitHub 真实互动", "回答具体问题，并帮助用户完成首次使用。"),
    "email-followup": ("跟进已有用户", "对已授权对象提供有实际价值的使用支持。"),
}


def _now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _service(data_dir, service_id):
    return growth_service.load(data_dir, service_id)


def diagnose(data_dir, service_id):
    service = _service(data_dir, service_id)
    lifecycle = growth_lifecycle.project(data_dir, service_id)
    counts = lifecycle.get("counts") or {}
    completed = [row for row in service.get("actions") or []
                 if row.get("status") == "completed"]
    external = [row for row in completed if row.get("kind") == "channel"]
    engagement = int(counts.get("engagement") or 0)
    trial = int(counts.get("trial") or 0)
    activation = int(counts.get("activation") or 0)
    retention = int(counts.get("retention") or 0)
    payment = int(counts.get("payment") or 0)
    if not external and not any((engagement, trial, activation, retention, payment)):
        bottleneck = "measurement_gap"
        question = "当前是否已经有足够的真实业务观察来判断增长瓶颈？"
        hypothesis = "目前没有可比较的真实业务结果，任何增长结论都只能保留为假设。"
        alternatives = [
            "产品可能还没有接入业务事件，因此零互动不能解释为零需求。",
            "运营尚未开始，或当前动作只完成了内部准备。",
        ]
        next_probe = "observe_baseline"
        confidence = "unknown"
    elif not engagement:
        bottleneck = "audience_or_channel"
        question = "目标人群和渠道是否真的存在可服务的需求？"
        hypothesis = "已有动作但没有形成有效互动，优先怀疑受众、话题或渠道不匹配。"
        alternatives = [
            "内容质量或价值表达不足，导致用户没有回应。",
            "平台或账号执行条件受限，实际触达低于记录。",
        ]
        next_probe = "find_audience_channel"
        confidence = "hypothesis"
    elif not trial:
        bottleneck = "offer_or_entry"
        question = "有兴趣的人为什么还没有开始试用？"
        hypothesis = "用户已经产生互动，但价值表达或首次使用入口还不够直接。"
        alternatives = [
            "产品承诺与目标用户的实际任务不一致。",
            "首次使用步骤过多，或需要用户先理解专业配置。",
        ]
        next_probe = "improve_offer_or_entry"
        confidence = "hypothesis"
    elif not activation:
        bottleneck = "first_use"
        question = "用户开始试用后，卡在哪一步没有完成首次价值？"
        hypothesis = "当前主要瓶颈是首次使用和上手支持，而不是继续增加曝光。"
        alternatives = [
            "产品本身缺少完成目标所需的专业能力。",
            "用户没有获得及时支持，或错误恢复需要用户自己处理。",
        ]
        next_probe = "support_first_use"
        confidence = "hypothesis"
    elif not retention:
        bottleneck = "retention"
        question = "完成首次价值后，用户为什么没有继续使用？"
        hypothesis = "下一步应验证持续价值、使用频率和复用场景。"
        alternatives = [
            "产品价值只适用于一次性任务。",
            "缺少让用户再次使用的提醒、资产或工作流承接。",
        ]
        next_probe = "follow_up_and_improve_value"
        confidence = "hypothesis"
    else:
        bottleneck = "scale_validated_path"
        question = "哪些已经验证的运营方式值得扩大投入？"
        hypothesis = "已有复用证据，可以扩大经过验证的运营方式，同时继续观察质量与留存。"
        alternatives = [
            "当前结果可能来自特定人群或时段，跨场景复现仍需观察。",
            "扩大投入前仍需确认服务成本和用户体验不会恶化。",
        ]
        next_probe = "scale_validated_path"
        confidence = "observed"
    return {
        "schema": DIAGNOSIS_SCHEMA,
        "service_id": service_id,
        "as_of": lifecycle.get("as_of") or _now(),
        "primary_bottleneck": bottleneck,
        "business_question": question,
        "hypothesis": hypothesis,
        "alternative_explanations": alternatives,
        "next_probe": next_probe,
        "confidence": confidence,
        "evidence": {
            "completed_actions": len(completed),
            "external_actions": len(external),
            "engagement_contacts": engagement,
            "trial_contacts": trial,
            "activation_contacts": activation,
            "retention_contacts": retention,
            "payment_contacts": payment,
            "actionable_followups": int(counts.get("actionable_followups") or 0),
        },
        "boundary": (
            "This is a business hypothesis from observed actions and lifecycle records, "
            "not causal attribution or proof of demand. Zero observation means unknown, not zero demand."
        ),
    }


def _next_action(data_dir, service_id):
    candidates = [
        growth_service.next_action(data_dir, service_id),
    ]
    from core import growth_engagement, growth_opportunities
    for source in (growth_engagement, growth_opportunities):
        row = source.next_action(data_dir, service_id)
        if row:
            candidates.append(row)
    rows = [row for row in candidates if row]
    if not rows:
        return None
    return max(rows, key=lambda row: int(row.get("priority") or 0))


def _next_view(action, diagnosis):
    if not action:
        return {
            "business_action": "等待新的业务事件或阶段目标完成",
            "technical_action": None,
            "reason": "当前没有可执行的下一步；系统保留状态，不用计划量制造业务成果。",
            "requires_user": False,
        }
    technical = str(action.get("id") or "")
    label, reason = NEXT_LABELS.get(
        technical, ("推进下一项业务工作", "按当前授权和业务目标推进下一步。"))
    return {
        "business_action": label,
        "technical_action": technical,
        "reason": reason,
        "requires_user": bool(action.get("human_level") in {"L2", "L3"}),
    }


def _business_status(data_dir, service_id, *, advanced=None):
    service = _service(data_dir, service_id)
    mandate = copy.deepcopy(service.get("business_mandate") or {})
    if mandate.get("schema") != MANDATE_SCHEMA:
        raise ValueError("service 没有业务委托；请先运行 growth delegate")
    diagnosis = diagnose(data_dir, service_id)
    action = _next_action(data_dir, service_id)
    next_view = _next_view(action, diagnosis)
    completed = [row for row in service.get("actions") or []
                 if row.get("status") == "completed"]
    achieved = []
    for row in completed:
        if row.get("id") == "diagnose-product":
            achieved.append("专业诊断已完成：当前优先处理%s。" %
                            DIAGNOSIS_LABELS[diagnosis["primary_bottleneck"]].split("；")[0])
        elif row.get("id") == "baseline-observe":
            achieved.append("真实业务基线已记录；未取得的读数保持未知。")
        elif row.get("id") == "asset-prepare":
            achieved.append("可复现价值资产已准备。")
        elif row.get("kind") == "channel":
            achieved.append("%s 已完成一次有记录的业务动作。" % (
                row.get("channel") or "渠道"))
    if not achieved:
        achieved = ["尚未形成可验收的业务成果；当前只建立了委托和下一步。"]
    waiting = any(row.get("status") in {"waiting_manual", "waiting_verification"}
                  for row in service.get("actions") or [])
    from core import growth_cycle
    cycles = growth_cycle.list_cycles(data_dir, service_id, limit=1)
    cycle = cycles[0] if cycles else None
    cycle_waiting = bool(cycle and cycle.get("status") in {
        "open", "proposed", "waiting_manual", "waiting_verification", "preview"})
    if service.get("status") == "completed":
        status = "completed"
    elif waiting or cycle_waiting or next_view["requires_user"]:
        status = "needs_decision"
    elif diagnosis["primary_bottleneck"] == "measurement_gap":
        status = "waiting_measurement"
    else:
        status = "active"
    return {
        "schema": STATUS_SCHEMA,
        "service_id": service_id,
        "mandate": mandate,
        "objective": mandate.get("objective"),
        "mode": mandate.get("mode"),
        "success_criteria": list(mandate.get("success_criteria") or []),
        "product": copy.deepcopy(mandate.get("product") or {}),
        "status": status,
        "achieved": achieved,
        "diagnosis": diagnosis,
        "next_action": next_view,
        "decision_required": status == "needs_decision",
        "advanced": list(advanced or []),
        "technical": {
            "growth_status": service.get("status"),
            "completed_actions": [row.get("id") for row in completed],
            "blocked_actions": [row.get("id") for row in service.get("actions") or []
                                if row.get("status") == "blocked"],
            "human_minutes": int((service.get("metrics") or {}).get("human_minutes_total") or 0),
            "autonomous_delivery_rate": (service.get("metrics") or {}).get(
                "autonomous_delivery_rate"),
            "cycle": ({
                "cycle_id": cycle.get("cycle_id"),
                "status": cycle.get("status"),
                "executions": copy.deepcopy(cycle.get("executions") or []),
                "executed_by": cycle.get("executed_by"),
                "decision_count": len(cycle.get("decisions") or []),
            } if cycle else None),
        },
        "boundary": (
            "Business status is a read-only projection. Execution still uses the existing "
            "authorization, scope, quota, readback and recovery gates; no growth is claimed."
        ),
    }


def status(data_dir, service_id):
    return _business_status(data_dir, service_id)


def delegate(data_dir, *, objective, repo_path, slug="", channels=None,
             human_minutes=120, mode="ongoing", success_criteria=None,
             authorization_ref="", budget_ref="", reporting=None, by=""):
    objective = " ".join(str(objective or "").split())
    if not objective:
        raise ValueError("objective 不能为空")
    if mode not in MODES:
        raise ValueError("mode 必须是 %s" % sorted(MODES))
    if not str(by or "").strip():
        raise ValueError("by 必填")
    if not isinstance(human_minutes, int) or human_minutes < 0:
        raise ValueError("human_minutes 必须是非负整数")
    channels = list(channels or ["x", "github"])
    if not channels or any(channel not in CHANNELS for channel in channels):
        raise ValueError("channels 仅支持 %s" % sorted(CHANNELS))
    report = growth_intake.inspect_repository(repo_path, slug=slug)
    goal = growth_intake.build_goal(
        report, execution_intent="live_with_manual_fallback", human_minutes=human_minutes)
    goal["constraints"]["channels"] = channels
    success = [str(row).strip() for row in (success_criteria or []) if str(row).strip()]
    if not success:
        success = [
            "%s %s" % (row.get("metric"), row.get("target") or row.get("target_delta"))
            for row in goal.get("outcomes") or []
        ]
    if not success:
        raise ValueError("success_criteria 不能为空")
    mandate_id = "mandate-" + hashlib.sha256(
        json.dumps([objective, report["product"].get("url"), success],
                   ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    existing = next(
        (row for row in growth_runtime.list_services(str(data_dir))
         if (row.get("business_mandate") or {}).get("mandate_id") == mandate_id),
        None)
    if existing is not None:
        return _business_status(data_dir, existing["id"])
    service = growth_service.start(str(data_dir), goal)
    now = _now()
    mandate = {
        "schema": MANDATE_SCHEMA,
        "mandate_id": mandate_id,
        "service_id": service["id"],
        "objective": objective,
        "mode": mode,
        "success_criteria": success,
        "product": copy.deepcopy(report["product"]),
        "channels": channels,
        "authorization_ref": str(authorization_ref or ""),
        "budget_ref": str(budget_ref or ""),
        "resources": {
            "repository_path": report["repository_path"],
            "human_minutes": human_minutes,
        },
        "reporting": copy.deepcopy(reporting or {"cadence": "weekly"}),
        "created_at": now,
        "updated_at": now,
    }

    def attach(current):
        existing = current.get("business_mandate")
        if existing == mandate:
            return current
        if existing:
            mandate["created_at"] = existing.get("created_at") or now
        current["business_mandate"] = copy.deepcopy(mandate)
        return current

    growth_runtime.update_service(
        str(data_dir), service["id"], attach,
        event={"kind": "business_mandate_attached", "mandate_id": mandate_id,
               "objective": objective, "mode": mode, "by": str(by)})
    return _business_status(data_dir, service["id"])


def advance(data_dir, service_id, *, by, host_adapter=None, execute_accepted_by=""):
    if not str(by or "").strip():
        raise ValueError("advance 需要具名操作者")
    _service(data_dir, service_id)
    diagnosis = diagnose(data_dir, service_id)
    advanced = []
    action = _next_action(data_dir, service_id)
    if action and action.get("id") == "diagnose-product" and action.get("status") == "pending":
        growth_service.record_action(
            str(data_dir), service_id, "diagnose-product", "completed", by=by,
            note="system professional diagnosis", minutes=0,
            evidence={"diagnosis": diagnosis, "basis": "system_projection"})
        advanced.append("专业诊断已完成；下一步必须基于真实观察，不伪造业务结果。")
    if host_adapter:
        from core import growth_cycle, growth_host
        cycles = growth_cycle.list_cycles(data_dir, service_id, limit=50)
        open_cycles = [row for row in cycles if row.get("status") == "open"]
        if not open_cycles:
            cycle = growth_cycle.request(
                data_dir, service_id, trigger="business_advance",
                observations=[{
                    "kind": "business_diagnosis",
                    "bottleneck": diagnosis["primary_bottleneck"],
                    "business_question": diagnosis["business_question"],
                    "next_probe": diagnosis["next_probe"],
                    "evidence": diagnosis["evidence"],
                }],
                question="Propose the next bounded business action for this bottleneck.",
                actor=str(by))
            advanced.append("已生成待宿主 Agent 提案的业务 cycle。")
        wake = growth_host.wake_due(data_dir, service_id, host_adapter)
        advanced.append("宿主 Agent 已返回 %d 个 cycle 处理结果。" % (
            int(wake.get("wake_count") or 0)))
        if execute_accepted_by:
            executed = growth_cycle.execute_proposed(
                data_dir, service_id, by=execute_accepted_by)
            advanced.append("已按具名授权执行 %d 个被接受提案。" % len(
                executed.get("results") or []))
    return _business_status(data_dir, service_id, advanced=advanced)


def render(report):
    mandate = report.get("mandate") or {}
    lines = [
        "# 增长业务委托 · %s" % (report.get("objective") or "未命名目标"),
        "",
        "**当前状态**：%s" % {
            "waiting_measurement": "等待真实业务观察",
            "active": "正在推进",
            "needs_decision": "需要你的决定",
            "completed": "已完成当前阶段",
        }.get(report.get("status"), report.get("status")),
        "",
        "## 已取得的结果",
    ]
    lines.extend("- %s" % row for row in report.get("achieved") or [])
    diagnosis = report.get("diagnosis") or {}
    lines += [
        "",
        "## 专业判断",
        diagnosis.get("hypothesis") or "当前还没有足够的业务观察。",
        "",
        "## 下一步",
        "%s：%s" % (report["next_action"].get("business_action"),
                    report["next_action"].get("reason")),
        "",
        "## 需要你决定",
    ]
    cycle = (report.get("technical") or {}).get("cycle") or {}
    if report.get("decision_required") and cycle.get("status") == "proposed":
        lines.append("已有宿主方案等待具名执行决定；系统不会自行扩大外部写入。")
    elif report.get("decision_required"):
        lines.append("需要你确认下一步授权范围或业务条件。")
    else:
        lines.append("当前不需要你处理技术状态；系统会按已有授权继续推进。")
    lines += [
        "",
        "业务周期：%s｜成功标准：%s" % (
            (mandate.get("reporting") or {}).get("cadence") or "未设置",
            "；".join(report.get("success_criteria") or []) or "未设置"),
        "",
        "技术详情：`mkt growth business %s --json`" % report.get("service_id"),
        "",
    ]
    return "\n".join(lines)
