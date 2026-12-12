#!/usr/bin/env python3
"""Result-loop v2 facade composed of focused mixins.

The behavior lives in ``grow_v2_core``, ``grow_v2_planning``,
``grow_v2_execution``, ``grow_v2_delivery`` and ``grow_v2_analysis``. This
module keeps the public ``GrowRunV2`` name and the daily report renderer.
"""
from __future__ import annotations

from .grow_v2_common import *  # noqa: F401,F403
from .grow_v2_core import CoreMixin
from .grow_v2_planning import PlanningMixin
from .grow_v2_execution import ExecutionMixin
from .grow_v2_delivery import DeliveryMixin
from .grow_v2_analysis import AnalysisMixin


class GrowRunV2(CoreMixin, PlanningMixin, ExecutionMixin, DeliveryMixin, AnalysisMixin):
    """Result-loop v2 read/write and lifecycle facade."""

    def __init__(self, path):
        self.path = Path(path)

    @staticmethod
    def render_daily(card: Dict[str, Any]) -> str:
        goal = card.get("goal") or {}
        pub = card.get("published") or {}
        readings = card.get("readings") or {}
        supply = card.get("supply") or {}
        guards = card.get("guardrails") or {}
        lines = [f"# 日结果 · {card.get('date')}（{card.get('run')}）", "",
                 f"目标：{goal.get('target_text') or goal.get('metric')}"
                 f"｜当前 {goal.get('current') if goal.get('current') is not None else '取不到'}"
                 f"｜基线 {goal.get('baseline') if goal.get('baseline') is not None else '取不到'}",
                 ""]
        lines += GrowRunV2._daily_business_main(card)
        lines += [
                 "## 附录：执行与核验明细",
                 "",
                 "| 口径 | 今天 |",
                 "|---|---|",
                 f"| 发布量（committed） | {pub.get('total', 0)}（计划 {pub.get('planned', 0)}） |",
                 f"| 曝光（昨日） | {readings.get('impressions') if readings.get('impressions') is not None else '取不到'} |",
                 f"| 关注者 | {readings.get('followers') if readings.get('followers') is not None else '取不到'} |",
                 f"| 供给（未来 3 天） | 已暂存 {supply.get('staged', 0)} 条"
                 f"{'，缺 ' + str(supply.get('gap')) + ' 条' if supply.get('gap') else ''} |",
                 "",
                 f"护栏：失败 {guards.get('failed', 0)}｜未知 "
                 f"{guards.get('indeterminate', 0)}｜重复拦截 "
                 f"{guards.get('duplicates', 0)}｜抑制跳过 {guards.get('suppressed', 0)}"]
        if readings.get("error"):
            lines.append(f"读数异常：{readings['error']}")
        layers = card.get("layers") or {}
        if layers:
            lines += ["", "## 三层结果", ""]
            for key, label in (("L1", "L1 执行"), ("L2", "L2 互动"),
                               ("L3", "L3 业务")):
                block = layers.get(key) or {}
                lines.append(f"- {label}（{block.get('state', 'UNKNOWN')}）："
                             f"{block.get('text', '')}")
            attribution = layers.get("attribution") or {}
            summary = attribution.get("summary") or {}
            if summary.get("total"):
                lines.append(
                    f"- 激活归因（非因果）：direct_receipt "
                    f"{summary.get('direct_receipt', 0)}｜assisted_observation "
                    f"{summary.get('assisted_observation', 0)}｜unattributed "
                    f"{summary.get('unattributed', 0)}")
        production = card.get("production") or {}
        if production:
            lines += ["", f"自动内容供给：本轮入队 {production.get('added', 0)} 条"]
            lines.extend(f"- {issue}" for issue in production.get("rejected", []))
            if production.get("error") or production.get("skipped"):
                lines.append(str(production.get("error") or production.get("skipped")))
        learning = card.get("learning") or {}
        if learning:
            lines += ["", "## 今日复盘", f"有效帖子样本：{learning.get('sample', 0)}",
                      str(learning.get("recommendation") or "继续采集")]
            if learning.get("review_required"):
                lines.append("复审：" + "；".join(
                    learning.get("review_reasons") or []))
            if learning.get("error"):
                lines.append(f"采集异常：{learning['error']}")
            lines.extend(f"- {c.get('detail', '')}" for c in learning.get("changes") or [])
        strategy = card.get("strategy") or {}
        if strategy:
            lines += ["", "## 策略建议（只读）",
                      f"- 状态：{strategy.get('status') or 'UNKNOWN'}"]
            plan = strategy.get("last_host_plan") or {}
            if plan:
                lines.append(f"- 上次宿主决定：{plan['reason']}；重新评估条件：{plan['revisit_when']}")
                for phase in plan.get("phases") or []:
                    lines.append(f"- {phase['start_when']}（{phase['scope']}）：{'、'.join(phase['choices'])}")
            adjustment = {} if plan else strategy.get("adjustment") or {}
            if adjustment:
                lines.append(f"- 下一步：{adjustment.get('action')}"
                             f"（{adjustment.get('reason') or '按当前结果调整'}）")
            elif strategy.get("missing_inputs"):
                lines.append("- 缺失输入：" + "、".join(
                    str(item) for item in strategy["missing_inputs"]))
            lines.append(f"- 边界：{strategy.get('basis')}")
        decision = card.get("decision") or {}
        lines += ["", "## 今天要不要调整",
                  "默认继续。看完上面的数，你也可以决定优化策略：",
                  f"- `mkt grow decide {card.get('run')} --action continue`",
                  f"- `mkt grow decide {card.get('run')} --action optimize --note '为什么'`"]
        if decision.get("last"):
            last = decision["last"]
            lines += ["", f"已完成决定：{last.get('action')}"
                          f"（{last.get('by') or '用户'}）"
                          + (f"：{last.get('note')}" if last.get("note") else "")]
        lines += ["", "边界：committed 只代表发出，不代表转化；读数 UNVERIFIED，"
                      "第一周人工对数后升级。", ""]
        return "\n".join(lines)


__all__ = ["GrowRunV2", "GrowError", "SCHEMA"]
