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

def policy_load_report(data_dir) -> Dict[str, Any]:
    """这份策略文件到底是怎么来的：读到了、没有、还是读坏了；哪些键来自文件。

    为什么需要这个：`load_policy` 在文件写坏时会回落到 `DEFAULT_POLICY`。
    回落本身是对的（不能因为配置写坏就整晚不干活），但**不能说都不说**——
    默认节奏和用户配的节奏可以差很远，降级跑完的报告看起来和正常跑完一模一样。
    `effective_policy.sha256` 还会给这次降级盖一个"确定性"的章，反而更像正常。

    所以降级必须留痕：报告里有 `status`，人能看到 `error`，测试能断言它。
    合并本身在 `policy_source`；这里只保留既有字段名和告警节奏。
    """
    return _policy_source_report(data_dir)

def _warn_policy_degraded(report: Dict[str, Any]) -> None:
    """降级只警告一次，避免每波刷屏；但只要发生过就必须有人看得见。

    只对"文件在、但用不了"告警。文件不存在（missing）是新装或刻意不配置的正常状态，
    对它告警会训练人忽略这条警告，反而盖住真正的问题。missing 仍会进
    `policy_load` 字段和 run manifest，需要时可查。
    """
    status = str(report.get('status') or '')
    if status not in (POLICY_LOAD_INVALID, POLICY_LOAD_UNREADABLE):
        return
    key = (status, str(report.get('path') or ''))
    if key in _WARNED_POLICY_LOADS:
        return
    _WARNED_POLICY_LOADS.add(key)
    print('警告：策略文件不可用，已回落到内置缺省节奏（%s）：%s — %s' % (status, report.get('path'), report.get('error')), file=sys.stderr)

def load_policy(data_dir) -> Dict[str, Any]:
    """读 data/policies/engagement-cycle.json；缺失字段回落到保守缺省。

    合并规则、逐键来源、下限抬升都在 `policy_source.load()`，本函数只负责
    按既有节奏告警：文件在但用不了时向 stderr 说一次。静默降级会让定时任务
    在错误前提下正常跑完，这是不能接受的。
    """
    loaded = _policy_source_load(data_dir)
    _warn_policy_degraded(loaded['report'])
    return loaded['policy']

def quota_enforced(policy: Dict[str, Any]) -> bool:
    """配额上限是否拦截业务。

    Owner 2026-11-22：删除配额上限，配额计算的偏差不该让业务发不出去。
    策略里显式写 quota.enforce=false 时只记账、不拒绝；缺省保持旧行为，
    以便回滚和测试默认口径不变。
    """
    quota = policy.get('quota') or {}
    value = quota.get('enforce', True)
    if isinstance(value, str):
        return value.strip().lower() not in ('false', '0', 'no', 'off')
    return bool(value)

def budget_rows(policy: Dict[str, Any], *, used: Dict[str, Any], throttle=None) -> Dict[str, Dict[str, Any]]:
    """每个动作的夜间配置目标与今晚真正可达的目标。

    夜间目标必须装得进平台日额度：跨过本地午夜不等于平台重新给了一天的
    额度，所以 effective_per_night = min(per_night, daily_cap)。这样报告
    不会再拿 120/夜 去对比一个只有 48 额度的账号，制造虚假缺口。

    quota.enforce=false 时不再展示日额度与压减（只保留已用计数），
    effective 就是配置目标，避免报表继续用配额口径解释发不出去。
    """
    enforced = quota_enforced(policy)
    rows: Dict[str, Dict[str, Any]] = {}
    for (channel, actions) in (policy.get('platforms') or {}).items():
        for (action, spec) in (actions or {}).items():
            if not isinstance(spec, dict):
                continue
            key = '%s/%s' % (channel, action)
            configured = int(spec.get('per_night') or 0)
            night_used = int((used.get('night') or {}).get(key, 0))
            day_cap = day_used = day_left = None
            if throttle is not None and enforced:
                try:
                    (_, _, _, cap) = throttle.policy(channel, action)
                    if cap is not None:
                        day_cap = int(cap)
                        day_used = int(throttle.daily_used(channel, action))
                        day_left = max(0, day_cap - day_used)
                except Exception:
                    day_cap = day_used = day_left = None
            effective = configured
            if configured and day_cap is not None:
                effective = min(configured, day_cap)
            elif day_cap is not None:
                effective = day_cap
            rows[key] = {'configured_per_night': configured, 'effective_per_night': effective, 'capped_by_daily_budget': bool(configured and day_cap is not None and (configured > day_cap)), 'night_used': night_used, 'night_left': max(0, effective - night_used) if enforced else None, 'day_cap': day_cap, 'day_used': day_used, 'day_left': day_left}
    return rows

