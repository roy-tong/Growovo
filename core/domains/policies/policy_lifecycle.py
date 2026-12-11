#!/usr/bin/env python3
"""策略生命周期只读报告：哪些规则真的在用、哪些该复验、哪些根本测不到。

为什么是「报告」而不是「引擎」
------------------------------
Growovo 现在积累的策略已经比真实使用量多。真正缺的不是又一套 Strategy
Engine，而是能回答四个问题的只读视图：

* 这条规则最近真的被执行过吗？
* 它拦下来的东西属于策略，还是候选/容量/平台事实？
* 哪些规则的复验期已经到了？
* 哪些维度**根本没有被记录**——不能拿「没数据」当成「没问题」。

数据来源只有既有的波次摘要（``data/state/engagement-<night>/wave-*.json``），
不新增采集、不改执行路径、不写任何文件。

边界
----
命中次数不是业务贡献；没命中不等于无效（可能只是这段时间没遇到适用场景）；
冲突频率和业务影响目前**没有被记录**，报告如实标 not_measured，不用 0 冒充。
本模块不删除、不降级、不自动改任何策略，只排复审顺序。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA = "growovo.policy-lifecycle/1"
BOUNDARY = ("只读统计：命中次数不是业务贡献，没命中不是无效；"
            "本报告不自动删除或降级任何策略，只排复审顺序")

#: 少于这么多波或这么多次计划动作时，不给淘汰/保留结论。
MIN_WAVES = 10
MIN_PLANNED = 200

#: 原因码 -> (阶段, 类别)。阶段与 ``effective_policy.PRECEDENCE`` 同名。
#: 类别区分「产品自己定的规则」和「其实不是策略的东西」，否则统计会把
#: 队列状态、容量上限和真正的门禁混成一张表。
CATALOG: Dict[str, Dict[str, str]] = {
    "suppressed": {"stage": "suppress", "category": "policy"},
    "paused": {"stage": "suppress", "category": "policy"},
    "global_pause": {"stage": "suppress", "category": "policy"},
    "protected_account": {"stage": "suppress", "category": "platform"},
    "target_isolated": {"stage": "suppress", "category": "platform"},
    "already_done": {"stage": "suppress", "category": "candidate"},
    "already_done_content": {"stage": "suppress", "category": "candidate"},
    "channel_hold": {"stage": "cooldown", "category": "policy"},
    "actor_cap": {"stage": "cooldown", "category": "policy"},
    "contact_cooldown": {"stage": "cooldown", "category": "policy"},
    "company_cooldown": {"stage": "cooldown", "category": "policy"},
    "identity_missing": {"stage": "identity", "category": "policy"},
    "scheduled_account_mismatch": {"stage": "identity", "category": "policy"},
    "approval_missing": {"stage": "approval", "category": "policy"},
    "approval_expired": {"stage": "approval", "category": "policy"},
    "permission_denied": {"stage": "approval", "category": "platform"},
    "platform_permission_required": {"stage": "approval", "category": "platform"},
    "safety_cap_missing": {"stage": "safety", "category": "policy"},
    "safety_cap_exhausted": {"stage": "safety", "category": "policy"},
    "x_link_in_body": {"stage": "content", "category": "policy"},
    "content_failed": {"stage": "content", "category": "policy"},
    "content_gate_blocked": {"stage": "content", "category": "policy"},
    "reply_context_missing": {"stage": "content", "category": "candidate"},
    "reply_context_incomplete": {"stage": "content", "category": "candidate"},
    "text_empty": {"stage": "content", "category": "candidate"},
    "target_required": {"stage": "content", "category": "candidate"},
    "target_invalid": {"stage": "content", "category": "candidate"},
    "duplicate_in_queue": {"stage": "eligibility", "category": "candidate"},
    "night_quota_exhausted": {"stage": "quota", "category": "policy"},
    "hour_quota_exhausted": {"stage": "quota", "category": "policy"},
    "daily_quota_exhausted": {"stage": "quota", "category": "policy"},
    "quota_exceeded": {"stage": "quota", "category": "policy"},
    "wave_target_met": {"stage": "eligibility", "category": "capacity"},
    "wave_budget": {"stage": "eligibility", "category": "capacity"},
}

#: 这些维度目前没有记录，报告里必须显式写出来。
NOT_MEASURED = {
    "conflicts": "每行只记第一个拒绝原因，看不到同一行被多条规则同时命中；"
                 "要测冲突需要把整条拒绝链记下来",
    "business_contribution": "波次摘要不按规则关联业务结果；命中次数不能读成有效",
    "negative_impact": "投诉、低质量互动与成本没有按规则归因",
    "applicability": "适用人群/产品只在策略卡里声明，没有和实际命中关联",
}

_CATEGORY_ORDER = ("policy", "platform", "candidate", "capacity", "unregistered")


def _today(now: Optional[Any] = None) -> date:
    if isinstance(now, datetime):
        return now.date()
    if isinstance(now, date):
        return now
    return date.today()


def _night_of(path: Path) -> str:
    """``engagement-2026-11-30`` -> ``2026-11-30``；传目录或传其中的文件都行。"""
    name = next((parent.name for parent in (path, *path.parents)
                 if parent.name.startswith("engagement-")), "")
    return name.split("engagement-", 1)[-1] if "engagement-" in name else ""


def wave_paths(data_dir: Any, *, days: int = 14, now: Optional[Any] = None) -> List[Path]:
    """窗口内的波次摘要文件，按夜间目录名过滤（不依赖文件 mtime）。"""
    root = Path(data_dir) / "state"
    if not root.is_dir():
        return []
    since = (_today(now) - timedelta(days=max(1, int(days)))).isoformat()
    out: List[Path] = []
    for folder in sorted(root.glob("engagement-*")):
        if not folder.is_dir():
            continue
        night = _night_of(folder)
        if night and night < since:
            continue
        from core.cycle_report import wave_files
        out.extend(wave_files(folder))
    return out


def collect(data_dir: Any, *, days: int = 14, now: Optional[Any] = None) -> Dict[str, Any]:
    """把窗口内的波次摘要折成按原因码的计数；只读，不写文件。"""
    paths = wave_paths(data_dir, days=days, now=now)
    reasons: Dict[str, Dict[str, Any]] = {}
    results: Dict[str, int] = {}
    by_night: Dict[str, int] = {}
    planned = 0
    skipped_total = 0
    waves = 0
    unreadable: List[str] = []
    first_night = ""
    last_night = ""
    for path in paths:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            unreadable.append(str(path))
            continue
        if not isinstance(doc, dict):
            unreadable.append(str(path))
            continue
        waves += 1
        night = str(doc.get("night") or _night_of(path))
        if night:
            first_night = min(first_night or night, night)
            last_night = max(last_night or night, night)
        planned += int(doc.get("planned") or 0)
        for row in doc.get("skipped") or []:
            reason = str(row.get("reason") or "unknown")
            skipped_total += 1
            if night:
                by_night[night] = by_night.get(night, 0) + 1
            entry = reasons.setdefault(reason, {"reason": reason, "hits": 0, "waves": set(),
                                                "channels": {}, "actions": {},
                                                "first_seen": night, "last_seen": night})
            entry["hits"] += 1
            entry["waves"].add(night)
            entry["first_seen"] = min(entry["first_seen"], night)
            entry["last_seen"] = max(entry["last_seen"], night)
            channel = str(row.get("channel") or "")
            action = str(row.get("action") or "")
            if channel:
                entry["channels"][channel] = entry["channels"].get(channel, 0) + 1
            if action:
                entry["actions"][action] = entry["actions"].get(action, 0) + 1
        for row in doc.get("results") or []:
            outcome = str(row.get("result") or "unknown")
            results[outcome] = results.get(outcome, 0) + 1
    for entry in reasons.values():
        entry["waves"] = len(entry["waves"])
    return {
        "waves": waves,
        "waves_files": len(paths),
        "unreadable": unreadable,
        "planned": planned,
        "skipped": skipped_total,
        "results": results,
        "reasons": reasons,
        "by_night": by_night,
        "from_night": first_night,
        "to_night": last_night,
    }


def _classify(reason: str) -> Dict[str, str]:
    return CATALOG.get(reason) or {"stage": "unclassified", "category": "unregistered"}


def _review_due(now: Optional[Any] = None) -> Dict[str, Any]:
    """到复验期的策略：平台卡复核窗口 + 共享知识规则的 review_after。"""
    today = _today(now).isoformat()
    out: Dict[str, Any] = {"platforms": [], "rules": [], "unavailable": ""}
    try:
        from core import platform_strategy
        out["platforms"] = platform_strategy.stale(on=today)
    except Exception as exc:  # noqa: BLE001 报告不能因为取不到策略卡就失败
        out["unavailable"] = "platform_strategy: %s" % exc
    try:
        from core import knowledge_bridge
        for platform in ("x", "xiaohongshu", "wechat", "zhihu", "douyin"):
            for topic, rule in sorted((knowledge_bridge.rules(platform) or {}).items()):
                review_after = str(rule.get("review_after") or "")
                if review_after and review_after <= today:
                    out["rules"].append({"rule_id": rule.get("rule_id"),
                                         "platform": platform, "topic": topic,
                                         "review_after": review_after})
    except Exception as exc:  # noqa: BLE001
        out["unavailable"] = (out["unavailable"] + "；" if out["unavailable"] else "") + \
            "knowledge_bridge: %s" % exc
    return out


def report(data_dir: Any, *, days: int = 14, now: Optional[Any] = None) -> Dict[str, Any]:
    """一份完整的只读生命周期视图；结论受样本量与「没测到的维度」约束。"""
    data = collect(data_dir, days=days, now=now)
    total_skips = data["skipped"] or 0
    planned = data["planned"] or 0
    rows: List[Dict[str, Any]] = []
    for reason, entry in data["reasons"].items():
        meta = _classify(reason)
        rows.append({
            "reason": reason,
            "stage": meta["stage"],
            "category": meta["category"],
            "hits": entry["hits"],
            "waves": entry["waves"],
            "share_of_skips": round(entry["hits"] / total_skips, 4) if total_skips else None,
            "per_1000_planned": round(entry["hits"] * 1000.0 / planned, 1) if planned else None,
            "first_seen": entry["first_seen"],
            "last_seen": entry["last_seen"],
            "channels": dict(sorted(entry["channels"].items(), key=lambda kv: -kv[1])),
            "actions": dict(sorted(entry["actions"].items(), key=lambda kv: -kv[1])),
        })
    rows.sort(key=lambda row: (-row["hits"], row["reason"]))
    hit = {row["reason"] for row in rows}
    never_hit = [{"reason": reason, "stage": meta["stage"], "category": meta["category"]}
                 for reason, meta in sorted(CATALOG.items())
                 if reason not in hit and meta["category"] == "policy"]
    unregistered = [row for row in rows if row["category"] == "unregistered"]
    insufficient = data["waves"] < MIN_WAVES or planned < MIN_PLANNED
    review_due = _review_due(now)
    # 一个夜晚就能占掉大半拒绝量（队列很长的夜里，每条没排上的候选都记一次）。
    # 不把集中度写出来，总量会被读成「每天都在发生」。
    by_night = dict(data.get("by_night") or {})
    busiest = max(by_night.items(), key=lambda kv: kv[1]) if by_night else ("", 0)
    return {
        "schema": SCHEMA,
        "window": {"days": int(days), "from_night": data["from_night"],
                   "to_night": data["to_night"], "waves": data["waves"],
                   "wave_files": data["waves_files"], "planned": planned,
                   "skipped": total_skips, "results": dict(sorted(data["results"].items())),
                   "unreadable": data["unreadable"], "nights": len(by_night),
                   "busiest_night": busiest[0],
                   "busiest_night_share": round(busiest[1] / total_skips, 3) if total_skips else None},
        "rules": rows,
        "never_hit_policy_rules": never_hit,
        "unregistered_reasons": unregistered,
        "review_due": review_due,
        # 样本不足时不给淘汰结论：把「没数据」读成「该删」是这份报告最危险的误用。
        "sample": {"sufficient": not insufficient,
                   "min_waves": MIN_WAVES, "min_planned": MIN_PLANNED,
                   "wording": "" if not insufficient else
                   "样本不足（%d 波 / %d 次计划），只列清单，不判断哪条策略该淘汰"
                   % (data["waves"], planned)},
        "not_measured": dict(NOT_MEASURED),
        "boundary": BOUNDARY,
    }


def render(payload: Dict[str, Any]) -> str:
    window = payload["window"]
    lines = ["策略生命周期（只读）：%s ~ %s，%d 波、计划 %d 次、拒绝 %d 次"
             % (window["from_night"] or "-", window["to_night"] or "-",
                window["waves"], window["planned"], window["skipped"])]
    if window["unreadable"]:
        lines.append("  读不出来的波次文件 %d 个（未计入统计）" % len(window["unreadable"]))
    if window.get("busiest_night_share"):
        lines.append("  %d 个夜间；最集中的 %s 占拒绝量 %.0f%%"
                     % (window["nights"], window["busiest_night"],
                        window["busiest_night_share"] * 100))
    policy = [row for row in payload["rules"] if row["category"] == "policy"]
    other = [row for row in payload["rules"] if row["category"] != "policy"]
    if policy:
        lines.append("\n产品规则命中（按次数）：")
        for row in policy[:15]:
            share = "-" if row["share_of_skips"] is None else "%.0f%%" % (row["share_of_skips"] * 100)
            lines.append("  %-32s %5d 次 / %2d 波 / 占拒绝 %s / 最近 %s"
                         % (row["reason"], row["hits"], row["waves"], share,
                            row["last_seen"] or "-"))
    if other:
        lines.append("\n不是策略的拒绝（候选状态 / 容量 / 平台事实）：")
        for row in other[:10]:
            lines.append("  %-32s %5d 次（%s）" % (row["reason"], row["hits"], row["category"]))
    if payload["unregistered_reasons"]:
        lines.append("\n未登记分类的原因码（先补 CATALOG，再谈生命周期）：")
        for row in payload["unregistered_reasons"]:
            lines.append("  %-32s %5d 次" % (row["reason"], row["hits"]))
    if payload["never_hit_policy_rules"]:
        lines.append("\n窗口内没命中的产品规则（复审判据之一，不等于无效）：")
        for row in payload["never_hit_policy_rules"]:
            lines.append("  %-32s %s" % (row["reason"], row["stage"]))
    due = payload["review_due"]
    if due.get("platforms") or due.get("rules"):
        lines.append("\n到复验期的策略：")
        for row in due.get("platforms") or []:
            lines.append("  平台卡 %-12s 复核于 %s（%s 天前）"
                         % (row["platform"], row.get("reviewed_at") or "-", row.get("age_days")))
        for row in (due.get("rules") or [])[:10]:
            lines.append("  规则 %-32s review_after %s"
                         % (row["rule_id"], row["review_after"]))
    elif due.get("unavailable"):
        lines.append("\n复验期读不出来：%s" % due["unavailable"])
    lines.append("\n还没测的维度（不当成 0）：")
    for key, text in payload["not_measured"].items():
        lines.append("  %-22s %s" % (key, text))
    if not payload["sample"]["sufficient"]:
        lines.append("\n样本：%s" % payload["sample"]["wording"])
    lines.append("\n边界：%s" % payload["boundary"])
    return "\n".join(lines)
