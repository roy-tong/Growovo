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

def queue_text_errors(rows) -> List[Dict[str, Any]]:
    """需要正文但正文为空的行；inbox 待补正文的行不算（那是另一条流程）。"""
    errors: List[Dict[str, Any]] = []
    for raw in rows or []:
        row = _normalize(raw)
        if str(row.get('source') or '') == 'inbox':
            continue
        if row['action'] in TEXT_REQUIRED_ACTIONS and (not str(row.get('text') or '').strip()):
            errors.append({'id': str(row.get('id') or ''), 'channel': row['channel'], 'action': row['action'], 'target': str(row['target'])[:200]})
    return errors

def choose_next(rows: List[Dict[str, Any]], policy: Dict[str, Any], *, now: _dt.datetime, last_channel: Dict[str, float], last_any: float, durations: Dict[str, Any], last_channel_name: str='', streak_count: int=0) -> Tuple[int, float, Dict[str, Any]]:
    """在硬间隔内实时选下一条：最早可执行，通知优先，同分取实测较短任务。

    streak_count 是最近一段连续同平台动作数；达到上限后，该平台要等
    rotation_gap_sec 才能再排，让其他平台先插入。
    """
    global_gap = int((policy.get('interleave') or {}).get('min_gap_sec') or 0)
    (max_consec, rotation_gap) = interleave_rules(policy)
    best: Optional[Tuple[int, float, Dict[str, Any]]] = None
    for (index, raw) in enumerate(rows):
        row = _normalize(raw)
        channel = row['channel']
        previous = float(last_channel.get(channel) or 0.0)
        channel_ready = previous + action_gap(policy, channel, row['action']) if previous else 0.0
        global_ready = float(last_any) + global_gap if last_any else 0.0
        ready = max(channel_ready, global_ready)
        blocked = bool(max_consec and channel == last_channel_name and (streak_count >= max_consec))
        if blocked:
            base = previous or now.timestamp()
            ready = max(ready, base + rotation_gap)
        decision = {'channel': channel, 'action': row['action'], 'target': row['target'], 'ready_at': ready, 'wait_sec': max(0, int(ready - now.timestamp())), 'expected_duration_sec': expected_duration(durations, channel, row['action']), 'rotation_break': blocked, 'reason': 'earliest_ready'}
        if best is None:
            best = (index, ready, decision)
            continue
        (old_index, old_ready, old) = best
        if ready < old_ready:
            best = (index, ready, decision)
            continue
        if ready > old_ready:
            continue
        inbox = row['source'] == 'inbox'
        old_inbox = str(rows[old_index].get('source') or '') == 'inbox'
        if inbox != old_inbox:
            decision['reason'] = 'inbox_first'
            if inbox:
                best = (index, ready, decision)
            continue
        duration = decision['expected_duration_sec']
        old_duration = old['expected_duration_sec']
        if duration > 0 and (old_duration <= 0 or duration < old_duration):
            decision['reason'] = 'shortest_observed_duration'
            best = (index, ready, decision)
    if best is None:
        raise ValueError('没有可选择的队列行')
    return best

def _queue_key(item: Dict[str, Any]) -> Tuple[str, str, str, str]:
    return (str(item.get('channel') or ''), str(item.get('action') or ''), str(item.get('target') or ''), str(item.get('text') or '')[:60])

def _row_queued_at(row: Dict[str, Any], tz: _dt.tzinfo) -> Optional[_dt.datetime]:
    """队列行入队时间：优先 queued_at；缺失时从 campaign 的 night-YYYYMMDD 按当天 00:00 兜底。

    兜底只服务旧队列行。新写入的行必须带 queued_at（ISO 8601，含时区），
    否则跨夜判断会以日期为粒度，凌晨新写的行也可能被当成前一天的。
    """
    got = _parse(row.get('queued_at'), tz)
    if got:
        return got
    match = _CAMPAIGN_DATE.match(str(row.get('campaign') or ''))
    if not match:
        return None
    try:
        return _dt.datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)), tzinfo=tz)
    except ValueError:
        return None

