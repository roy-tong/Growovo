from __future__ import annotations
import datetime as _dt
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from core.ledger import Ledger, TARGET_BLOCKED
from core.throttle import Throttle
from core import content_rules
from core import supply_pool
from core import transports
from core.policy_source import DEFAULT_PLAN, DEFAULT_POLICY, DEFAULT_WAVE_BUDGET_SEC, FLOORS, POLICY_LOAD_INVALID, POLICY_LOAD_MISSING, POLICY_LOAD_OK, POLICY_LOAD_UNREADABLE, feasibility as _policy_source_feasibility, load as _policy_source_load, plan_of as _policy_source_plan, report as _policy_source_report, wave_budget_sec
from core.operations_log import CONTENT_BEARING_WRITE_ACTIONS as TEXT_REQUIRED_ACTIONS

def mark_stopped(data_dir, night: str, channel: str, reason: str, requires_human_resolution: bool=False, unresolved_ref: str='', reset_at: str='') -> Path:
    path = stop_path(data_dir, night, channel)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {'channel': channel, 'night': night, 'reason': reason, 'at': _now().isoformat(timespec='seconds')}
    from core import scheduled_scope
    if scheduled_scope.account(channel):
        payload['account'] = scheduled_scope.account(channel)
    if reset_at:
        payload['reset_at'] = str(reset_at)
    payload['repeat_stops'] = _recent_stop_count(data_dir, night, channel)
    if re.search('\\b429\\b', reason):
        payload['manual_resume_required'] = True
    if requires_human_resolution:
        payload['requires_human_resolution'] = True
        payload['unresolved_ref'] = unresolved_ref
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False))
    return path

def _safe_path_component(value, fallback: str='wave') -> str:
    """Filesystem-safe component for a wave label or job id."""
    text = re.sub('[^A-Za-z0-9._-]+', '-', str(value or '')).strip('-.')
    raw = str(value or '')
    if text != raw or len(text) > 180:
        return (text[:160] or fallback) + '-' + hashlib.sha256(raw.encode()).hexdigest()[:16]
    return text or fallback

def smoke() -> Dict[str, Any]:
    """不联网自检：窗口边界、渠道间隔、空队列计划。"""
    policy = json.loads(json.dumps(DEFAULT_POLICY))
    tz = _dt.timezone(_dt.timedelta(hours=8))
    checks = {'window_evening': night_start(_dt.datetime(2026, 11, 20, 22, 2, tzinfo=tz), policy) is not None, 'window_morning': night_start(_dt.datetime(2026, 11, 21, 6, 59, tzinfo=tz), policy) is not None, 'window_outside': night_start(_dt.datetime(2026, 11, 21, 12, 0, tzinfo=tz), policy) is None, 'x_gap': action_gap(policy, 'x', 'publish') >= FLOORS['platforms.x.publish.min_gap_sec'] and action_gap(policy, 'x', 'reply') >= FLOORS['platforms.x.reply.min_gap_sec'], 'discord_gap': channel_gap(policy, 'discord') >= 25}
    return {'ok': all(checks.values()), 'checks': checks}
