#!/usr/bin/env python3
"""非常规增长战术注册表：结构是数据，不是流程。

来源：2026-11-14 对经验语料库（约 620 篇）与外部研究的综述。当时的结论：
常规做法（持续发原创内容、慢慢养号）在小账号上效率低，因为有信息增量的
评论、已验证的选题、搜索位置、官方流量入口这些位置，不按粉丝量分配机会。
每条战术都是一个可查证据、可定配额、可判风险的对象；执行仍走 mkt tactic
（记录与判定）与 mkt queue（既有审批发送路径）两条线，本模块不发送任何东西。

七个机制族（MECHANISMS）回答"为什么有效"；每条战术（TACTICS）回答"具体
做什么、做多少、什么算数"。战术会过时（机会随采用人数衰减），所以每条带
revalidate_days，到期未复核的用 stale() 找出来。
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional
from core.domains.campaigns.tactics_rules.part_1 import MECHANISMS
from core.domains.campaigns.tactics_rules.part_3 import FORBIDDEN
from core.domains.campaigns.tactics_rules.catalog_1 import DATA as _TACTICS_DATA_1
from core.domains.campaigns.tactics_rules.catalog_2 import DATA as _TACTICS_DATA_2
from core.domains.campaigns.tactics_rules.catalog_3 import DATA as _TACTICS_DATA_3
TACTICS = {}
TACTICS.update(_TACTICS_DATA_1)
TACTICS.update(_TACTICS_DATA_2)
TACTICS.update(_TACTICS_DATA_3)



# ---------------------------------------------------------------------------
# 机制族：七个"为什么有效"。给 suggest() 与手册总表分组用。
# ---------------------------------------------------------------------------

# 风险分档：白帽可以长期持有；浅灰守住体验底线；灰只在特定窗口有正期望。
RISK_GRADES = {
    "white": "白帽：机制利用，不碰平台规则红线，可当长期资产",
    "light_gray": "浅灰：合规但依赖执行质量，跌破体验底线杠杆归零",
    "gray": "灰：仅特定窗口正期望，先算账号被封的沉没成本",
}
RISK_ORDER = ["white", "light_gray", "gray"]

# ---------------------------------------------------------------------------
# 战术注册表
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 已证伪的做法：证据齐全的死路，任何战术执行都不得触碰。
# ---------------------------------------------------------------------------

_ALLOWED_STATUS = {"usable", "proposed"}
_ALLOWED_RISK = set(RISK_ORDER)


def spec(tactic_id: str) -> Optional[Dict[str, Any]]:
    t = TACTICS.get(tactic_id)
    return {"id": tactic_id, **t} if t else None


def suggest(channel: str = "", mechanism: str = "", risk_max: str = "gray",
            status: str = "", include_stale: bool = False,
            today: Optional[str] = None) -> List[Dict[str, Any]]:
    """按渠道/机制/风险上限/状态筛选战术。默认放开到全部风险，白帽优先排序。

    衰减定律（研究 II）：机会随采用人数衰减，证据过期（超过 revalidate_days）
    的战术默认不进建议清单——先复核证据再用；include_stale=True 放开。
    """
    if risk_max not in _ALLOWED_RISK:
        raise ValueError(f"risk_max 必须是 {'/'.join(RISK_ORDER)} 之一: {risk_max}")
    ceiling = RISK_ORDER.index(risk_max)
    stale_ids = set() if include_stale else {x["id"] for x in stale(today)}
    out = []
    for tid, t in TACTICS.items():
        if tid in stale_ids:
            continue
        if channel and t["channel"] != channel:
            continue
        if mechanism and t["mechanism"] != mechanism:
            continue
        if RISK_ORDER.index(t["risk"]) > ceiling:
            continue
        if status and t["status"] != status:
            continue
        out.append({"id": tid, **t})
    out.sort(key=lambda x: (RISK_ORDER.index(x["risk"]), x["channel"], x["id"]))
    return out


# ---------------------------------------------------------------------------
# 战术组合推荐：把注册表变成"定策略"的输入。
# 规则透明可解释：每条入选理由都写明（目标族/渠道匹配/阶段/成熟度），人可复核。
# ---------------------------------------------------------------------------
# 不绑定具体平台的 channel：任何产品都能用
GENERIC_CHANNELS = {"通用", "产品", "内容", "web", "销售", "agent", "搜索", "付费", "线下", "marketplaces"}

# 目标族 → 优先机制面（awareness 获客 / adoption 使用与放大 / commercial 商业）
FAMILY_MECHANISMS = {
    "awareness": {"trust_nodes", "borrowed_audience", "search_seat", "official_tap"},
    "adoption": {"product_embedded", "compound_loop", "proven_demand", "rule_window"},
    "commercial": {"competitor_events", "paid_amplify", "value_exchange", "alliance_bundle"},
}

# 阶段 → 加分机制面（冷启动先建信任；放量期靠结构与付费杠杆）
PHASE_MECHANISMS = {
    "cold_start": {"trust_nodes", "borrowed_audience", "proven_demand"},
    "scale": {"compound_loop", "paid_amplify", "volume_probability", "own_the_venue"},
}


def recommend(facts: Dict[str, Any], goal_id: str = "", *, channels: Optional[List[str]] = None,
              phase: str = "cold_start", risk_max: str = "white",
              max_picks: int = 6, include_stale: bool = False,
              today: Optional[str] = None, strategy_context=None, proposal=None,
              adapter=None, data=None) -> Dict[str, Any]:
    """按产品事实包（可选目标）选一个战术组合，返回入选理由与完整战术参数。

    打分（透明规则）：
      +3 机制命中目标族优先面（目标决定打法方向，权重最高）
      +2 status=usable（证据与执行参数成熟）
      +2 渠道匹配（已有账号平台）或通用渠道
      +1 机制命中阶段面
    机制多样性：同一机制最多入选 2 条；过期证据默认排除（衰减定律）。
    """
    if phase not in PHASE_MECHANISMS:
        raise ValueError(f"phase 应为 {'/'.join(PHASE_MECHANISMS)} 之一: {phase}")
    if risk_max not in _ALLOWED_RISK:
        raise ValueError(f"risk_max 必须是 {'/'.join(RISK_ORDER)} 之一: {risk_max}")

    # 目标族：优先从 goals 注册表取，取不到按 awareness 处理（增长初期默认）
    family = "awareness"
    goal_note = ""
    if goal_id:
        try:
            from core.goals import get as goal_get
            family = goal_get(goal_id).get("family", family)
        except Exception as exc:  # 目标库不可用时降级并如实说明
            goal_note = f"目标 {goal_id} 读取失败（{type(exc).__name__}），按 awareness 处理"
    family_set = FAMILY_MECHANISMS.get(family, FAMILY_MECHANISMS["awareness"])
    phase_set = PHASE_MECHANISMS[phase]

    owned = set((facts.get("owned_assets") or {}).get("platforms") or [])
    wanted_channels = set(channels) if channels is not None else owned
    if type(max_picks) is not int or not 0 <= max_picks <= 50:
        raise ValueError("max_picks 必须是 0-50 的整数")
    ceiling = RISK_ORDER.index(risk_max)
    stale_ids = set() if include_stale else {x["id"] for x in stale(today)}

    scored = []
    for tid, t in TACTICS.items():
        if tid in stale_ids or RISK_ORDER.index(t["risk"]) > ceiling:
            continue
        reasons = []
        score = 0
        if t["mechanism"] in family_set:
            score += 3
            reasons.append(f"命中{family}目标的优先机制：{MECHANISMS[t['mechanism']]['name']}")
        if t["status"] == "usable":
            score += 2
            reasons.append("执行参数与证据成熟（usable）")
        if t["channel"] in GENERIC_CHANNELS or t["channel"] in wanted_channels:
            score += 2
            reasons.append(f"渠道可用（{t['channel']}）")
        elif wanted_channels:
            continue  # 有明确渠道范围时，范围外平台战术不入选
        if t["mechanism"] in phase_set:
            score += 1
            reasons.append(f"适配{phase}阶段")
        scored.append((score, tid, t, reasons))

    scored.sort(key=lambda x: (-x[0], x[1]))
    picks: List[Dict[str, Any]] = []
    mech_count: Dict[str, int] = {}
    for score, tid, t, reasons in scored:
        if len(picks) >= max_picks:
            break
        m = t["mechanism"]
        if mech_count.get(m, 0) >= 2:
            continue  # 机制多样性：同机制最多 2 条
        mech_count[m] = mech_count.get(m, 0) + 1
        picks.append({
            "id": tid, "name": t["name"], "mechanism": m,
            "mechanism_name": MECHANISMS[m]["name"],
            "channel": t["channel"], "status": t["status"], "risk": t["risk"],
            "idea": t["idea"], "steps": t["steps"],
            "quota": t.get("quota") or {}, "caution": t["caution"],
            "score": score, "why": reasons,
        })
    notes = [goal_note] if goal_note else []
    if not picks:
        notes.append("没有同时满足渠道与风险约束的战术：放宽 --risk-max 或 --include-stale")
    from core import strategy_intelligence
    context = dict(strategy_context or {})
    context.setdefault("intent", family)
    context.setdefault("stage", "early" if phase == "cold_start" else "growth")
    context.setdefault("goal", goal_id or family)
    context.setdefault("facts", facts)
    context.setdefault("channels", sorted(wanted_channels))
    context["risk_max"] = risk_max
    decision = strategy_intelligence.select_strategy(context, with_examples=False, proposal=proposal,
                                                   adapter=adapter, data=data)
    if decision["selection_mode"] == "host_decision":
        plan = decision["portfolio"]["plan"]
        active = plan["phases"][0] if plan["phases"] else {}
        picks = []
        for key in active.get("choices", []):
            if key in TACTICS:
                row = spec(key)
                picks.append(dict(row, mechanism_name=MECHANISMS[row["mechanism"]]["name"],
                                  why=[active["rationale"]]))
    return {"family": family, "phase": phase, "risk_max": risk_max, "picks": picks, "notes": notes,
            "selection_mode": decision["selection_mode"], "portfolio": decision["portfolio"]}



def stale(today: Optional[str] = None) -> List[Dict[str, Any]]:
    """证据到期未复核的战术（机会随采用人数衰减，过期战术先复核再使用）。"""
    today = today or date.today().isoformat()
    out = []
    for tid, t in TACTICS.items():
        days = (date.fromisoformat(today) - date.fromisoformat(t["evidence_date"])).days
        if days > t["revalidate_days"]:
            out.append({"id": tid, "name": t["name"],
                        "evidence_date": t["evidence_date"],
                        "revalidate_days": t["revalidate_days"], "days_since": days})
    return out


def lint() -> List[str]:
    """注册表不变量；空列表=通过。测试与 mkt tactic lint 共用。"""
    errs: List[str] = []
    for tid, t in TACTICS.items():
        if not tid or not tid.replace("-", "a").replace("_", "a").isalnum():
            errs.append(f"{tid}: id 应为小写连字符")
        for field in ("name", "channel", "mechanism", "status", "risk",
                      "idea", "steps", "evidence", "evidence_date", "revalidate_days"):
            if not t.get(field):
                errs.append(f"{tid}: 缺字段 {field}")
        if t.get("mechanism") not in MECHANISMS:
            errs.append(f"{tid}: 未知机制 {t.get('mechanism')!r}")
        if t.get("status") not in _ALLOWED_STATUS:
            errs.append(f"{tid}: status 应为 usable/proposed")
        if t.get("risk") not in _ALLOWED_RISK:
            errs.append(f"{tid}: risk 应为 {'/'.join(RISK_ORDER)}")
        if t.get("status") == "usable":
            for field in ("quota", "verdict_metrics", "caution"):
                if not t.get(field):
                    errs.append(f"{tid}: usable 战术必须有 {field}")
        q = t.get("quota") or {}
        if q.get("daily_min") is not None and q.get("daily_cap") is not None \
                and q["daily_min"] > q["daily_cap"]:
            errs.append(f"{tid}: daily_min 大于 daily_cap")
        try:
            date.fromisoformat(str(t.get("evidence_date")))
        except (TypeError, ValueError):
            errs.append(f"{tid}: evidence_date 应为 YYYY-MM-DD")
        if not isinstance(t.get("revalidate_days"), int) or t["revalidate_days"] <= 0:
            errs.append(f"{tid}: revalidate_days 应为正整数")
    seen = set()
    for f in FORBIDDEN:
        for field in ("id", "name", "why", "evidence"):
            if not f.get(field):
                errs.append(f"FORBIDDEN {f.get('id')}: 缺字段 {field}")
        if f.get("id") in seen:
            errs.append(f"FORBIDDEN id 重复: {f.get('id')}")
        seen.add(f.get("id"))
    return errs


# 机制族 → 研究轮次出处（总表与研究报告的对照索引）
MECHANISM_ROUNDS = {
    "borrowed_audience": "I", "proven_demand": "I", "search_seat": "I",
    "official_tap": "I", "volume_probability": "I", "rule_window": "I", "story_pull": "I",
    "trust_nodes": "II", "sequence_window": "II", "compound_loop": "II",
    "product_embedded": "III", "value_exchange": "III",
    "paid_amplify": "III", "competitor_events": "III",
    "own_the_venue": "IV", "alliance_bundle": "IV", "event_waves": "IV",
    "radical_transparency": "IV", "agent_surfaces": "IV",
    "diagnostic_probe": "V（2026-11-17 采集）",
}


def render_index() -> str:
    """按机制族渲染手册总表（markdown），供 docs/playbooks/战术/ 落盘。"""
    lines = [
        "# 非常规增长战术总表",
        "",
        "> 结构化数据在 `core/tactics.py`（TACTICS 注册表）。这里是人读版，"
        "两边靠 `mkt tactic lint` 与本表生成函数对齐。",
        "> 来源综述：2026-11-14 经验语料库（约 620 篇）+ 四轮外部研究"
        "（I 平台战术 / II 目标选择与次序 / III 产品内生与价值交换 / IV 自建场地与 Agent 位）。",
        "",
        "| 轮 | 机制族 |",
        "|---|---|",
    ]
    for mid, m in MECHANISMS.items():
        lines.append(f"| {MECHANISM_ROUNDS.get(mid, '?')} | {m['name']}（{mid}） |")
    lines.append("")
    for mid, m in MECHANISMS.items():
        lines += [f"## {m['name']}（研究 {MECHANISM_ROUNDS.get(mid, '?')}）", "",
                  f"原理：{m['principle']}", "",
                  f"开工前先问：{m['ask']}", ""]
        for tid, t in TACTICS.items():
            if t["mechanism"] != mid:
                continue
            risk = RISK_GRADES[t["risk"]].split("：", 1)[0]
            lines.append(f"- **{t['name']}**（`{tid}`｜{t['channel']}｜{risk}｜{t['status']}）：{t['idea']}")
        lines.append("")
    lines += ["## 已证伪，不要做", ""]
    for f in FORBIDDEN:
        lines.append(f"- **{f['name']}**：{f['why']}（{f['evidence']}）")
    lines += [
        "",
        "风险分档：",
        "",
    ]
    for key in RISK_ORDER:
        lines.append(f"- {RISK_GRADES[key]}")
    lines.append("")
    return "\n".join(lines)