def _interleave_by_target(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同一渠道的多目标行按目标轮转，避免整波只发一个目标。

    队列按批次写入时同一目标的正文常连成一段；顺序取行会让一波全落在
    第一个目标上。按目标轮流取一条，保持各目标内部原顺序。
    """
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for row in rows:
        key = str(row.get('target') or '')
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(row)
    out: List[Dict[str, Any]] = []
    while any((buckets[key] for key in order)):
        for key in order:
            if buckets[key]:
                out.append(buckets[key].pop(0))
    return out

def load_queue(path) -> List[Dict[str, Any]]:
    """Compatibility facade: read the snapshot and replay local consume events."""
    from core.queue_store import QueueStore
    return QueueStore(path).load()

def save_queue(path, items: List[Dict[str, Any]]) -> Path:
    from core.queue_store import QueueStore
    return QueueStore(path).save(items)

def _merge_inbox_rows(queue_path, fresh, *, data_dir=None, now=None) -> Dict[str, Any]:
    path = Path(queue_path)
    existing = load_queue(path)
    merged = [dict(row) for row in existing]
    known = {_candidate_key(row) for row in merged}
    terminal_skipped = 0
    terminal_ids = set()
    if data_dir is not None:
        from core import inbox_tracking
        terminal_ids = inbox_tracking.terminal_identities(data_dir)
    for raw in fresh:
        row = _normalize(raw)
        if data_dir is not None and inbox_tracking.identity(row) in terminal_ids:
            terminal_skipped += 1
            continue
        key = _candidate_key(row)
        if key in known:
            for old in merged:
                if _candidate_key(old) == key:
                    if not old.get('text'):
                        old.setdefault('their_text', row.get('their_text') or '')
                        old.setdefault('actor', row.get('actor') or '')
                    old.setdefault('id', row.get('id') or stable_id(old))
            continue
        known.add(key)
        row.setdefault('id', stable_id(row))
        merged.append(row)
    save_queue(path, merged)
    if data_dir is not None:
        from core import inbox_tracking
        inbox_tracking.observe(data_dir, merged, now=now)
    return {'ok': True, 'count': len(fresh), 'items': fresh, 'queue_path': str(path), 'queue_size': len(merged), 'terminal_skipped': terminal_skipped, 'next': '用 cycle inbox-update 补 text 或署名忽略，再跑 cycle plan'}

def _inbox_identity(row: Dict[str, Any]) -> Tuple[Any, ...]:
    normalized = _normalize(row)
    if normalized['source'] == 'inbox' and normalized.get('thread_ref'):
        return (normalized['channel'], normalized['action'], str(normalized.get('thread_ref') or ''))
    return _candidate_key(normalized)

def _fill_inbox_rows(queue_path, drafts, *, data_dir=None, now=None) -> Dict[str, Any]:
    if isinstance(drafts, dict):
        drafts = drafts.get('items') or []
    if not isinstance(drafts, list):
        raise ValueError('inbox_writer 必须返回草稿数组或 items 数组')
    path = Path(queue_path)
    existing = load_queue(path)
    written = 0
    for raw in drafts:
        if not isinstance(raw, dict) or not str(raw.get('text') or '').strip():
            continue
        identity = _inbox_identity(raw)
        for old in existing:
            if str(old.get('source') or '') == 'inbox' and (not str(old.get('text') or '').strip()) and (_inbox_identity(old) == identity):
                old['text'] = str(raw.get('text') or '').strip()
                written += 1
                break
    if written:
        save_queue(path, existing)
        if data_dir is not None:
            from core import inbox_tracking
            inbox_tracking.observe(data_dir, existing, now=now)
    return {'written': written, 'queue_size': len(existing)}

def merge_inbox(data_dir, fresh, *, queue_path=None) -> Dict[str, Any]:
    """在同一执行锁内合并通知草稿；已有正文不覆盖，同一线程不重复。"""
    data_dir = Path(data_dir)
    lock_file = _lock_path(data_dir)
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_file.open('a+')
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return {'ok': False, 'reason': 'wave_already_running'}
    except OSError as exc:
        return {'ok': False, 'reason': 'wave_lock_unavailable', 'error': str(exc)}
    try:
        path = Path(queue_path) if queue_path else data_dir / 'state' / 'engagement-queue.json'
        return _merge_inbox_rows(path, fresh, data_dir=data_dir)
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()

def update_inbox(data_dir, updates, *, queue_path=None, by: str='', now=None) -> Dict[str, Any]:
    """Fill or dismiss existing blank inbox rows under the wave lock; never sends."""
    data_dir = Path(data_dir)
    now = now or _now()
    identity = content_rules.identity_for(data_dir)
    if not str(by or '').strip():
        raise ValueError('入站补写/忽略必须署名（--by）')
    if isinstance(updates, dict):
        updates = updates.get('items') or []
    if not isinstance(updates, list):
        raise ValueError('入站更新必须是 JSON 数组或包含 items 数组的对象')
    lock_file = _lock_path(data_dir)
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_file.open('a+')
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return {'ok': False, 'reason': 'wave_already_running'}
    except OSError as exc:
        return {'ok': False, 'reason': 'wave_lock_unavailable', 'error': str(exc)}
    try:
        path = Path(queue_path) if queue_path else data_dir / 'state' / 'engagement-queue.json'
        existing = load_queue(path)
        policy = load_policy(data_dir)
        written_rows = []
        dismissed_rows = []
        rejected = []
        for (index, raw) in enumerate(updates):
            if not isinstance(raw, dict):
                rejected.append({'index': index, 'reason': 'row_not_object'})
                continue
            target = str(raw.get('target') or raw.get('thread_ref') or '').strip()
            supplied_id = str(raw.get('id') or raw.get('queue_item_id') or '').strip()
            matches = []
            for old in existing:
                if str(old.get('source') or '') != 'inbox' or str(old.get('text') or '').strip():
                    continue
                if supplied_id and str(old.get('id') or '') == supplied_id:
                    matches.append(old)
                    continue
                old_target = str(old.get('target') or old.get('thread_ref') or '')
                if target and target not in (old_target, str(old.get('thread_ref') or '')):
                    continue
                if raw.get('channel') and str(raw.get('channel')).lower() != str(old.get('channel') or ''):
                    continue
                if raw.get('action') and str(raw.get('action')).lower() != str(old.get('action') or 'reply'):
                    continue
                if target:
                    matches.append(old)
            if len(matches) != 1:
                rejected.append({'index': index, 'target': target, 'reason': 'not_blank_inbox' if len(matches) == 0 else 'ambiguous_inbox'})
                continue
            old = matches[0]
            text = str(raw.get('text') or '').strip()
            has_dismiss = 'not_replied_reason' in raw
            dismiss_reason = str(raw.get('not_replied_reason') or '').strip()
            if text and has_dismiss:
                rejected.append({'index': index, 'target': target, 'reason': 'ambiguous_update'})
                continue
            if has_dismiss and (not dismiss_reason):
                rejected.append({'index': index, 'target': target, 'reason': 'dismiss_reason_required'})
                continue
            if not text and (not has_dismiss):
                rejected.append({'index': index, 'target': target, 'reason': 'update_required'})
                continue
            if has_dismiss:
                dismissed_rows.append((old, dismiss_reason))
                continue
            candidate = dict(old, text=text)
            reason = content_rules.check_row(candidate, policy, identity)
            if reason:
                rejected.append({'index': index, 'target': target, 'reason': reason})
                continue
            old['text'] = text
            written_rows.append(old)
        if written_rows or dismissed_rows:
            dismissed_ids = {id(old) for (old, _) in dismissed_rows}
            remaining = [old for old in existing if id(old) not in dismissed_ids]
            save_queue(path, remaining)
            from core import inbox_tracking
            for old in written_rows:
                inbox_tracking.mark_updated(data_dir, old, 'drafted', by=by, now=now)
            for (old, reason) in dismissed_rows:
                inbox_tracking.mark_updated(data_dir, old, 'dismissed', by=by, reason=reason, now=now)
            existing = remaining
        return {'ok': True, 'written': len(written_rows), 'dismissed': len(dismissed_rows), 'rejected': rejected, 'queue_path': str(path), 'queue_size': len(existing), 'by': by, 'sent': 0}
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()

def enqueue(data_dir, drafts, *, queue_path=None, now=None) -> Dict[str, Any]:
    """校验并原子合并草稿；可补全 inbox 空白行，不执行任何平台动作。"""
    data_dir = Path(data_dir)
    now = now or _now()
    identity = content_rules.identity_for(data_dir)
    if isinstance(drafts, dict):
        drafts = drafts.get('items') or []
    if not isinstance(drafts, list):
        raise ValueError('草稿必须是 JSON 数组或包含 items 数组的对象')
    lock_file = _lock_path(data_dir)
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_file.open('a+')
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return {'ok': False, 'reason': 'wave_already_running'}
    except OSError as exc:
        return {'ok': False, 'reason': 'wave_lock_unavailable', 'error': str(exc)}
    try:
        path = Path(queue_path) if queue_path else data_dir / 'state' / 'engagement-queue.json'
        existing = load_queue(path)
        known = {_candidate_key(row) for row in existing}
        policy = load_policy(data_dir)
        allowed_dc = {str(x) for x in (policy.get('channels') or {}).get('discord_allowed_ids') or []}
        added: List[Dict[str, Any]] = []
        filled: List[Dict[str, Any]] = []
        duplicates: List[Dict[str, Any]] = []
        rejected: List[Dict[str, Any]] = []
        for (idx, raw) in enumerate(drafts):
            if not isinstance(raw, dict):
                rejected.append({'index': idx, 'reason': 'row_not_object'})
                continue
            row = _normalize(raw)
            reason = ''
            if not action_spec(policy, row['channel'], row['action']):
                reason = 'unsupported'
            elif not row['text']:
                reason = 'text_empty'
            elif row['action'] == 'reply' and (not row['target']):
                reason = 'target_required'
            elif row['channel'] == 'discord' and (row['action'] == 'reply' and (not re.fullmatch('\\d+:\\d+', row['target'])) or (row['action'] != 'reply' and (not row['target'].isdigit()))):
                reason = 'target_invalid'
            elif row['channel'] == 'discord' and allowed_dc and (row['target'] not in allowed_dc):
                reason = 'channel_not_allowed'
            else:
                reason = content_rules.check_row(row, policy, identity)
            if reason:
                rejected.append({'index': idx, 'channel': row['channel'], 'action': row['action'], 'reason': reason})
                continue
            row['queued_at'] = now.isoformat(timespec='seconds')
            row.setdefault('id', stable_id(row))
            key = _candidate_key(row)
            old_idx = next((i for (i, old) in enumerate(existing) if _candidate_key(old) == key), None)
            if old_idx is not None and (not str(existing[old_idx].get('text') or '').strip()):
                merged = dict(existing[old_idx])
                merged.update(row)
                merged['source'] = str(existing[old_idx].get('source') or row['source'])
                merged['id'] = str(existing[old_idx].get('id') or row['id'])
                existing[old_idx] = merged
                filled.append(merged)
                continue
            if key in known:
                duplicates.append({'index': idx, 'channel': row['channel'], 'action': row['action'], 'target': row['target'], 'reason': 'duplicate_in_queue'})
                continue
            known.add(key)
            existing.append(row)
            added.append(row)
        if added or filled:
            save_queue(path, existing)
            from core import inbox_tracking
            inbox_tracking.observe(data_dir, added + filled, now=now)
        return {'ok': True, 'added': len(added), 'filled': len(filled), 'duplicates': duplicates, 'rejected': rejected, 'queue_path': str(path), 'queue_size': len(existing), 'items': added + filled}
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()

def collect_inbox_report(data_dir, *, lookback_hours: Optional[int]=None, channel_ids: Optional[List[str]]=None, session: str='', log=_LAZY_DEFAULT) -> Dict[str, Any]:
    """收集并规划入站回复，同时保留每平台错误与真实能力覆盖。"""
    if log is _LAZY_DEFAULT:
        log = print
    from core import inbox_replies
    policy = load_policy(data_dir)
    _use_session(session or bridge_session(policy))
    hours = int(lookback_hours or (policy.get('inbox') or {}).get('lookback_hours', 36))
    ids = channel_ids if channel_ids is not None else [str(x) for x in (policy.get('channels') or {}).get('discord_allowed_ids') or []]
    report = inbox_replies.collect_detailed(data_dir, lookback_hours=hours, channel_ids=ids, log=log)
    ledger = Ledger(Path(data_dir) / 'ledger.jsonl')
    start = night_start(_now(), policy)
    report['items'] = inbox_replies.plan_replies(report['items'], ledger, per_actor_cap=int((policy.get('inbox') or {}).get('per_actor_cap', 2)), night_start=start)
    return report

def collect_inbox(data_dir, *, lookback_hours: Optional[int]=None, channel_ids: Optional[List[str]]=None, session: str='', log=_LAZY_DEFAULT) -> List[Dict[str, Any]]:
    """只读收集通知回复，并按每对象上限排好（写正文由调用方/Agent 完成）。"""
    if log is _LAZY_DEFAULT:
        log = print
    return collect_inbox_report(data_dir, lookback_hours=lookback_hours, channel_ids=channel_ids, session=session, log=log)['items']
