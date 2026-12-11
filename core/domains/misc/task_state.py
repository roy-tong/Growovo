"""Canonical task states shared by grow-v2, growth-service and engagement waves.

G-05 的第一步不是合并三套状态机，而是先给它们一张共同的阅读表：每个层
保留自己的状态词汇，投影到统一的运行/等待/完成语义。报告可以据此跨层
对账，但任何一层都不能因为投影而改变自己的状态转移。

未知状态保持 `unknown`，不猜成 pending 或 blocked。
"""
from __future__ import annotations

from typing import Any, Dict

SCHEMA = "growovo.task-state/1"

STATES = ("pending", "in_progress", "waiting_external", "waiting_user",
          "completed", "blocked", "unknown")

# 各层原始状态 → 统一状态。只登记已经存在的状态；新增状态必须同时登记，
# 否则会以 unknown 暴露出来，而不是被静默归入某一类。
LAYER_STATUS = {
    "grow_v2": {
        "planned": "pending",
        "active": "in_progress",
        "paused": "waiting_user",
        "needs_attention": "blocked",
        "completed": "completed",
    },
    "growth_service": {
        "pending": "pending",
        "active": "in_progress",
        "in_progress": "in_progress",
        "waiting_manual": "waiting_user",
        "waiting_verification": "waiting_external",
        "completed": "completed",
        "blocked": "blocked",
    },
    "engagement_wave": {
        "planned": "pending",
        "running": "in_progress",
        "needs_review": "waiting_user",
        "completed": "completed",
        "blocked": "blocked",
        "interrupted": "blocked",
    },
}

BOUNDARY = ("统一状态是只读投影，不替换各层状态机；未知状态保持 unknown，"
            "不推断为 pending 或 blocked")


def normalize(layer: str, status: Any) -> Dict[str, Any]:
    """把某一层的原始状态投影到统一状态；未知值保持 unknown。"""
    raw = str(status or "").strip()
    mapping = LAYER_STATUS.get(str(layer))
    if mapping is None:
        return {"schema": SCHEMA, "layer": str(layer), "raw": raw,
                "state": "unknown", "known": False, "boundary": BOUNDARY}
    state = mapping.get(raw)
    return {"schema": SCHEMA, "layer": str(layer), "raw": raw,
            "state": state or "unknown", "known": state is not None,
            "boundary": BOUNDARY}


def contract() -> Dict[str, Any]:
    """完整契约，供文档、报告与测试读取。"""
    return {"schema": SCHEMA, "states": list(STATES),
            "layers": {layer: dict(mapping) for layer, mapping in LAYER_STATUS.items()},
            "boundary": BOUNDARY}
