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

def wave_summary_path(data_dir, night: str, wave: str, job_id: str='') -> Path:
    """Keep every wave summary flat under engagement-<night>/.

    The wave label is user text and may contain `/`; using it raw nested the
    summary file and made `receipts`/`postmortem` miss it. The scheduled job id
    is stable ASCII and unique per run, so prefer it when present. The `wave`
    field inside the JSON keeps the original label.
    """
    stem = _safe_path_component(job_id) if str(job_id or '').strip() else _safe_path_component(wave)
    return Path(data_dir) / 'state' / ('engagement-%s' % night) / ('wave-%s.json' % stem)
