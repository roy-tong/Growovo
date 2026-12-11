#!/usr/bin/env python3
"""X 只读搜索的预算与冷却：搜索同样会触发 429。

2026-11-30 现场：挖矿按查询连续导航 + 滚动，一组 12 轮、每 10 分钟补跑
一次，把 X 搜索打出 429。发帖有限流，搜索也有限流；这里给只读搜索加
每小时查询上限、最小间隔和 429 冷却，并持久化到 state，进程重启后仍
生效。只读操作不占发帖额度，但同样要按节奏走。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

from core.storage import FileLock, atomic_write_text

DEFAULTS: Dict[str, Any] = {
    "max_queries_per_hour": 12,
    "min_gap_sec": 10,
    "cooldown_sec": 1800,
}
STATE_FILE = "search-budget-x.json"
RATE_LIMIT_MARKERS = (
    "rate limit", "too many requests", "429", "出错了", "请稍后重试",
    "暂时无法", "try again later", "something went wrong",
)


def _state_path(data_dir) -> Path:
    return Path(data_dir) / "state" / STATE_FILE


def _policy(data_dir) -> Dict[str, Any]:
    out = dict(DEFAULTS)
    try:
        payload = json.loads((Path(data_dir) / "policies" / "engagement-cycle.json")
                             .read_text(encoding="utf-8"))
        section = payload.get("search_budget")
        if isinstance(section, dict):
            for key in out:
                if key in section:
                    out[key] = int(section[key])
    except (OSError, ValueError):
        pass
    return out


def _load(path: Path) -> Dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        return {}


def _parse(value, now: datetime) -> Optional[datetime]:
    try:
        stamp = datetime.fromisoformat(str(value or ""))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.astimezone()


def is_rate_limited_text(text) -> bool:
    lowered = str(text or "").casefold()
    return any(marker in lowered for marker in RATE_LIMIT_MARKERS)


def check(data_dir, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """只读判断：本轮还能不能发搜索请求。"""
    cfg = _policy(data_dir)
    now = now or datetime.now().astimezone()
    payload = _load(_state_path(data_dir))
    until = _parse(payload.get("cooldown_until"), now)
    if until and now < until:
        return {"ok": False, "reason": "search_cooldown", "used": int(payload.get("count") or 0),
                "limit": cfg["max_queries_per_hour"],
                "cooldown_until": until.isoformat(timespec="seconds")}
    window = _parse(payload.get("window_start"), now)
    used = int(payload.get("count") or 0) if window and now - window < timedelta(hours=1) else 0
    last = _parse(payload.get("last_query_at"), now)
    wait = 0.0
    if last:
        wait = max(0.0, float(cfg["min_gap_sec"]) - (now - last).total_seconds())
    allowed = used < int(cfg["max_queries_per_hour"]) and wait <= 0
    reason = ""
    if used >= int(cfg["max_queries_per_hour"]):
        reason = "search_budget_exhausted"
    elif wait > 0:
        reason = "search_min_gap"
    return {"ok": allowed, "reason": reason, "used": used,
            "limit": int(cfg["max_queries_per_hour"]),
            "wait_sec": round(wait, 1),
            "cooldown_until": until.isoformat(timespec="seconds") if until else None}


def consume(data_dir, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """记一次搜索请求；窗口过期就重新开窗。"""
    cfg = _policy(data_dir)
    now = now or datetime.now().astimezone()
    path = _state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(path.with_suffix(path.suffix + ".lock")):
        payload = _load(path)
        window = _parse(payload.get("window_start"), now)
        if not window or now - window >= timedelta(hours=1):
            payload["window_start"] = now.isoformat(timespec="seconds")
            payload["count"] = 0
        payload["count"] = int(payload.get("count") or 0) + 1
        payload["last_query_at"] = now.isoformat(timespec="seconds")
        atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
    return {"used": int(payload["count"]), "limit": int(cfg["max_queries_per_hour"])}


def cooldown(data_dir, *, now: Optional[datetime] = None, seconds: Optional[int] = None,
             reason: str = "rate_limited") -> Dict[str, Any]:
    """遇到 429/限流页：整轮停止，写入冷却截止时间。"""
    cfg = _policy(data_dir)
    now = now or datetime.now().astimezone()
    until = now + timedelta(seconds=int(seconds or cfg["cooldown_sec"]))
    path = _state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(path.with_suffix(path.suffix + ".lock")):
        payload = _load(path)
        payload["cooldown_until"] = until.isoformat(timespec="seconds")
        payload["cooldown_reason"] = str(reason)[:200]
        atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
    return {"cooldown_until": until.isoformat(timespec="seconds"), "reason": reason}
