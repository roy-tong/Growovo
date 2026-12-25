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

def wave_gap_state(planned, attempted, *, stopped=None, deferred=None, deferred_channels=None) -> Dict[str, Any]:
    """波次缺口对账：计划多少、执行多少、没执行的是不是都有记录。

    缺口按「已记录的原因」**逐条**扣减，扣不掉的才算静默中断。初版只看
    `stopped` / `deferred_channels` 是否为空，两头都错：`wave_budget`、
    `stop_probe_pending` 这类有原因的推迟被判成静默中断（142 个真实波次里 7 个，
    缺口 24 条、推迟记录也正好 24 条），而 2026-11-29 首波（计划 20、完成 5）
    因为 `stopped` 里写着 `bridge: identity_unavailable` 反而不判。

    现在的判据只有一条：`unexplained = gap - len(deferred)`，扣不掉的才报。
    `stopped` 是**渠道级**记录，说不清是哪几条任务掉了，所以它不再免掉判定，
    只把 `incomplete_reason` 从"完全没原因"改成分渠道的口径。渠道停手时
    遗留的任务会逐条补 `deferred` 行（`channel_stopped:*`），账因此是平的。
    """
    planned = int(planned)
    attempted = int(attempted)
    deferred_rows = list(deferred or [])
    stopped_channels = sorted((str(name) for name in stopped or {}))
    gap = max(0, planned - attempted)
    unexplained = max(0, gap - len(deferred_rows))
    out: Dict[str, Any] = {'attempted': attempted, 'gap': gap, 'deferred_rows': len(deferred_rows), 'stopped_channels': stopped_channels, 'deferred_channels': sorted((str(name) for name in deferred_channels or [])), 'unexplained': unexplained}
    if unexplained:
        out['incomplete'] = True
        out['incomplete_reason'] = 'channel_stopped' if stopped_channels else 'worker_stopped_without_result'
    return out

