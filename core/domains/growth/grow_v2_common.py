"""Shared imports, constants and helpers for the GrowRunV2 mixins."""
from __future__ import annotations

from __future__ import annotations

import json
import hashlib
import os
import shlex
import sys
import time
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.grow_lock import locked, run_lock
from core import grow_schedule as gs
from core import platform_caps, result_card, task_state
from core.attribution import OutcomeLedger
from core.grow_compile import SCHEMA, CompileError, compile_run
from core.ledger import Ledger
from core.safety import is_paused

HEARTBEAT_DEFAULT = 30
QUOTA_ATTENTION_BELOW = 0.5
SCALE_UP_RATIO = 1.25
SCALE_UP_CAP_RATIO = 2.0
READING_MISS_ATTENTION = 3
STALE_DAYS = 2


class GrowError(RuntimeError):
    """闭环操作失败。requires_procurement 拒绝携带结构化 payload（§5）。"""

    def __init__(self, message, payload=None):
        super().__init__(message)
        self.payload = payload


def _today() -> str:
    return date.today().isoformat()


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _belongs(campaign: str, run_id: str) -> bool:
    return campaign == run_id or campaign.startswith(run_id + "-")


def _default_window(data: Dict[str, Any]) -> str:
    windows = data.get("windows") or {}
    audience = windows.get("audience") or gs.DEFAULT_AUDIENCE
    local = windows.get("local") or gs.DEFAULT_WINDOWS["local"]
    parts = []
    for pair in local:
        lo, hi = float(pair[0]), float(pair[1])
        parts.append(f"{int(lo):02d}:{int(round((lo - int(lo)) * 60)):02d}-"
                     f"{int(hi):02d}:{int(round((hi - int(hi)) * 60)):02d}")
    return ",".join(parts) + f"@{audience}"


def _fmt_window(lo: float, hi: float) -> str:
    def one(v: float) -> str:
        h = int(v)
        m = int(round((v - h) * 60))
        return f"{h:02d}:{m:02d}"
    return f"{one(float(lo))}-{one(float(hi))}"


def _load_json(path: Path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
