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

def _run(data_dir, *, go: bool=False, queue_path=None, max_actions: int=0, wave_id: str='', budget_sec: int=3000, session: str='', prefetch: Optional[bool]=None, auto_inbox: Optional[bool]=None, preflight: Optional[bool]=None, inbox_writer=None, log=_LAZY_DEFAULT, now=None) -> Dict[str, Any]:
    """执行一波：窗口 → 停手 → 计划 → 逐条 sleep 后发送 → 记波次摘要。"""
    if log is _LAZY_DEFAULT:
        log = print
    from core import action_gateway
    run_action = action_gateway.execute
    from core.browser_attach import BridgeError
    from core.browser_write import ActionBlocked, StopChannel
    from core import inbox_tracking
    data_dir = Path(data_dir)
    from core import scheduled_scope
    policy_load = policy_load_report(data_dir)
    policy = scheduled_scope.effective_policy(data_dir)
    if scheduled_scope.targets():
        policy.setdefault('plan', {})['wave_targets'] = scheduled_scope.targets()
    account_map = {name: scheduled_scope.account(name) for name in policy.get('platforms') or {} if scheduled_scope.account(name)}
    budget_sec = wave_budget_sec(policy, budget_sec)
    used_session = _use_session(session or bridge_session(policy))
    now = now or _now()
    start = night_start(now, policy)
    if not start:
        return {'ok': False, 'reason': 'outside_window', 'now': now.isoformat(timespec='seconds')}
    night = night_key(start)
    wave = wave_id or now.strftime('%H%M')
    campaign = 'night-%s-w%s' % (night, wave)
    queue_file = queue_path or data_dir / 'state' / 'engagement-queue.json'
    bound_job = scheduled_scope.approval_binding(data_dir, queue_file)
    if bound_job:
        return {'ok': False, 'reason': 'scheduled_queue_requires_job', 'approved_job': bound_job, 'next': '这份队列内容已绑进作业 %s 的审批；用 cycle jobs-tick 在该作业的窗口与账号范围内执行，不要复制队列文件绕过审批' % bound_job}
    from core.run_manifest import SourceVersionChanged, assert_source_stable, source_fingerprint
    source_dir = Path(__file__).resolve().parents[3]
    approved_source = scheduled_scope.approved_source_sha256()
    if approved_source:
        actual_source = source_fingerprint(source_dir)['sha256']
        if actual_source != approved_source:
            return {'ok': False, 'reason': 'source_version_changed', 'expected_source_sha256': approved_source, 'actual_source_sha256': actual_source, 'night': night, 'wave': wave, 'campaign': campaign}
    else:
        try:
            assert_source_stable(data_dir, night=night, source_dir=source_dir)
        except SourceVersionChanged as exc:
            return {'ok': False, 'reason': 'source_version_changed', 'expected_source_sha256': exc.expected, 'actual_source_sha256': exc.actual, 'night': night, 'wave': wave, 'campaign': campaign}
    from core.runtime import RunContext
    context = RunContext.create(data_dir, campaign, wave, now=now, metadata={'bridge_session': used_session})
    if go and bool((policy.get('business') or {}).get('require_baseline', False)):
        from core import business_observations
        if not business_observations.has_baseline(data_dir, night):
            return {'ok': False, 'reason': 'business_baseline_missing', 'night': night, 'wave': wave, 'campaign': campaign, 'next': '先用 cycle observe --phase baseline --apply 导入带证据的基线'}
    readiness_queue = load_queue(queue_file)
    readiness_stale = stale_rows(readiness_queue, policy, now=now)
    readiness_stale_keys = {_queue_key(row) for row in readiness_stale}
    stops_config = policy.get('wave_stops') or {}
    cooldown = int(stops_config.get('cooldown_sec', STOP_COOLDOWN_SEC))
    stop_states = {name: stop_state(data_dir, night, name, now=now, cooldown=cooldown) for name in policy.get('platforms') or {}}
    if all((state == 'open' for state in stop_states.values())):
        return {'ok': False, 'reason': 'all_channels_stopped', 'night': night, 'stop_states': stop_states}
    from core import platform_compliance
    readiness_x_attested = platform_compliance.owner_attested_active(data_dir, 'x', now=now)
    readiness_eligible = [row for row in readiness_queue if _queue_key(_normalize(row)) not in readiness_stale_keys and str(row.get('channel') or row.get('platform') or '') not in {name for (name, state) in stop_states.items() if state == 'open'} and (not (str(row.get('channel') or row.get('platform') or '') == 'x' and (not readiness_x_attested)))]
    readiness_plan = plan(readiness_eligible, policy, ledger=Ledger(data_dir / 'ledger.jsonl'), now=now, budget_sec=budget_sec, max_actions=max_actions, campaign=campaign, throttle=Throttle(data_dir / 'state'), data_dir=data_dir, accounts=account_map, runtime_gates=bool(scheduled_scope.targets()), policy_load=policy_load)
    ready_preview = bool(readiness_plan['scheduled'])
    inbox_config = policy.get('inbox') or {}
    standing_observation = auto_inbox is None and bool(inbox_config.get('auto_collect', False))
    wave_collection = auto_inbox is not None and bool(auto_inbox) and ready_preview
    inbox_enabled = go and (standing_observation or wave_collection)
    inbox_summary: Dict[str, Any] = {'auto_collect': inbox_enabled, 'collected': 0, 'written': 0, 'pending_text': 0, 'dm_count': 0, 'dm_pending': [], 'errors': {}, 'coverage': {}}
    if inbox_enabled:
        report = collect_inbox_report(data_dir, session=used_session, log=log)
        merged = _merge_inbox_rows(queue_file, report['items'], data_dir=data_dir, now=now)
        dms = report.get('dm') or []
        pending_dms = [row for row in dms if row.get('pending_reply', True)]
        inbox_summary.update({'collected': len(report['items']), 'errors': report.get('errors') or {}, 'coverage': report.get('coverage') or {}, 'queue_size': merged['queue_size'], 'dm_total': len(dms), 'dm_count': len(pending_dms), 'dm_pending': [{'author': row.get('author') or '', 'thread_ref': row.get('thread_ref') or '', 'their_text': str(row.get('their_text') or '')[:400], 'received_at': row.get('received_at') or ''} for row in pending_dms]})
        if pending_dms:
            log('inbox/x_dm: %d 条私信待人工看，未进入自动发送队列' % len(pending_dms))
    if go and inbox_writer is not None:
        pending_inbox = [raw for raw in load_queue(queue_file) if str(raw.get('source') or '') == 'inbox' and (not str(raw.get('text') or '').strip())]
        filled = _fill_inbox_rows(queue_file, inbox_writer(pending_inbox), data_dir=data_dir, now=now)
        inbox_summary['written'] = filled['written']
        inbox_summary['queue_size'] = filled['queue_size']
    queue = load_queue(queue_file)
    text_errors = queue_text_errors(queue)
    if text_errors:
        return {'ok': False, 'reason': 'queue_text_missing', 'night': night, 'wave': wave, 'campaign': campaign, 'planned': 0, 'count': len(text_errors), 'rows': text_errors[:20], 'message': '队列里有 %d 行缺少正文；补正文后重跑本波，不发送半波。' % len(text_errors)}
    inbox_summary['pending_text'] = sum((1 for raw in queue if str(raw.get('source') or '') == 'inbox' and (not str(raw.get('text') or '').strip())))
    stale = stale_rows(queue, policy, now=now)
    stale_keys = {_queue_key(row) for row in stale}
    probe_actions = max(1, int(stops_config.get('probe_actions', STOP_PROBE_ACTIONS)))
    blocked = {name: state == 'open' for (name, state) in stop_states.items()}
    if all(blocked.values()):
        return {'ok': False, 'reason': 'all_channels_stopped', 'night': night, 'stop_states': stop_states}
    half_open = {name for (name, state) in stop_states.items() if state == 'half_open'}
    preflight_summary: Dict[str, Any] = {'enabled': False, 'channels': {}}
    preflight_skipped: Dict[str, str] = {}
    if go and ready_preview and (bool((policy.get('wave_preflight') or {}).get('enabled', False)) if preflight is None else bool(preflight)):
        from core.wave_preflight import check as check_wave
        preflight_summary = check_wave(policy, session=used_session, log=log, data_dir=data_dir, repair=bool(scheduled_scope.targets()))
        preflight_summary['enabled'] = True
        for (site, observation) in preflight_summary.get('channels', {}).items():
            if observation.get('ok') and scheduled_scope.account(site):
                try:
                    scheduled_scope.check_identity(site, observation.get('handle'))
                except scheduled_scope.ScopeError as exc:
                    targets = scheduled_scope.targets()
                    failure = {'ok': False, 'reason': str(exc), 'night': night, 'wave': wave, 'scheduled_job_id': scheduled_scope.job_id(), 'channel': site, 'campaign': campaign, 'preflight': preflight_summary, 'results': [], 'planned': 0, 'stopped': {site: str(exc)}, 'business_targets': scheduled_scope.business_targets(), 'supply': {key: {'configured': count, 'scheduled': 0} for (key, count) in targets.items()}}
                    out = wave_summary_path(data_dir, night, wave, scheduled_scope.job_id())
                    _atomic_write_text(out, json.dumps(failure, ensure_ascii=False, indent=1))
                    failure['summary_path'] = str(out.resolve())
                    return failure
        for (site, row) in (preflight_summary.get('channels') or {}).items():
            if not row.get('ok'):
                preflight_skipped[site] = str(row.get('reason') or 'unavailable')
    unusable = {name for (name, stopped) in blocked.items() if stopped}
    unusable.update(preflight_skipped)
    manifest_summary: Dict[str, Any] = {}
    if go:
        from core import run_manifest
        try:
            manifest_summary = run_manifest.write_manifest(data_dir, source_dir=Path(__file__).resolve().parents[3], queue_path=queue_file, policy=policy, night=night, wave=wave, campaign=campaign, session=used_session, preflight=preflight_summary, now=now, attempt_id=context.attempt_id, policy_load=policy_load)
        except (OSError, ValueError) as exc:
            return {'ok': False, 'reason': 'manifest_error', 'error': str(exc), 'night': night, 'wave': wave, 'campaign': campaign}
    ledger = Ledger(data_dir / 'ledger.jsonl')
    eligible = [row for row in queue if _queue_key(_normalize(row)) not in stale_keys and str(row.get('channel') or row.get('platform') or '') not in unusable]
    platform_skipped = []
    from core import platform_compliance
    x_attested = platform_compliance.owner_attested_active(data_dir, 'x', now=now)
    for raw in list(eligible):
        row = _normalize(raw)
        if row['channel'] == 'x' and (not x_attested):
            eligible.remove(raw)
            platform_skipped.append({'channel': row['channel'], 'action': row['action'], 'target': row['target'], 'reason': 'account_authorization_required'})
    prepared = plan(eligible, policy, ledger=ledger, now=now, budget_sec=budget_sec, max_actions=max_actions, campaign=campaign, throttle=Throttle(data_dir / 'state'), data_dir=data_dir, accounts=account_map, runtime_gates=bool(scheduled_scope.targets()), policy_load=policy_load)
    prepared['skipped'].extend(platform_skipped)
    approved_targets = scheduled_scope.targets()
    execution_recheck = None
    if approved_targets:
        from core.cycle_feasibility import recheck_execution
        execution_recheck = recheck_execution(prepared, approved_targets, max_actions=max_actions)
        if go and execution_recheck['status'] == 'BLOCKED':
            return {'ok': False, 'reason': 'capacity_recheck_failed', 'night': night, 'wave': wave, 'campaign': campaign, 'planned': len(prepared['scheduled']), 'recheck': execution_recheck, 'next': '本波在发送前复核失败：授权、内容或队列状态与审批时不一致。先补齐阻断项再重跑，不发送半波。'}
    policy_trace = {'policy_sha256': str(policy_load.get('effective_sha256') or ''), 'approved_targets': approved_targets, 'planned': execution_recheck.get('planned') if execution_recheck else {}, 'shortfalls': execution_recheck.get('shortfalls') if execution_recheck else {}, 'blocking_reasons': execution_recheck.get('blocking_reasons') if execution_recheck else {}, 'skipped_reasons': execution_recheck.get('skipped') if execution_recheck else {}, 'max_actions': max_actions}
    from core import policy_lint
    policy_lint.append_trace(data_dir, policy_trace, night=night, wave=wave)
    summary: Dict[str, Any] = {'ok': True, 'wave': wave, 'campaign': campaign, 'night': night, 'run_context': context.correlation(), 'dry': not go, 'scheduled_job_id': scheduled_scope.job_id(), 'bridge_session': used_session, 'planned': len(prepared['scheduled']), 'skipped': prepared['skipped'], 'results': [], 'stopped': {}, 'execution_recheck': execution_recheck, 'policy_trace': policy_trace, 'deferred': [], 'deferred_channels': [], 'pruned_stale': 0, 'gone': 0, 'stale': [{'channel': row['channel'], 'action': row['action'], 'target': row['target'], 'age_hours': _age_hours(row, now=now)} for row in stale], 'usage': prepared['usage'], 'supply': prepared['supply'], 'wave_limit': prepared['wave_limit'], 'content': prepared['content'], 'content_text': prepared['content_text'], 'content_gate': prepared['content_gate'], 'safety': prepared['safety'], 'policy_load': prepared['policy_load'], 'inbox': inbox_summary, 'preflight': preflight_summary, 'manifest': manifest_summary, 'preflight_skipped': preflight_skipped, 'preflight_skipped_rows': sum((1 for row in queue if str(row.get('channel') or row.get('platform') or '') in preflight_skipped)), 'stop_states': stop_states, 'half_open': sorted(half_open), 'stop_recovery': {}, 'execution': transports.selection_map(((str(row.get('channel') or ''), str(row.get('action') or '')) for row in prepared['scheduled'])), 'business_targets': scheduled_scope.business_targets(), 'started_at': now.isoformat(timespec='seconds')}
    if go and prepared['content_gate']['blocked']:
        summary['ok'] = False
        summary['reason'] = 'content_gate_blocked'
    if not go:
        summary['scheduled'] = [{'channel': row['channel'], 'action': row['action'], 'target': row['target'], 'delay_sec': row['delay_sec'], 'actor': row['actor']} for row in prepared['scheduled']]
        return summary
    dropped = set()
    deferred_channels: Dict[str, str] = {}
    deferred_rows: List[Dict[str, Any]] = []
    supply_updates: List[Tuple[str, str, str]] = []
    began = time.monotonic()
    deadline = began + max(0, int(budget_sec))
    budget_exhausted = False
    remaining = [dict(raw) for raw in queue]
    queue_dirty = False
    pruned = 0
    if stale_keys:
        kept = [raw for raw in remaining if _queue_key(_normalize(raw)) not in stale_keys]
        pruned = len(remaining) - len(kept)
        remaining = kept
        queue_dirty = True
        try:
            save_queue(queue_file, remaining)
        except OSError as exc:
            log('[queue] 丢弃超龄草稿后回写失败：%s' % exc)
    summary['pruned_stale'] = pruned

    def _consume(row: Dict[str, Any]) -> None:
        nonlocal remaining
        nonlocal queue_dirty
        queue_dirty = True
        from core.queue_store import QueueStore
        try:
            remaining = QueueStore(queue_file).consume(remaining, row, action_id=str(row.get('id') or ''))
            return
        except Exception as exc:
            log('[queue] 出队事件写入失败，尝试兼容快照回写：%s' % exc)
        key = _queue_key(_normalize(row))
        remaining = [raw for raw in remaining if _queue_key(_normalize(raw)) != key]
        try:
            save_queue(queue_file, remaining)
        except OSError as exc:
            log('[queue] 回写失败（不影响本条发送）：%s' % exc)

    def _defer(row: Dict[str, Any], reason: str) -> None:
        deferred_rows.append({'channel': row['channel'], 'action': row['action'], 'target': row['target'], 'actor': row['actor'], 'reason': reason})
        if str(row.get('source') or '') == 'inbox':
            inbox_tracking.mark_updated(data_dir, row, 'drafted', by='cycle', reason=reason)
    pending = [dict(row) for row in prepared['scheduled']]
    probes_left = {name: probe_actions for name in half_open}
    if half_open:
        kept = []
        for item in pending:
            if item['channel'] in half_open:
                if probes_left.get(item['channel'], 0) <= 0:
                    _defer(item, 'stop_probe_pending')
                    continue
                probes_left[item['channel']] -= 1
            kept.append(item)
        pending = kept
    bound = scheduled_scope.bound_items(data_dir)
    if bound:
        kept = []
        for item in pending:
            if bound.get(item['id']) == scheduled_scope._signature(item):
                _defer(item, 'approval_required')
                continue
            kept.append(item)
        pending = kept
    inbox_tracking.mark_planned(data_dir, pending, wave=wave, now=now)
    observed_durations = duration_stats(data_dir)
    previous = usage(ledger, policy, now=now)
    last_channel: Dict[str, float] = {}
    for (key, when) in (previous.get('last') or {}).items():
        channel = key.split('/')[0]
        last_channel[channel] = max(last_channel.get(channel, 0.0), when.timestamp())
    last_any = max(last_channel.values()) if last_channel else 0.0
    (streak_channel, streak_count) = recent_streak(ledger, policy, now=now)
    summary['scheduler'] = {'mode': 'adaptive', 'durations': observed_durations, 'decisions': []}
    worker = None
    prefetch_config = (policy.get('supply') or {}).get('prefetch') or {}
    prefetch_enabled = bool(prefetch_config.get('enabled', False)) if prefetch is None else bool(prefetch)
    if prefetch_enabled:
        from core.supply_prefetch import Prefetcher
        worker_policy = json.loads(json.dumps(policy))
        worker_policy.setdefault('supply', {}).setdefault('prefetch', {})['enabled'] = True
        worker = Prefetcher(data_dir, worker_policy, ledger=ledger, log=log)
        summary['prefetch'] = worker.start()
    try:
        while pending:
            for item in list(pending):
                if item['channel'] in dropped:
                    _defer(item, 'channel_stopped:%s' % (summary['stopped'].get(item['channel']) or 'stopped'))
                    pending.remove(item)
                elif item['channel'] in deferred_channels:
                    _defer(item, deferred_channels[item['channel']])
                    pending.remove(item)
            if not pending:
                break
            if budget_exhausted or time.monotonic() >= deadline:
                budget_exhausted = True
                for item in pending:
                    _defer(item, 'wave_budget')
                break
            (index, ready_at, decision) = choose_next(pending, policy, now=_now(), last_channel=last_channel, last_any=last_any, durations=observed_durations, last_channel_name=streak_channel, streak_count=streak_count)
            row = pending.pop(index)
            wait = ready_at - _now().timestamp()
            if wait > 0:
                budget_left = deadline - time.monotonic()
                if wait >= budget_left:
                    budget_exhausted = True
                    _defer(row, 'wave_budget')
                    continue
                time.sleep(wait)
            if time.monotonic() >= deadline:
                budget_exhausted = True
                _defer(row, 'wave_budget')
                continue
            started = max(ready_at, _now().timestamp())
            last_channel[row['channel']] = started
            last_any = started
            if decision.get('rotation_break'):
                streak_count = 0
            if row['channel'] == streak_channel:
                streak_count += 1
            else:
                streak_channel = row['channel']
                streak_count = 1
            summary['scheduler']['decisions'].append(dict(decision, started_at=_dt.datetime.fromtimestamp(started, tz=now.tzinfo).isoformat(timespec='seconds')))
            try:
                try:
                    scheduled_scope.check_item(row)
                except scheduled_scope.ScopeError as exc:
                    summary.update(ok=False, reason=str(exc))
                    _defer(row, str(exc))
                    for outstanding in pending:
                        _defer(outstanding, str(exc))
                    break
                got = run_action(channel=row['channel'], action=row['action'], data_dir=data_dir, text=row['text'], target=row['target'], go=True, campaign=campaign, actor=row['actor'], log=log, transport=str(row.get('transport') or ''), legacy_cdp=bool(row.get('legacy_cdp', False)), operator='cycle:%s' % wave, run_id=campaign, attempt_id=context.attempt_id, queue_item_id=str(row.get('id') or ''))
                state = got.get('result') or ('skipped' if got.get('skipped') else 'unknown')
                ledger_state = got.get('ledger_result') or ('committed' if state == 'success' else state)
                engine = got.get('engine') or {}
                error_text = str(got.get('error') or engine.get('err') or '')[:300]
                gone = bool(got.get('gone')) or error_text == 'post gone'
                candidate = str(row.get('supply_key') or '')
                if not candidate:
                    try:
                        candidate = supply_pool.candidate_key(row)
                    except Exception:
                        candidate = ''
                summary['results'].append({'channel': row['channel'], 'action': row['action'], 'target': row['target'], 'actor': row['actor'], 'result': state, 'ledger_result': got.get('ledger_result') or '', 'reason': str(got.get('reason') or ''), 'error': error_text, 'gone': gone, 'ok': bool(got.get('ok')), 'ref': got.get('ref') or '', 'reason': got.get('reason') or '', 'dispatch_state': 'not_dispatched' if got.get('dispatched') is False else ledger_state, 'queue_item_id': str(row.get('id') or ''), 'run_id': context.run_id, 'attempt_id': context.attempt_id, 'action_id': str(row.get('id') or ''), 'candidate_key': candidate})
                if str(row.get('source') or '') == 'inbox':
                    inbox_tracking.mark_result(data_dir, row, ledger_state or state, ref=str(got.get('ref') or ''), wave=wave, reason=error_text or str(got.get('reason') or ''))
                if row['channel'] in half_open:
                    if ledger_state == 'committed':
                        clear_stopped(data_dir, night, row['channel'])
                        summary['stop_recovery'][row['channel']] = 'probe_ok'
                    else:
                        summary['stop_recovery'][row['channel']] = 'probe_%s' % (ledger_state or state or 'unknown')
                if candidate:
                    supply_updates.append((candidate, ledger_state, error_text))
                if gone:
                    summary['gone'] += 1
                    _consume(row)
                elif ledger_state in ('committed', 'indeterminate', 'skipped', 'target_rejected', 'unavailable_or_unrenderable'):
                    _consume(row)
                if ledger_state == 'blocked' and (got.get('reason') == 'scheduled_account_mismatch' or error_text.partition(':')[0] == 'scheduled_account_mismatch'):
                    deferred_channels[row['channel']] = 'scheduled_account_mismatch'
                    summary['stopped'][row['channel']] = 'scheduled_account_mismatch'
                if ledger_state == 'indeterminate':
                    ref = str(got.get('ref') or '')
                    mark_stopped(data_dir, night, row['channel'], 'indeterminate', requires_human_resolution=True, unresolved_ref=ref)
                    deferred_channels[row['channel']] = 'indeterminate_pending_review'
                    summary['stopped'][row['channel']] = 'indeterminate_pending_review'
                    log('[%s] 结果未知：本渠道停批，人工裁决前不再发送' % row['channel'])
            except StopChannel as exc:
                mark_stopped(data_dir, night, row['channel'], exc.reason, reset_at=str(getattr(exc, 'reset_at', '') or ''))
                dropped.add(row['channel'])
                summary['stopped'][row['channel']] = exc.reason
                if row['channel'] in half_open:
                    summary['stop_recovery'][row['channel']] = 'probe_failed'
                log('[%s] 停手：%s' % (row['channel'], exc.reason))
            except ActionBlocked as exc:
                summary['results'].append({'channel': row['channel'], 'action': row['action'], 'target': row['target'], 'actor': row.get('actor', ''), 'result': 'blocked', 'ledger_result': 'blocked', 'code': exc.code, 'reason': exc.code, 'error': str(exc)[:300], 'ok': False, 'queue_item_id': str(row.get('id') or '')})
                if exc.code == 'tab_hidden':
                    deferred_channels[row['channel']] = 'tab_hidden'
                    _defer(row, 'tab_hidden')
                    log('[%s] 标签页不可见，本波推迟该渠道（不发送、不占额度）' % row['channel'])
            except BridgeError as exc:
                if exc.code in ('tab_not_found', 'tab_open_timeout'):
                    deferred_channels[row['channel']] = exc.code
                    _defer(row, exc.code)
                    log('[%s] 没有可用标签页（%s），本波推迟该渠道（不发送、不占额度）' % (row['channel'], exc.code))
                    continue
                summary['ok'] = False
                summary['error'] = 'bridge: %s' % exc
                summary['stopped']['bridge'] = str(exc)
                for leftover in pending:
                    _defer(leftover, 'bridge_unavailable: %s' % (exc.code or 'bridge'))
                pending = []
                break
    finally:
        if worker is not None:
            summary['prefetch'] = worker.finish()
    states = [str(r.get('ledger_result') or ('committed' if r.get('result') == 'success' else r.get('result') or '')) for r in summary['results']]
    for state in ('committed', 'failed', 'indeterminate', 'blocked'):
        summary[state] = states.count(state)
    summary['supply_updates'] = {'used': 0, 'rejected': 0, 'errors': []}
    seen_pool: set = set()
    for (key, ledger_state, error_text) in supply_updates:
        if key in seen_pool:
            continue
        seen_pool.add(key)
        if ledger_state in ('committed', 'indeterminate'):
            (status, why) = ('used', '')
        elif ledger_state in TARGET_BLOCKED:
            (status, why) = ('rejected', error_text or ledger_state)
        else:
            continue
        try:
            supply_pool.mark(data_dir, key, status, why=why)
            summary['supply_updates'][status] += 1
        except supply_pool.PoolError:
            continue
        except OSError as exc:
            summary['supply_updates']['errors'].append('%s: %s' % (key, exc))
    summary['budget_exhausted'] = budget_exhausted
    summary['deferred'] = deferred_rows
    summary['deferred_channels'] = sorted(deferred_channels)
    try:
        if queue_dirty:
            save_queue(queue_file, remaining)
        summary['queue_compacted'] = queue_dirty
    except (OSError, ValueError, RuntimeError) as exc:
        summary['queue_compacted'] = False
        summary['queue_compaction_error'] = str(exc)
    summary['consumed'] = len(queue) - summary['pruned_stale'] - len(remaining)
    summary['queue_left'] = len(remaining)
    summary.update(wave_gap_state(summary.get('planned') or 0, len(summary['results']), stopped=summary.get('stopped') or {}, deferred=summary.get('deferred') or [], deferred_channels=summary.get('deferred_channels') or []))
    summary['elapsed_sec'] = int(time.monotonic() - began)
    out = wave_summary_path(data_dir, night, wave, summary.get('scheduled_job_id'))
    _atomic_write_text(out, json.dumps(summary, ensure_ascii=False, indent=1))
    summary['summary_path'] = str(out)
    return summary