def plan(queue: List[Dict[str, Any]], policy: Dict[str, Any], *, ledger: Ledger, now: _dt.datetime, budget_sec: int=3000, max_actions: int=0, campaign: str='', throttle=None, data_dir=None, accounts=None, runtime_gates=False, policy_load: Optional[Dict[str, Any]]=None, account_throttles=None) -> Dict[str, Any]:
    """把候选队列排成带 scheduled_at 的执行计划；纯计算，无副作用。

    throttle 传 Throttle 实例时，日预算不足的行在计划阶段就判
    daily_quota_exhausted：不排进波次，避免发到一半撞本地日上限。
    data_dir 传数据目录时读取集中目标清单，命中的行优先排程。
    policy_load 传 `policy_load_report()` 的结果时，这份计划会记录策略是读到的
    还是回落的；不传则记为 injected（调用方自备策略对象）。
    budget_sec 传 0 表示"取策略 window.budget_sec"；显式正数优先（签名作业
    的预算已绑进审批，不能被策略文件改大）。
    """
    budget_sec = wave_budget_sec(policy, budget_sec)
    start = night_start(now, policy)
    from core.effective_policy import EffectivePolicy
    effective_policy = EffectivePolicy.compile(policy, now, data_dir=data_dir)
    channel_accounts = accounts or {}
    used = usage(ledger, policy, now=now, accounts=channel_accounts)
    from core.ledger_index import LedgerIndex
    ledger_index = LedgerIndex.build(ledger.all())
    cap = int((policy.get('inbox') or {}).get('per_actor_cap', 2))
    focus = content_rules.focus_targets(data_dir, policy) if data_dir is not None else {}
    identity = content_rules.identity_for(data_dir)
    allowed_dc = {str(x) for x in (policy.get('channels') or {}).get('discord_allowed_ids') or []}
    priority = [str(x) for x in (policy.get('interleave') or {}).get('priority') or ['x', 'github', 'discord']]
    plan_config = _policy_source_plan(policy)
    limit = int(max_actions or plan_config.get('max_actions_per_wave') or (policy.get('interleave') or {}).get('max_actions_per_wave') or 0)
    enforced = quota_enforced(policy)
    targets = plan_config.get('wave_targets') or {}
    holds = _channel_holds(policy)
    safety = safety_rows(policy, used=used)
    scheduled: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    seen: set = set()
    last_at: Dict[str, float] = {}
    last_any = 0.0
    last_action_at: Dict[str, float] = {}
    for (key, when) in (used.get('last') or {}).items():
        channel = key.split('/')[0]
        stamp = when.timestamp()
        last_at[channel] = max(last_at.get(channel, 0.0), stamp)
        last_action_at[key] = max(last_action_at.get(key, 0.0), stamp)
        last_any = max(last_any, stamp)
    global_gap = int((policy.get('interleave') or {}).get('min_gap_sec') or 0)
    (max_consec, rotation_gap) = interleave_rules(policy)
    (streak_channel, streak) = recent_streak(ledger, policy, now=now, accounts=channel_accounts)
    planned: Dict[str, int] = {}
    actors: Dict[str, int] = dict(used['actors'])

    def _reject(row: Dict[str, Any], reason: str, stage: str='') -> str:
        """记录一次明确的拒绝：先写 skipped，再落策略决策。

        `stage` 给出时按该阶段记录（门禁链用）；不给时沿用既有原因映射，
        供内容门禁等事后拒绝使用。返回原因，方便调用方直接 `return`。
        """
        skipped.append({'channel': row['channel'], 'action': row['action'], 'target': row['target'], 'reason': reason})
        if stage:
            effective_policy.reject(row, stage, reason)
        else:
            effective_policy.record(row, effective_policy.from_legacy_reason(reason))
        return reason

    def _candidate_rows() -> List[Dict[str, Any]]:
        inbox: List[Dict[str, Any]] = []
        rest: Dict[str, List[Dict[str, Any]]] = {name: [] for name in priority}
        for raw in queue:
            row = _normalize(raw)
            if row['source'] == 'inbox':
                inbox.append(row)
            elif row['channel'] in rest:
                rest[row['channel']].append(row)
            else:
                _reject(row, 'channel_not_in_priority', 'eligibility')
        order = [str(x) for x in (policy.get('inbox') or {}).get('order') or priority]
        by_channel: Dict[str, List[Dict[str, Any]]] = {}
        for row in inbox:
            by_channel.setdefault(row['channel'], []).append(row)
        if focus:
            for (name, items) in by_channel.items():
                by_channel[name] = sorted(items, key=lambda r: 0 if content_rules.in_focus(r, focus) else 1)
        chans = [c for c in order if c in by_channel] + [c for c in by_channel if c not in order]
        mixed: List[Dict[str, Any]] = []
        while any((by_channel[c] for c in chans)):
            for name in chans:
                if by_channel[name]:
                    mixed.append(by_channel[name].pop(0))
        if focus:
            for name in priority:
                rest[name] = sorted(rest.get(name) or [], key=lambda r: 0 if content_rules.in_focus(r, focus) else 1)
        if rest.get('discord'):
            rest['discord'] = _interleave_by_target(rest['discord'])
        buckets: Dict[str, List[Dict[str, Any]]] = {}
        key_order: List[str] = []
        for name in priority:
            for row in rest.get(name) or []:
                key = '%s/%s' % (row['channel'], row['action'])
                if key not in buckets:
                    buckets[key] = []
                    key_order.append(key)
                buckets[key].append(row)
        while any((buckets[key] for key in key_order)):
            for key in key_order:
                if buckets[key]:
                    mixed.append(buckets[key].pop(0))
        return mixed
    from core import platform_compliance, scheduled_scope
    from core.throttle import ThrottleError
    scoped_throttles = dict(account_throttles or {})
    runtime_blockers = {}
    if runtime_gates and data_dir is not None:
        for channel in policy.get('platforms', {}):
            if start is None:
                runtime_blockers[channel] = 'outside_window'
            elif stop_state(data_dir, night_key(start), channel, now=now, cooldown=int((policy.get('wave_stops') or {}).get('cooldown_sec', STOP_COOLDOWN_SEC))) == 'open':
                runtime_blockers[channel] = 'channel_stopped'
            elif not platform_compliance.owner_attested_active(data_dir, channel, now=now):
                runtime_blockers[channel] = 'account_authorization_required'

    def _gate(row: Dict[str, Any]) -> str:
        """单行的唯一门禁：按 PRECEDENCE 返回第一个拒绝原因，不做排程。

        阶段顺序与 `effective_policy.PRECEDENCE` 一致：suppress/pause →
        identity/approval → cooldown → safety → content → quota →
        eligibility/ranking。安全与配额只在动作本身受支持时生效，
        未配置的动作留到 eligibility 统一报 `unsupported`。
        排程状态（planned/seen/actors）只在通过门禁后更新，所以每个候选
        要么被排程，要么带原因进 skipped。
        """
        channel = row['channel']
        lookup = '%s/%s' % (channel, row['action'])
        spec = action_spec(policy, channel, row['action'])
        account = channel_accounts.get(channel) or scheduled_scope.account(channel)
        row_throttle = throttle
        if account and data_dir is not None:
            if channel not in scoped_throttles:
                scoped_throttles[channel] = Throttle(Path(data_dir) / 'state', account=account, strict=True)
            row_throttle = scoped_throttles[channel]
        if channel in runtime_blockers:
            reason = runtime_blockers[channel]
            stage = 'identity' if reason == 'account_authorization_required' else 'suppress'
            return _reject(row, reason, stage)
        if data_dir is not None and channel == 'x' and row['target']:
            from core.protected_content import is_target_suppressed
            if is_target_suppressed(data_dir, row['target']):
                return _reject(row, 'protected_account', 'suppress')
        if row['action'] == 'reply' and row['target'] and ledger_index.blocked(channel, row['target']):
            return _reject(row, 'target_isolated', 'suppress')
        if row['action'] == 'reply' and ledger_index.committed(channel, row['target']):
            return _reject(row, 'already_done', 'suppress')
        if account and data_dir is not None:
            try:
                row_throttle.validate_identity(channel, row['action'])
            except ThrottleError as exc:
                return _reject(row, str(exc).split('：')[0], 'identity')
        if channel == 'discord':
            dc_id = str(row.get('channel_id') or str(row['target']).split(':')[0])
            if allowed_dc and dc_id not in allowed_dc:
                return _reject(row, 'channel_not_allowed', 'approval')
        hold_until = holds.get(channel)
        if hold_until and now < hold_until:
            return _reject(row, 'channel_hold', 'cooldown')
        if spec:
            safety_row = safety.get(lookup) or {'status': 'missing', 'left': None}
            if safety_row['status'] == 'missing':
                return _reject(row, 'safety_cap_missing', 'safety')
            if safety_row['status'] == 'enforced' and int(safety_row['left']) - planned.get(lookup, 0) <= 0:
                return _reject(row, 'safety_cap_exhausted', 'safety')
        if not row['text']:
            return _reject(row, 'text_empty', 'content')
        bad_content = content_rules.check_row(row, policy, identity)
        if bad_content:
            return _reject(row, bad_content, 'content')
        if row['action'] == 'reply' and (not row['target']):
            return _reject(row, 'target_required', 'content')
        if spec:
            night_used = used['night'].get(lookup, 0) + planned.get(lookup, 0)
            if (enforced or account) and night_used >= int(spec.get('per_night') or 0):
                return _reject(row, 'night_quota_exhausted', 'quota')
            hour_used = used['hour'].get(lookup, 0) + planned.get(lookup, 0)
            if (enforced or account) and hour_used >= int(spec.get('per_hour') or 0):
                return _reject(row, 'hour_quota_exhausted', 'quota')
            if (enforced or account) and row_throttle is not None:
                left = row_throttle.remaining(channel, row['action'])
                quota_actions = getattr(row_throttle, 'quota_actions', None)
                shared_actions = quota_actions(channel, row['action']) if callable(quota_actions) else [row['action']]
                if not isinstance(shared_actions, (list, tuple, set)):
                    shared_actions = [row['action']]
                planned_shared = sum((planned.get('%s/%s' % (channel, item), 0) for item in shared_actions))
                if left is not None and left - planned_shared <= 0:
                    return _reject(row, 'daily_quota_exhausted', 'quota')
            wave_target = int(targets.get(lookup) or 0)
            if wave_target and planned.get(lookup, 0) >= wave_target:
                return _reject(row, 'wave_target_met', 'quota')
        actor_key = row['actor'].lower() if row['action'] == 'reply' else ''
        if actor_key and row.get('source') != 'inbox' and (actors.get(actor_key, 0) >= cap):
            return _reject(row, 'actor_cap', 'quota')
        if limit and len(scheduled) >= limit:
            return _reject(row, 'wave_cap', 'quota')
        if _stale(row, tz=now.tzinfo, now=now, limit_sec=_stale_limit(policy)):
            return _reject(row, 'stale_row', 'eligibility')
        if not spec:
            return _reject(row, 'unsupported', 'eligibility')
        key = _candidate_key(row)
        if key in seen:
            return _reject(row, 'duplicate_in_queue', 'eligibility')
        seen.add(key)
        return ''
    for row in _candidate_rows():
        if _gate(row):
            continue
        lookup = '%s/%s' % (row['channel'], row['action'])
        actor_key = row['actor'].lower() if row['action'] == 'reply' else ''
        if row['channel'] != streak_channel:
            streak = 0
        blocked = bool(max_consec and row['channel'] == streak_channel and (streak >= max_consec))
        gap = action_gap(policy, row['channel'], row['action'])
        floor = channel_floor(policy, row['channel'])
        earliest = max(now.timestamp(), last_action_at.get(lookup, 0.0) + gap, last_at.get(row['channel'], 0.0) + floor)
        if global_gap:
            earliest = max(earliest, last_any + global_gap)
        if blocked:
            base = last_at.get(row['channel']) or now.timestamp()
            earliest = max(earliest, base + rotation_gap)
        if runtime_gates and (not night_start(_dt.datetime.fromtimestamp(earliest, tz=now.tzinfo), policy)):
            _reject(row, 'outside_window')
            continue
        if earliest - now.timestamp() > budget_sec:
            _reject(row, 'wave_budget')
            continue
        at = _dt.datetime.fromtimestamp(earliest, tz=now.tzinfo)
        scheduled.append(dict(row, scheduled_at=at.isoformat(timespec='seconds'), delay_sec=int(earliest - now.timestamp()), rotation_break=blocked, quota_key=lookup))
        effective_policy.allow(row)
        last_at[row['channel']] = max(last_at.get(row['channel'], 0.0), earliest)
        last_action_at[lookup] = earliest
        last_any = earliest
        if row['channel'] == streak_channel:
            streak = 1 if blocked else streak + 1
        else:
            streak_channel = row['channel']
            streak = 1
        planned[lookup] = planned.get(lookup, 0) + 1
        if actor_key:
            actors[actor_key] = actors.get(actor_key, 0) + 1
    queued_by_key: Dict[str, int] = {}
    for raw in queue:
        row = _normalize(raw)
        key = '%s/%s' % (row['channel'], row['action'])
        if action_spec(policy, row['channel'], row['action']):
            queued_by_key[key] = queued_by_key.get(key, 0) + 1
    rejected_by_key: Dict[str, int] = {}
    for row in skipped:
        key = '%s/%s' % (row['channel'], row['action'])
        rejected_by_key[key] = rejected_by_key.get(key, 0) + 1
    action_keys = ['%s/%s' % (channel, action) for (channel, actions) in (policy.get('platforms') or {}).items() for action in actions or {}]
    budget = budget_rows(policy, used=used, throttle=throttle)
    configured_total = sum((int(value or 0) for value in targets.values()))
    targets_exceed_cap = bool(limit and configured_total > limit)
    wave_capped = bool(targets_exceed_cap and sum(planned.values()) >= limit)
    supply = {}
    for key in sorted(set(action_keys) | set(targets)):
        target = int(targets.get(key) or 0)
        queued = queued_by_key.get(key, 0)
        scheduled_count = planned.get(key, 0)
        row_budget = budget.get(key) or {}
        night_left = row_budget.get('night_left')
        day_left = row_budget.get('day_left')
        effective = target
        if night_left is not None:
            effective = min(effective, int(night_left))
        if day_left is not None:
            effective = min(effective, int(day_left))
        supply[key] = {'target': target, 'configured': target, 'effective': effective, 'capped_by_daily_budget': bool(day_left is not None and int(day_left) < target), 'capped_by_night_budget': bool(night_left is not None and int(night_left) < target), 'capped_by_wave_limit': bool(wave_capped and scheduled_count < effective), 'queued': queued, 'scheduled': scheduled_count, 'rejected': rejected_by_key.get(key, 0), 'gap': max(0, effective - scheduled_count), 'configured_gap': max(0, target - scheduled_count), 'unscheduled': max(0, queued - scheduled_count), 'reasons': sorted({row['reason'] for row in skipped if '%s/%s' % (row['channel'], row['action']) == key})}
    content = content_rules.summarize(scheduled, policy, data_dir=data_dir, focus=focus, identity=identity)
    content_failures = content_rules.gate_failures(content, policy)
    content_blocked = bool(content_failures)
    if content_blocked:
        for row in scheduled:
            _reject(row, 'content_gate_blocked')
        scheduled = []
        planned = {}
        for (key, item) in supply.items():
            item.update(scheduled=0, gap=item['effective'], configured_gap=item['configured'], unscheduled=item['queued'])
            if item['queued']:
                item['reasons'] = sorted(set(item['reasons']) | {'content_gate_blocked'})
    for (key, row) in safety.items():
        allocated = int(planned.get(key, 0))
        row['planned'] = allocated
        if row['left'] is not None:
            row['left'] = max(0, int(row['left']) - allocated)
    return {'scheduled': scheduled, 'skipped': skipped, 'window': {'in_window': start is not None, 'night_start': start.isoformat() if start else '', 'night_key': night_key(start)}, 'usage': {key: {'night': value, 'hour': used['hour'].get(key, 0)} for (key, value) in used['night'].items()}, 'planned': planned, 'supply': supply, 'wave_limit': {'max_actions': limit, 'configured_targets': configured_total, 'targets_exceed_cap': targets_exceed_cap, 'capped_by_wave_limit': wave_capped}, 'budget': budget, 'safety': safety, 'effective_policy': effective_policy.explain(), 'feasibility': _policy_source_feasibility(policy), 'policy_load': dict(policy_load or {'status': 'injected', 'path': '', 'defaults': False, 'error': ''}), 'content': content, 'content_gate': {'enforced': bool((policy.get('content_rules') or {}).get('enforce', False)), 'blocked': content_blocked, 'failures': content_failures}, 'content_text': content_rules.render(content)}