def _stale_limit(policy: Dict[str, Any]) -> int:
    return int(float((policy.get('queue') or {}).get('max_age_hours', 12)) * 3600)

def _rate_limit_open(record):
    if 'manual_resume_required' in record:
        return bool(record['manual_resume_required'])
    return bool(re.search('\\b429\\b', str(record.get('reason') or '')))

def acknowledge_rate_limit(data_dir, night, channel, *, by, evidence):
    _dt.date.fromisoformat(night)
    if channel not in {'x', 'github', 'discord'} or not by.strip() or (not evidence.strip()):
        raise ValueError('需要原停止日期、渠道、负责人和账号恢复证据')
    from core.storage import FileLock
    with FileLock(_lock_path(data_dir)):
        record = stop_record(data_dir, night, channel) or {}
        if record.get('requires_human_resolution') or not _rate_limit_open(record):
            raise ValueError('只能处置具名限流记录，未知回执需另行裁决')
        record.update(manual_resume_required=False, resumed_by=by, resume_evidence=evidence, resumed_at=_now().isoformat())
        _atomic_write_text(stop_path(data_dir, night, channel), json.dumps(record, ensure_ascii=False))
    return {'ok': True, 'writes': 0, 'channel': channel, 'night': night}

def quota_snapshot(data_dir, *, now: Optional[_dt.datetime]=None) -> Dict[str, Any]:
    """只读展示：今夜与近一小时已用额度、各渠道剩余。

    quota.enforce=false 时上限与剩余一律输出 null，只留已用计数，
    避免报表继续用配额口径解释业务结果。
    """
    data_dir = Path(data_dir)
    policy = load_policy(data_dir)
    now = now or _now()
    used = usage(Ledger(data_dir / 'ledger.jsonl'), policy, now=now)
    enforced = quota_enforced(policy)
    rows = {}
    throttle = Throttle(data_dir / 'state')
    budget = budget_rows(policy, used=used, throttle=throttle)
    for (channel, actions) in (policy.get('platforms') or {}).items():
        for (action, spec) in (actions or {}).items():
            if not isinstance(spec, dict):
                continue
            key = '%s/%s' % (channel, action)
            night = int(spec.get('per_night') or 0)
            hour = int(spec.get('per_hour') or 0)
            b = budget.get(key) or {}
            night_used = used['night'].get(key, 0)
            day_cap = b.get('day_cap')
            day_used = b.get('day_used')
            day_left = b.get('day_left')
            rows[key] = {'night_used': night_used, 'night_cap': night if enforced else None, 'night_left': max(0, night - night_used) if enforced else None, 'effective_night_cap': b.get('effective_per_night', night), 'effective_night_left': b.get('night_left', max(0, night - night_used)) if enforced else None, 'capped_by_daily_budget': bool(b.get('capped_by_daily_budget')), 'hour_used': used['hour'].get(key, 0), 'hour_cap': hour if enforced else None, 'hour_left': max(0, hour - used['hour'].get(key, 0)) if enforced else None, 'day_used': day_used, 'day_cap': day_cap, 'day_left': day_left, 'min_gap_sec': int(spec.get('min_gap_sec') or 0)}
    return {'now': now.isoformat(timespec='seconds'), 'in_window': night_start(now, policy) is not None, 'hour_mode': hour_mode(policy), 'enforced': enforced, 'night_start': used['night_start'], 'quotas': rows, 'budget': budget, 'safety': safety_rows(policy, used=used)}
