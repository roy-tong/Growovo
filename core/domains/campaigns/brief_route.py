"""按目标选择执行形态：研究、定向触达、社区互动或多波次 campaign。

输入不是固定模板：同一句话可能表达验证需求、找种子用户、涨粉或发布。形态由目标
决定，只有明确给出时间窗和总量时才排多波次定时任务；其余形态产出可执行计划，
不默认放量。
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from core import campaign_brief, product_profile
from core.storage import atomic_write_text

SCHEMA = "growovo.brief-route/1"
PATTERN_SCHEMA = "growovo.brief-patterns/1"

GOALS = {
    "validate_demand": {
        "label": "验证需求",
        "metric": "qualified_interviews_with_evidence",
        "question": "这个问题是否真实、当前替代方案是什么、有人愿意付出代价吗",
    },
    "first_users": {
        "label": "找到第一批用户",
        "metric": "qualified_conversations",
        "question": "谁最可能有这个问题，我能不能具体找到并一对一触达",
    },
    "audience": {
        "label": "持续被看见",
        "metric": "followers_or_stars",
        "question": "目标人群在哪里讨论，我能持续提供什么具体帮助",
    },
    "launch": {
        "label": "发布并承接",
        "metric": "qualified_visits_or_first_runs",
        "question": "发布给谁看，用什么可运行资产承接",
    },
    "activation": {
        "label": "激活与 Onboarding",
        "metric": "activation_rate",
        "question": "用户第一次成功完成任务卡在哪一步",
    },
    "retention": {
        "label": "留存与回访",
        "metric": "second_use_rate",
        "question": "用户为什么没有第二次使用",
    },
    "channel": {
        "label": "渠道机会研究",
        "metric": "qualified_channel_opportunities",
        "question": "目标人群实际在哪些渠道讨论和求助",
    },
    "pricing": {
        "label": "定价验证",
        "metric": "qualified_pricing_evidence",
        "question": "用户愿意为哪个结果、以什么方式付出代价",
    },
}

SHAPES = {
    "research": {
        "label": "研究计划",
        "why": "先用少量具体对象验证问题、替代方案和代价；没有证据前不放量，也不排定时发送。",
        "produces": ["研究问题", "样本与来源", "证据合同", "继续/改人群/停止的判据"],
        "does_not": "不发送、不建定时任务、不把抱怨当需求证明。",
    },
    "targeted_outreach": {
        "label": "定向触达",
        "why": "先定义一个可搜索的买家，再逐人核验和触达；少量精准触达比大范围群发更接近第一批用户。",
        "produces": ["买家定义", "目标池标准", "逐人消息与跟进", "停止规则"],
        "does_not": "不做 480 条群发、不买名单、不把发送量当结果。",
    },
    "community_engagement": {
        "label": "社区互动",
        "why": "先回复目标人群正在讨论的问题，再每天少量原创；用连续互动建立相关性，而不是一次性发布。",
        "produces": ["每日回帖与原创配额", "7 天波次", "GitHub 参与位", "回读与停止条件"],
        "does_not": "不批量 @、不刷 Star、不把 committed 当粉丝或采用。",
    },
    "diagnosis": {
        "label": "业务诊断",
        "why": "先定位漏斗断点，再决定改产品、改受众还是改渠道；不在原因未知时加量。",
        "produces": ["漏斗定义", "现有数据核对", "少量用户回访", "断点与下一步"],
        "does_not": "不发送、不建定时任务、不把相关性当因果。",
    },
    "product_intake": {
        "label": "产品接入",
        "why": "没有匹配到服务对象时先确认产品身份；不把未知产品当成默认产品。",
        "produces": ["产品链接/仓库/档案的补全请求", "接入后的 profile 与后续命令"],
        "does_not": "不生成营销计划、不搜索、不发送。",
    },
    "campaign": {
        "label": "多波次 campaign",
        "why": "只有明确给出时间窗和总量时才排多波次；总量按波次和产品闭合，原创每波每产品最多 1 条。",
        "produces": ["策略输入", "执行计划", "波次作业配置", "备料与审批门"],
        "does_not": "不发送、不审批、不把排程当已启动。",
    },
}

_GOAL_ALIASES = {
    "validate": "validate_demand", "validate_demand": "validate_demand",
    "research": "validate_demand", "需求验证": "validate_demand",
    "users": "first_users", "first_users": "first_users", "outreach": "first_users",
    "种子用户": "first_users", "获客": "first_users",
    "followers": "audience", "audience": "audience", "stars": "audience",
    "涨粉": "audience", "star": "audience",
    "launch": "launch", "发布": "launch",
    "activation": "activation", "激活": "activation", "onboarding": "activation",
    "retention": "retention", "留存": "retention",
    "channel": "channel", "渠道": "channel",
    "pricing": "pricing", "定价": "pricing",
}
_SHAPE_ALIASES = {
    "research": "research", "研究": "research",
    "outreach": "targeted_outreach", "targeted_outreach": "targeted_outreach",
    "触达": "targeted_outreach",
    "engagement": "community_engagement", "community_engagement": "community_engagement",
    "互动": "community_engagement",
    "campaign": "campaign", "campaign_plan": "campaign",
    "diagnosis": "diagnosis", "诊断": "diagnosis",
}


class RouteError(ValueError):
    pass


def load_patterns(path="", data_dir=None):
    candidates = [Path(path)] if path else []
    if data_dir:
        candidates.append(Path(data_dir) / "brief-patterns.json")
    candidates.append(Path(__file__).resolve().parents[3] / "data" / "brief-patterns.json")
    candidates.append(Path(__file__).resolve().parents[2] / "brief_patterns_data.json")
    for candidate in candidates:
        if candidate.is_file():
            payload = json.loads(candidate.read_text(encoding="utf-8"))
            if payload.get("schema") != PATTERN_SCHEMA:
                raise RouteError("简报模式库 schema 必须是 %s：%s" % (PATTERN_SCHEMA, candidate))
            payload["_path"] = str(candidate)
            return payload
    return {"schema": PATTERN_SCHEMA, "patterns": [], "_path": ""}


def _now(value):
    if isinstance(value, dt.datetime):
        return value
    if value:
        return campaign_brief._instant(value, "--now")
    return dt.datetime.now().astimezone()


def _score(text, patterns):
    lowered = str(text or "").casefold()
    scores = {}
    matched = []
    for pattern in patterns.get("patterns") or []:
        hits = [phrase for phrase in pattern.get("phrases") or []
                if campaign_brief._alias_hit(phrase, lowered)]
        if not hits:
            continue
        matched.append({"pattern": pattern["id"], "goal": pattern["goal"],
                        "shape": pattern["shape"], "hits": hits,
                        "observation": pattern.get("observation") or "",
                        "implication": pattern.get("implication") or ""})
        scores[pattern["goal"]] = scores.get(pattern["goal"], 0) + len(hits)
    return scores, matched


def _pick_goal(scores, requested=""):
    if requested:
        goal = _GOAL_ALIASES.get(str(requested).strip().casefold())
        if not goal:
            raise RouteError("未知目标：%s；可选 %s" % (requested, ", ".join(sorted(GOALS))))
        return goal
    if not scores:
        return "audience"
    order = {"validate_demand": 3, "first_users": 2, "launch": 1, "audience": 0}
    return sorted(scores, key=lambda goal: (-scores[goal], -order.get(goal, 0), goal))[0]


def _has_volume(text, total):
    return total is not None or campaign_brief._parse_total(str(text or "")) is not None


def _has_window(text, now, start, end):
    if start and end:
        return True
    return campaign_brief._parse_times(str(text or ""), now) is not None


def route(text, *, now, patterns, catalog, goal="", shape="", start="", end="",
          total=None, intent=None):
    brief_text = campaign_brief._text(text)
    if not brief_text:
        raise RouteError("简报不能为空；例如：mkt brief \"帮我营销推广 ovo\"")
    if intent is not None:
        if not isinstance(intent, dict) or intent.get("schema") not in (None, "growovo.brief-intent/1"):
            raise RouteError("intent 需要 growovo.brief-intent/1")
        requested_goal = str(intent.get("goal") or "").strip().casefold()
        if requested_goal not in GOALS:
            raise RouteError("intent.goal 不支持：%s；可选 %s" % (
                requested_goal, ", ".join(sorted(GOALS))))
        goal = requested_goal
        if intent.get("shape") and not shape:
            shape = str(intent["shape"])
    scores, matched = _score(brief_text, patterns)
    goal_id = _pick_goal(scores, goal)
    if shape:
        shape_id = _SHAPE_ALIASES.get(str(shape).strip().casefold())
        if not shape_id:
            raise RouteError("未知形态：%s；可选 %s" % (shape, ", ".join(sorted(SHAPES))))
    elif _has_volume(brief_text, total) and _has_window(brief_text, now, start, end):
        shape_id = "campaign"
    elif goal_id in {"validate_demand", "channel", "pricing"}:
        shape_id = "research"
    elif goal_id == "first_users":
        shape_id = "targeted_outreach"
    elif goal_id in {"activation", "retention"}:
        shape_id = "diagnosis"
    else:
        shape_id = "community_engagement"
    evidence = [row for row in matched if row["goal"] == goal_id]
    if not evidence:
        evidence = matched[:2]
    return {
        "schema": SCHEMA,
        "brief": brief_text,
        "goal": dict(GOALS[goal_id], id=goal_id, scores=scores,
                     evidence=evidence, source="argument" if goal else "brief"),
        "shape": dict(SHAPES[shape_id], id=shape_id,
                      source="argument" if shape else "brief"),
        "explicit": {
            "volume": _has_volume(brief_text, total),
            "window": _has_window(brief_text, now, start, end),
        },
        "intent": intent,
        "sources": {
            "patterns": patterns.get("_path", ""),
            "method": patterns.get("method", ""),
            "source": patterns.get("source", {}),
        },
    }


def _product_docs(catalog, product_ids):
    products = campaign_brief._catalog_products(catalog)
    return [products[pid] for pid in product_ids]


def _business_scale(profile):
    """Experiment starting points by business context, not a fixed SOP."""
    business = (profile or {}).get("business") or {}
    kind = str(business.get("type") or "unknown")
    acv = str(business.get("acv_band") or "unknown")
    concentration = str(business.get("audience_concentration") or "unknown")
    if concentration == "niche" or kind in {"devtool", "oss", "open-source"}:
        return {"profile": "niche-dev", "research": {"target": 8, "minimum": 5},
                "outreach": {"target": 24, "daily": 4, "days": 5}}
    if acv == "high" or kind in {"b2b", "enterprise"}:
        return {"profile": "high-acv", "research": {"target": 8, "minimum": 5},
                "outreach": {"target": 20, "daily": 4, "days": 6}}
    if kind in {"consumer", "prosumer"}:
        return {"profile": "consumer", "research": {"target": 15, "minimum": 10},
                "outreach": {"target": 60, "daily": 10, "days": 6}}
    return {"profile": "default", "research": {"target": 10, "minimum": 5},
            "outreach": {"target": 30, "daily": 6, "days": 5}}


def _research_plan(decision, catalog, product_ids, scale=None):
    docs = _product_docs(catalog, product_ids)
    audiences = [{"product": doc.get("name") or doc.get("id"),
                  "role": (doc.get("audience") or {}).get("role", ""),
                  "trigger": (doc.get("audience") or {}).get("trigger", "")}
                 for doc in docs]
    questions = [
        "最近一次遇到这个问题是什么时候？当时具体发生了什么？",
        "现在怎么解决？用过哪些替代方案，为什么不够好？",
        "这个问题多久出现一次，代价是什么（时间、钱、风险）？",
        "如果有一个工具能解决其中一部分，你会先在哪个场景试？",
        "你愿意为结果付出什么（时间、数据、试用、钱）？",
    ]
    return {
        "schema": "growovo.research-plan/1",
        "objective": "验证问题是否真实，并找到值得继续投入的人群",
        "audiences": audiences,
        "questions": questions,
        "scale": scale or _business_scale(None),
        "sample": {"target": (scale or {}).get("research", {}).get("target", 10),
                   "minimum": (scale or {}).get("research", {}).get("minimum", 5),
                   "selection": "按买家定义逐项核验：角色、场景、替代方案、触发事件；不按粉丝数或活跃度选。"},
        "sources": [
            {"type": "公开讨论", "where": "Reddit / Hacker News / GitHub issues / Discord",
             "output": "原话、链接、日期、上下文"},
            {"type": "一对一访谈", "where": "目标人群本人", "output": "访谈记录与同意状态"},
            {"type": "现有记录", "where": "客服、流失、试用数据", "output": "可回看的原始记录"},
        ],
        "tasks": [
            {"id": "r1", "action": "写出 3 个候选人群与触发问题", "output": "audiences.md"},
            {"id": "r2", "action": "找 10 条公开讨论并摘原话", "output": "quotes.jsonl"},
            {"id": "r3", "action": "完成 5-10 个一对一访谈", "output": "interviews.jsonl"},
            {"id": "r4", "action": "列出替代方案与反证", "output": "alternatives.md"},
            {"id": "r5", "action": "按判据给出继续/改人群/停止", "output": "decision.md"},
        ],
        "decision_rule": [
            "至少 3/5 人能复述问题并给出具体代价：继续。",
            "只有抱怨、没有行为或替代方案：改人群或改问题。",
            "没有人愿意付出时间、数据或钱：停止，不进入发布。",
        ],
        "evidence_contract": {
            "quote_required": True,
            "source_and_date_required": True,
            "convenience_sample": "不外推流行率，不当作市场规模或付费证明。",
        },
        "duration_days": 5,
    }


def _diagnosis_plan(decision, resolved):
    goal = decision["goal"]["id"]
    profile = resolved.get("profile") or {}
    audience = profile.get("audience") or {}
    role = audience.get("role") or "目标用户"
    if goal == "activation":
        questions = [
            "用户第一次成功完成任务是什么？在哪一步停下？",
            "从注册到首次成功，中间有几步是必须的？",
            "哪一步的流失最大？现有数据能证明吗？",
            "停下的用户当时在做什么、缺什么信息？",
        ]
        data = ["首次成功任务定义", "激活事件与时间窗", "按渠道/人群的激活率", "现有埋点缺口"]
    else:
        questions = [
            "用户为什么没有第二次使用？第二次使用指什么？",
            "第一次使用后发生了什么？有没有回访或提醒？",
            "哪类用户会回来，哪类不会？",
            "不回来的用户改用了什么替代方案？",
        ]
        data = ["第二次使用定义与窗口", "留存曲线/ cohort", "回访与通知记录", "流失用户样本"]
    return {
        "schema": "growovo.diagnosis-plan/1",
        "goal": goal,
        "audience": role,
        "questions": questions,
        "data_sources": data,
        "tasks": [
            {"id": "d1", "action": "定义首次成功任务/第二次使用与漏斗事件", "output": "funnel.md"},
            {"id": "d2", "action": "核对现有数据；缺的标 unknown，不猜", "output": "data-check.md"},
            {"id": "d3", "action": "回访 5 个激活/未激活或留存/流失用户", "output": "interviews.jsonl"},
            {"id": "d4", "action": "定位断点，列出替代解释", "output": "diagnosis.md"},
            {"id": "d5", "action": "给出改产品/改受众/改渠道的下一步", "output": "next.md"},
        ],
        "decision_rule": [
            "数据能定位断点：改对应环节，先做一个小实验。",
            "数据缺失：先补埋点或做 5 个回访，不先加量。",
            "无法定位且用户说不出差异：回到受众/问题验证。",
        ],
        "evidence_contract": {
            "observed_vs_inferred": "现有数据与访谈原话分开记录。",
            "causality": "不把相关性当因果，不承诺提升幅度。",
        },
    }


def _outreach_plan(decision, catalog, product_ids, scale=None):
    docs = _product_docs(catalog, product_ids)
    first = docs[0] if docs else {}
    audiences = [{"product": doc.get("name") or doc.get("id"),
                  "role": (doc.get("audience") or {}).get("role", ""),
                  "trigger": (doc.get("audience") or {}).get("trigger", "")}
                 for doc in docs]
    return {
        "schema": "growovo.outreach-plan/1",
        "audiences": audiences,
        "buyer_definition": {
            "role": (first.get("audience") or {}).get("role", "待填写：具体职位或角色"),
            "trigger": (first.get("audience") or {}).get("trigger", "待填写：触发事件"),
            "company_size": "待填写：例如 10-20 人",
            "current_tool": "待填写：他们现在用什么替代方案",
            "searchable": "以上四项必须能直接用于搜索和资格核验；写不出就继续缩小人群。",
            "scope": ("单产品：按上面的买家定义建池。" if len(docs) <= 1 else
                      "多产品：先选一个产品再建池；不同产品的买家不要混在同一个池子里。"),
        },
        "scale": scale or _business_scale(None),
        "pool": {"target": (scale or {}).get("outreach", {}).get("target", 30),
                 "daily": (scale or {}).get("outreach", {}).get("daily", 6),
                 "days": (scale or {}).get("outreach", {}).get("days", 5),
                 "note": "先建池再触达；池里每个人都要有来源、资格证据和上下文。"},
        "tasks": [
            {"id": "o1", "action": "把买家定义写成可搜索的一句话", "output": "buyer.md"},
            {"id": "o2", "action": "建 30 人目标池并记录来源", "output": "targets.jsonl"},
            {"id": "o3", "action": "逐人核验问题匹配、可触达、非 DNC", "output": "qualification.jsonl"},
            {"id": "o4", "action": "每天 6 条一对一消息，先给具体帮助", "output": "outreach.jsonl"},
            {"id": "o5", "action": "记录回复、拒绝、跟进和停止原因", "output": "replies.jsonl"},
        ],
        "message_rules": [
            "第一句说明为什么找这个人：具体作品、问题或上下文。",
            "先给一个具体帮助或观察，不先发产品链接。",
            "一次只问一个低门槛问题；不群发、不伪造熟人关系。",
            "不请求关注或 Star；对方拒绝后不再追。",
        ],
        "stop_rules": [
            "连续 3 天无人回复：先改人群或开场，不加量。",
            "出现拒绝、退订或 DNC：立即停止并记录。",
            "回复率未知，不承诺转化；只记录已发生的回复和下一步。",
        ],
        "metrics": {
            "leading": ["有效回复数", "合格对话数", "愿意试用或给数据的人数"],
            "not_claimed": ["回复率", "转化率", "收入"],
        },
    }


def _render_plan(decision, plan, out_dir):
    goal, shape = decision["goal"], decision["shape"]
    lines = [
        "# 执行计划：%s" % goal["label"],
        "",
        "> %s" % decision["brief"],
        "",
        "| 项 | 结果 |",
        "|---|---|",
        "| 目标 | %s（%s） |" % (goal["label"], goal["metric"]),
        "| 形态 | %s |" % shape["label"],
        "| 产物 | %s |" % "、".join(shape["produces"]),
        "",
        "## 为什么是这个形态",
        "",
        "- %s" % shape["why"],
    ]
    for row in goal.get("evidence") or []:
        lines.append("- 真实帖子模式 `%s`：%s" % (row["pattern"], row.get("observation", "")))
        if row.get("implication"):
            lines.append("  - 对本次的含义：%s" % row["implication"])
    source = decision["sources"].get("source") or {}
    if source.get("url"):
        lines.append("- 输入依据：%s 条公开帖子（%s）的二次分析，%s。来源：%s" % (
            source.get("posts_read", "?"), "、".join(source.get("communities") or []),
            "便利样本，不是流行率估计", source["url"]))
    lines += ["", "## 计划", ""]
    if plan["schema"] == "growovo.research-plan/1":
        if plan.get("audiences"):
            lines += ["### 候选人群", "", "| 产品 | 角色 | 触发 |", "|---|---|---|"]
            for row in plan["audiences"]:
                lines.append("| %s | %s | %s |" % (row["product"], row["role"], row["trigger"]))
            lines.append("")
        lines += ["### 研究问题", ""]
        lines += ["- %s" % question for question in plan["questions"]]
        lines += ["", "### 样本", "",
                  "- 规模档位：%s（实验起点，不是专业判断）" % (plan.get("scale") or {}).get("profile", "default"),
                  "- 目标 %s 人，最少 %s 人；%s" % (
                      plan["sample"]["target"], plan["sample"]["minimum"],
                      plan["sample"]["selection"]),
                  "", "### 步骤", ""]
        lines += ["%s. %s → `%s`" % (index + 1, task["action"], task["output"])
                  for index, task in enumerate(plan["tasks"])]
        lines += ["", "### 判据", ""] + ["- %s" % row for row in plan["decision_rule"]]
        lines += ["", "### 证据合同", "",
                  "- 每条结论必须带原话、链接或记录、日期和上下文。",
                  "- 便利样本不外推流行率，不把抱怨当需求或付费证明。"]
    elif plan["schema"] == "growovo.diagnosis-plan/1":
        lines += ["### 诊断问题", ""] + ["- %s" % row for row in plan["questions"]]
        lines += ["", "### 需要核对的数据", ""] + ["- %s" % row for row in plan["data_sources"]]
        lines += ["", "### 步骤", ""]
        lines += ["%s. %s → `%s`" % (index + 1, task["action"], task["output"])
                  for index, task in enumerate(plan["tasks"])]
        lines += ["", "### 判据", ""] + ["- %s" % row for row in plan["decision_rule"]]
        lines += ["", "### 边界", "",
                  "- 现有数据与访谈原话分开记录；不把相关性当因果。"]
    else:
        buyer = plan["buyer_definition"]
        if len(plan.get("audiences") or []) > 1:
            lines += ["### 候选产品与买家", "", "| 产品 | 角色 | 触发 |", "|---|---|---|"]
            for row in plan["audiences"]:
                lines.append("| %s | %s | %s |" % (row["product"], row["role"], row["trigger"]))
            lines.append("")
        lines += ["### 买家定义", "",
                  "- 范围：%s" % buyer.get("scope", ""),
                  "- 角色：%s" % buyer["role"],
                  "- 触发：%s" % buyer["trigger"],
                  "- 公司规模：%s" % buyer["company_size"],
                  "- 现在用什么：%s" % buyer["current_tool"],
                  "", "### 节奏", "",
                  "- 规模档位：%s（实验起点，不是专业判断）" % (plan.get("scale") or {}).get("profile", "default"),
                  "- 目标池 %s 人，每天 %s 条，持续 %s 天；先建池再触达。" % (
                      plan["pool"]["target"], plan["pool"]["daily"], plan["pool"]["days"]),
                  "", "### 步骤", ""]
        lines += ["%s. %s → `%s`" % (index + 1, task["action"], task["output"])
                  for index, task in enumerate(plan["tasks"])]
        lines += ["", "### 消息规则", ""] + ["- %s" % row for row in plan["message_rules"]]
        lines += ["", "### 停止规则", ""] + ["- %s" % row for row in plan["stop_rules"]]
    lines += [
        "",
        "## 边界",
        "",
        "- %s" % shape["does_not"],
        "- 本命令只产出计划，不发送、不建联系人、不创建定时任务。",
        "",
        "## 产物",
        "",
        "- `%s`" % (Path(out_dir) / "brief-route.json"),
        "- `%s`" % (Path(out_dir) / "plan.json"),
        "- `%s`" % (Path(out_dir) / "plan.md"),
        "",
    ]
    return "\n".join(lines)


def _default_out(data_dir, decision, now):
    slug = "%s-%s" % (decision["shape"]["id"], now.strftime("%Y%m%d-%H%M"))
    return Path(data_dir) / "state" / "briefs" / slug


def _engagement_defaults(text, now, product_count):
    start = now.replace(hour=20, minute=0, second=0, microsecond=0)
    if start <= now:
        start += dt.timedelta(days=1)
    end = start + dt.timedelta(days=7)
    per_product = 7 + (1 if re.search(r"私信|\bdm\b", str(text or ""), re.I) else 0)
    total = 7 * product_count * per_product
    return start, end, total


def run(text, *, data_dir, out="", now=None, goal="", shape="", start="", end="",
        total=None, originals_per_wave=None, products="", channels="", catalog="",
        campaign_id="", force=False, repo="", profile_path="", save_profile=False,
        intent=None):
    current = _now(now)
    patterns = load_patterns(data_dir=data_dir)
    base_catalog = campaign_brief.load_catalog(catalog, data_dir=data_dir)
    resolved = product_profile.resolve(data_dir, text=text, catalog=base_catalog,
                                       products=products, repo=repo,
                                       profile_path=profile_path)
    if resolved["status"] == "needs_product_context":
        return _run_intake(text, resolved, data_dir, out, current, force)
    if save_profile and repo:
        product_profile.save(data_dir, resolved["profile"])
    catalog_doc = resolved["catalog"] or base_catalog
    product_ids = resolved["product_ids"]
    product_arg = ",".join(product_ids)
    decision = route(text, now=current, patterns=patterns, catalog=catalog_doc,
                     goal=goal, shape=shape, start=start, end=end, total=total,
                     intent=intent)
    critical = {"audience.role", "audience.trigger", "outcomes.primary", "assets.primary"}
    missing = set(resolved.get("missing") or [])
    if decision["shape"]["id"] in {"campaign", "community_engagement", "targeted_outreach"} \
            and critical & missing:
        decision = route(text, now=current, patterns=patterns, catalog=catalog_doc,
                         goal=goal, shape="research", start=start, end=end, total=total,
                         intent=intent)
        decision["shape"]["why"] += " 产品档案缺少 %s；先做研究，不进入排期。" % "、".join(
            sorted(critical & missing))
        decision["profile_incomplete"] = sorted(critical & missing)
    decision["profile"] = {
        "id": (resolved.get("profile") or {}).get("id") or "",
        "mode": resolved.get("mode"),
        "source": resolved.get("source"),
        "missing": sorted(missing),
    }
    shape_id = decision["shape"]["id"]
    if shape_id in {"campaign", "community_engagement"}:
        kwargs = dict(data_dir=data_dir, out=out, now=current.isoformat(),
                      start=start, end=end, total=total,
                      originals_per_wave=originals_per_wave,
                      products=product_arg, channels=channels, catalog=catalog,
                      campaign_id=campaign_id, force=force,
                      catalog_doc=catalog_doc,
                      message_share=(0 if shape_id == "community_engagement"
                                     and not re.search(r"私信|\bdm\b", str(text or ""), re.I)
                                     else None))
        if shape_id == "community_engagement":
            if bool(start) != bool(end):
                raise RouteError("--start 和 --end 必须同时提供")
            if not start and not end:
                start_at, end_at, _ = _engagement_defaults(
                    text, current, len(product_ids))
                start_value, end_value = start_at.isoformat(), end_at.isoformat()
            else:
                start_value, end_value = start, end
            start_dt = campaign_brief._instant(start_value, "--start")
            end_dt = campaign_brief._instant(end_value, "--end")
            days = max(1, int((end_dt - start_dt).total_seconds() // 86400))
            waves = max(1, min(7, days))
            per_product = 7 + (1 if re.search(r"私信|\bdm\b", str(text or ""), re.I) else 0)
            extras = []
            if not start and not end:
                extras.append({"field": "window", "value": [start_value, end_value],
                               "source": "default",
                               "why": "简报没有时间窗，按 7 天每日一波的社区互动周期排程。"})
            if total is None:
                extras.append({"field": "volume", "value": {"x_total": waves * len(product_ids) * per_product},
                               "source": "default",
                               "why": "简报没有总量，按每产品每天 1 原创 + 6 回帖补齐。"})
            kwargs.update(start=start_value, end=end_value,
                          total=(total if total is not None
                                 else waves * len(product_ids) * per_product),
                          wave_count=waves, wave_interval_hours=24,
                          assumptions_extra=extras)
            if not campaign_id:
                kwargs["campaign_id"] = "%s-engagement-%s" % (
                    product_ids[0] if len(product_ids) == 1 else "portfolio",
                    current.strftime("%Y%m%d"))
        elif not campaign_id:
            kwargs["campaign_id"] = ""
        result = campaign_brief.run(text, **kwargs)
        directory = Path(result["out"])
        _write_route_and_handoff(directory, text, decision, resolved)
        result["route"] = decision
        result["handoff"] = json.loads((directory / "handoff.json").read_text())
        result["files"] = sorted(str(path) for path in directory.iterdir() if path.is_file())
        return result

    directory = Path(out) if out else _default_out(data_dir, decision, current)
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    targets = [directory / "brief-route.json", directory / "plan.json", directory / "plan.md",
               directory / "handoff.json"]
    existing = [path for path in targets if path.exists()]
    if existing and not force:
        raise campaign_brief.BriefError("输出已存在：%s；换一个 --out 或加 --force" % existing[0])
    scale = _business_scale(resolved.get("profile"))
    if shape_id == "research":
        plan = _research_plan(decision, catalog_doc, product_ids, scale)
    elif shape_id == "diagnosis":
        plan = _diagnosis_plan(decision, resolved)
    else:
        plan = _outreach_plan(decision, catalog_doc, product_ids, scale)
    markdown = _render_plan(decision, plan, directory)
    atomic_write_text(directory / "brief-route.json",
                      json.dumps(decision, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(directory / "plan.json", json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(directory / "plan.md", markdown)
    _write_handoff(directory, text, decision, resolved)
    return {
        "ok": True,
        "out": str(directory),
        "route": decision,
        "plan": plan,
        "markdown": markdown,
        "files": [str(path) for path in targets],
    }


def _write_route_and_handoff(directory, text, decision, resolved):
    atomic_write_text(directory / "brief-route.json",
                      json.dumps(decision, ensure_ascii=False, indent=2) + "\n")
    _write_handoff(directory, text, decision, resolved)


def _write_handoff(directory, text, decision, resolved):
    profile = resolved.get("profile") or {}
    source = profile.get("source") or {}
    repo_path = str(source.get("path") or "") if source.get("kind") == "repo_inspection" else ""
    status = "ready" if repo_path else "needs_repo"
    success = []
    primary = ((profile.get("outcomes") or {}).get("primary") or {})
    if primary.get("metric"):
        success.append("%s >= %s" % (primary.get("metric"), primary.get("target")))
    success.append("goal: %s" % decision["goal"]["metric"])
    payload = {
        "schema": "growovo.brief-handoff/1",
        "objective": text,
        "shape": decision["shape"]["id"],
        "goal": decision["goal"]["id"],
        "mode": ("target" if decision["shape"]["id"] in {"research", "targeted_outreach"}
                 else "ongoing"),
        "channels": ["x", "github"],
        "product": {
            "id": profile.get("id") or "",
            "name": profile.get("name") or "",
            "url": profile.get("url") or "",
            "what": profile.get("what") or "",
            "repo_path": repo_path,
        },
        "success_criteria": success,
        "missing": sorted(set(resolved.get("missing") or [])
                          | set(decision.get("profile_incomplete") or [])),
        "authorization": {"required": True, "ref": ""},
        "status": status,
        "next": ("mkt growth delegate --from-brief %s --by <署名>" % (Path(directory) / "handoff.json")
                 if status == "ready" else
                 "mkt brief \"<目标>\" --repo /path/to/repo --save-profile"),
    }
    atomic_write_text(Path(directory) / "handoff.json",
                      json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _run_intake(text, resolved, data_dir, out, current, force):
    directory = Path(out) if out else (
        Path(data_dir) / "state" / "briefs" / ("product-intake-" + current.strftime("%Y%m%d-%H%M")))
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    targets = [directory / "brief-route.json", directory / "plan.json", directory / "plan.md"]
    existing = [path for path in targets if path.exists()]
    if existing and not force:
        raise campaign_brief.BriefError("输出已存在：%s；换一个 --out 或加 --force" % existing[0])
    plan = {
        "schema": "growovo.product-intake/1",
        "question": resolved["question"],
        "accepted": ["product link", "local repository path", "product profile JSON"],
        "next": resolved["next"],
        "does_not": "不生成营销计划、不搜索、不发送。",
    }
    decision = {"schema": SCHEMA, "brief": text, "status": "needs_product_context",
                "goal": None, "shape": dict(SHAPES["product_intake"], id="product_intake"),
                "profile": None, "missing": resolved.get("missing") or ["product"],
                "source": resolved.get("source")}
    markdown = "\n".join([
        "# 执行计划：先确认服务对象",
        "",
        "> %s" % text,
        "",
        "没有匹配到产品档案；**不会把未知产品当成 OVO 或任何默认产品**。",
        "",
        "## 需要你提供",
        "",
        "- 产品链接，例如 `https://github.com/owner/repo`",
        "- 或本地仓库路径：`mkt brief \"<目标>\" --repo /path/to/repo --save-profile`",
        "- 或一份产品档案：`mkt brief \"<目标>\" --profile product-profile.json`",
        "",
        "## 边界",
        "",
        "- 本命令只写接入请求，不生成营销计划、不搜索、不发送。",
        "",
        "## 产物",
        "",
        "- `%s`" % (directory / "brief-route.json"),
        "- `%s`" % (directory / "plan.json"),
        "- `%s`" % (directory / "plan.md"),
        "",
    ])
    atomic_write_text(directory / "brief-route.json",
                      json.dumps(decision, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(directory / "plan.json", json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(directory / "plan.md", markdown)
    return {"ok": True, "out": str(directory), "route": decision, "plan": plan,
            "markdown": markdown, "files": [str(path) for path in targets]}
