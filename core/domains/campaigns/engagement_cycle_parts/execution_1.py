from __future__ import annotations
from dataclasses import MISSING as _LAZY_DEFAULT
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

def run(data_dir, *, go: bool=False, queue_path=None, max_actions: int=0, wave_id: str='', budget_sec: int=3000, session: str='', prefetch: Optional[bool]=None, auto_inbox: Optional[bool]=None, preflight: Optional[bool]=None, inbox_writer=None, log=_LAZY_DEFAULT, now=None) -> Dict[str, Any]:
    """串行执行真实波次；dry-run 保持只读且不占用执行锁。"""
    if log is _LAZY_DEFAULT:
        log = print
    if not go:
        return _run(data_dir, go=False, queue_path=queue_path, max_actions=max_actions, wave_id=wave_id, budget_sec=budget_sec, session=session, prefetch=prefetch, auto_inbox=auto_inbox, preflight=preflight, inbox_writer=inbox_writer, log=log, now=now)
    lock_file = _lock_path(data_dir)
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_file.open('a+')
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return {'ok': False, 'reason': 'wave_already_running', 'lock_path': str(lock_file)}
    except OSError as exc:
        return {'ok': False, 'reason': 'wave_lock_unavailable', 'error': str(exc)}
    try:
        return _run(data_dir, go=True, queue_path=queue_path, max_actions=max_actions, wave_id=wave_id, budget_sec=budget_sec, session=session, prefetch=prefetch, auto_inbox=auto_inbox, preflight=preflight, inbox_writer=inbox_writer, log=log, now=now)
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()
