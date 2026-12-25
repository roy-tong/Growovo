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

def _now(tz: Optional[_dt.tzinfo]=None) -> _dt.datetime:
    return _dt.datetime.now(tz or _dt.datetime.now().astimezone().tzinfo)

def _parse(value: Any, tz: Optional[_dt.tzinfo]=None) -> Optional[_dt.datetime]:
    text = str(value or '').strip()
    if not text:
        return None
    try:
        got = _dt.datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None
    if got.tzinfo is None:
        got = got.replace(tzinfo=tz or _dt.datetime.now().astimezone().tzinfo)
    return got

def bridge_session(policy: Dict[str, Any]) -> str:
    """本轮使用的 WebBridge 会话名；空值表示沿用环境变量或默认 growovo。

    会话名决定能看见哪一组标签页。cycle attach 与 cycle run 必须用同一个会话，
    否则 attach 检查到的可见 X 页在执行时不在视野里，只会得到 tab_hidden。
    """
    return str((policy.get('bridge') or {}).get('session') or '').strip()

def _use_session(session: str) -> str:
    """把会话名落到 wb 模块全局；之后 BrowserAttach() 的无参构造会沿用它。"""
    name = str(session or '').strip()
    if name:
        from core.bridge import wb
        wb.set_session(name)
    return name

def night_start(now: _dt.datetime, policy: Dict[str, Any]) -> Optional[_dt.datetime]:
    """当前时段所属夜间的开始时间；不在窗口内返回 None。"""
    window = policy.get('window') or {}
    if window.get('start_at') or window.get('end_at'):
        start = _parse(window.get('start_at'), now.tzinfo)
        end = _parse(window.get('end_at'), now.tzinfo)
        if not start or not end or end <= start:
            return None
        return start if start <= now < end else None
    windows = window.get('windows')
    if windows:
        starts = [night_start(now, {'window': row}) for row in windows]
        valid = [value for value in starts if value is not None]
        return max(valid) if valid else None
    start_hour = int((policy.get('window') or {}).get('start_hour', 22))
    end_hour = int((policy.get('window') or {}).get('end_hour', 7))
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if end_hour > start_hour:
        candidate = today.replace(hour=start_hour)
        return candidate if candidate <= now < today.replace(hour=end_hour) else None
    if now.hour >= start_hour:
        return today.replace(hour=start_hour)
    if now.hour < end_hour:
        return (today - _dt.timedelta(days=1)).replace(hour=start_hour)
    return None

def night_key(start: Optional[_dt.datetime]) -> str:
    return start.date().isoformat() if start else ''

def action_spec(policy: Dict[str, Any], channel: str, action: str) -> Optional[Dict[str, Any]]:
    return ((policy.get('platforms') or {}).get(channel) or {}).get(action)

def channel_gap(policy: Dict[str, Any], channel: str) -> int:
    """渠道级间隔取该渠道各动作 min_gap_sec 的最大值。"""
    rows = (policy.get('platforms') or {}).get(channel) or {}
    gaps = [int((row or {}).get('min_gap_sec') or 0) for row in rows.values() if isinstance(row, dict)]
    return max(gaps) if gaps else 60

def channel_floor(policy: Dict[str, Any], channel: str) -> int:
    """渠道内任意两条动作之间的最低间隔，取该渠道各动作 min_gap_sec 的最小值。

    动作各按自己的间隔排之后，仍需要一条渠道底线，避免原创和回帖贴着发。
    """
    rows = (policy.get('platforms') or {}).get(channel) or {}
    gaps = [int((row or {}).get('min_gap_sec') or 0) for row in rows.values() if isinstance(row, dict) and int((row or {}).get('min_gap_sec') or 0) > 0]
    return min(gaps) if gaps else 0

def action_gap(policy: Dict[str, Any], channel: str, action: str) -> int:
    """动作级间隔：按该动作自己的 min_gap_sec 排，缺省回落到渠道级。

    取渠道最大值会让 X 的回帖继承原创的 300 秒，一小时只剩 12 条，与策略声明的
    「原创 12/时、回帖 30/时」冲突。动作自己的 min_gap_sec 已经是实测后的保守值。
    """
    spec = action_spec(policy, channel, action) or {}
    gap = int(spec.get('min_gap_sec') or 0)
    return gap if gap > 0 else channel_gap(policy, channel)

def duration_stats(data_dir) -> Dict[str, Dict[str, Any]]:
    """从统一操作日志读取实测耗时；按 channel/action 做 EMA，坏读数不参与。"""
    from core.operations_log import OperationsLog
    stats: Dict[str, Dict[str, Any]] = {}
    try:
        rows = OperationsLog(data_dir).all()
    except Exception:
        return {}
    for row in rows:
        if str(row.get('result') or '') in {'', 'dry-run', 'rejected', 'skipped'}:
            continue
        channel = str(row.get('channel') or '')
        action = str(row.get('action') or '')
        started = _parse(row.get('started_at'), _dt.timezone.utc)
        finished = _parse(row.get('finished_at'), _dt.timezone.utc)
        if not channel or not action or (not started) or (not finished):
            continue
        seconds = (finished - started).total_seconds()
        if seconds < 0 or seconds > 86400:
            continue
        key = '%s/%s' % (channel, action)
        old = stats.setdefault(key, {'samples': 0, 'seconds': 0.0})
        old['seconds'] = seconds if not old['samples'] else round(old['seconds'] * 0.75 + seconds * 0.25, 3)
        old['samples'] += 1
    return stats

def expected_duration(durations: Dict[str, Any], channel: str, action: str) -> float:
    row = durations.get('%s/%s' % (channel, action)) or {}
    return max(0.0, float(row.get('seconds') or 0.0))

def interleave_rules(policy: Dict[str, Any]):
    """同平台连续动作上限与轮换间隔；0 表示不启用。"""
    cfg = policy.get('interleave') or {}
    return (max(0, int(cfg.get('max_consecutive_per_channel') or 0)), max(0, int(cfg.get('rotation_gap_sec') or 0)))

def _ledger_account(row):
    identity = row.get('identity') or {}
    value = row.get('account') or row.get('identity_handle') or row.get('authorized_account') or row.get('handle') or (identity.get('handle') if isinstance(identity, dict) else '')
    return str(value or '').strip().lstrip('@').casefold()

def _usage_in_scope(row, channel, accounts):
    expected = str((accounts or {}).get(channel) or '').strip().lstrip('@').casefold()
    actual = _ledger_account(row)
    return not expected or not actual or actual == expected

def recent_streak(ledger, policy: Dict[str, Any], *, now: _dt.datetime, accounts=None):
    """从账本恢复最近一段连续的同平台已提交动作。

    只看 rotation_gap_sec 内的记录；超过这个间隔视为自然中断，避免把上一波
    很早以前的动作带进本波。返回 (channel, count)；没有则 ("", 0)。
    """
    (max_consec, rotation) = interleave_rules(policy)
    if not max_consec or not rotation:
        return ('', 0)
    cutoff = now.timestamp() - rotation
    channel = ''
    count = 0
    for row in reversed(ledger.all()):
        if str(row.get('result') or '') != 'committed':
            continue
        when = _parse(row.get('ts'), now.tzinfo)
        if not when or when.timestamp() < cutoff:
            break
        current = str(row.get('channel') or '')
        if not current or not _usage_in_scope(row, current, accounts):
            continue
        if not channel:
            (channel, count) = (current, 1)
        elif current == channel:
            count += 1
        else:
            break
    return (channel, min(count, max_consec))

def hour_mode(policy: Dict[str, Any]) -> str:
    """整点小时用于对齐小时波次；未配置时保留滚动 60 分钟。"""
    configured = str((policy.get('quota') or {}).get('hour_mode') or 'rolling')
    return 'calendar' if configured == 'calendar' else 'rolling'

def usage(ledger: Ledger, policy: Dict[str, Any], *, now: _dt.datetime, accounts=None) -> Dict[str, Any]:
    """从账本统计当前夜间与小时窗口的已用额度，以及每对象动作数。"""
    start = night_start(now, policy)
    tz = now.tzinfo
    hour_start = now.replace(minute=0, second=0, microsecond=0) if hour_mode(policy) == 'calendar' else now - _dt.timedelta(hours=1)
    out = {'night': {}, 'hour': {}, 'last': {}, 'actors': {}, 'by_key_actors': {}, 'night_start': start.isoformat() if start else ''}
    for row in ledger.all():
        if str(row.get('result') or '') != 'committed':
            continue
        channel = str(row.get('channel') or '')
        action = str(row.get('action') or '')
        if not action_spec(policy, channel, action) or not _usage_in_scope(row, channel, accounts):
            continue
        when = _parse(row.get('ts'), tz)
        if not when:
            continue
        key = '%s/%s' % (channel, action)
        if start and when >= start:
            out['night'][key] = out['night'].get(key, 0) + 1
            actor = str(row.get('actor') or '').strip().lower()
            if actor and action == 'reply':
                out['actors'][actor] = out['actors'].get(actor, 0) + 1
                bucket = out['by_key_actors'].setdefault(key, {})
                bucket[actor] = bucket.get(actor, 0) + 1
        if when >= hour_start:
            out['hour'][key] = out['hour'].get(key, 0) + 1
        last = out['last'].get(key)
        if last is None or when > last:
            out['last'][key] = when
    return out

def safety_rows(policy: Dict[str, Any], *, used: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Independent hard safety caps; quota.enforce=false never disables this layer."""
    quota = policy.get('quota') or {}
    safety = quota.get('safety') or {}
    enforced = bool(safety.get('enforced', False))
    caps = safety.get('per_night') or {}
    rows = {}
    for (channel, actions) in (policy.get('platforms') or {}).items():
        for action in actions or {}:
            key = '%s/%s' % (channel, action)
            raw_cap = caps.get(key)
            cap = int(raw_cap) if raw_cap is not None else None
            consumed = int((used.get('night') or {}).get(key, 0))
            rows[key] = {'status': 'enforced' if enforced and cap is not None else 'missing' if enforced else 'disabled', 'enforced': enforced, 'cap': cap, 'used': consumed, 'left': max(0, cap - consumed) if enforced and cap is not None else None}
    return rows

def _normalize(item: Dict[str, Any]) -> Dict[str, Any]:
    row = dict(item)
    row['channel'] = str(row.get('channel') or row.get('platform') or '').lower()
    row['action'] = str(row.get('action') or 'reply').lower()
    row['target'] = str(row.get('target') or row.get('thread_ref') or '')
    text = row.get('text') or row.get('body')
    if not text and row.get('body_file'):
        try:
            text = Path(str(row['body_file'])).read_text(encoding='utf-8')
        except OSError:
            text = ''
    row['text'] = str(text or '').strip()
    row['actor'] = str(row.get('actor') or row.get('handle') or row.get('author') or '').strip()
    row['source'] = str(row.get('source') or 'queue')
    return row

def _candidate_key(item: Dict[str, Any]) -> Tuple[str, str, str, str]:
    """回复按目标去重；原创按目标与正文去重，避免改文案后重复回复同一线程。"""
    row = _normalize(item)
    if row['action'] == 'reply':
        return (row['channel'], row['action'], row['target'], '')
    return _queue_key(row)

def stable_id(item: Dict[str, Any]) -> str:
    """队列行稳定标识，与 _candidate_key 同语义：回复看目标，原创看目标+正文。

    回复行的 id 不随正文改动而变——补正文、改措辞之后仍是同一条动作记录，
    否则操作日志和账本会断成两行。原创按正文前 60 字区分，因为同一频道
    会连发多条不同内容。
    """
    row = _normalize(item)
    text_part = '' if row['action'] == 'reply' else row['text'][:60]
    raw = '%s|%s|%s|%s' % (row['channel'], row['action'], row['target'], text_part)
    return 'q:' + hashlib.sha1(raw.encode('utf-8')).hexdigest()[:12]

def _stale(row: Dict[str, Any], *, tz: _dt.tzinfo, now: _dt.datetime, limit_sec: int) -> bool:
    """通知回复行永不超龄；其余行超过 limit_sec 即视为过时草稿。缺时间视为新鲜。"""
    if row.get('source') == 'inbox':
        return False
    queued = _row_queued_at(row, tz)
    if not queued:
        return False
    return (now - queued).total_seconds() > limit_sec

def stale_rows(queue: List[Dict[str, Any]], policy: Dict[str, Any], *, now: _dt.datetime) -> List[Dict[str, Any]]:
    """返回队列里已过时的草稿（归一化后），供 run 丢弃、plan 拒绝。"""
    out: List[Dict[str, Any]] = []
    for raw in queue:
        row = _normalize(raw)
        if _stale(row, tz=now.tzinfo, now=now, limit_sec=_stale_limit(policy)):
            out.append(row)
    return out

def _age_hours(row: Dict[str, Any], *, now: _dt.datetime) -> Optional[float]:
    queued = _row_queued_at(row, now.tzinfo)
    if not queued:
        return None
    return round((now - queued).total_seconds() / 3600, 1)

def _channel_holds(policy: Dict[str, Any]) -> Dict[str, _dt.datetime]:
    """频道暂停：到点前整个渠道不排程，不消耗队列、不计发送失败。"""
    out: Dict[str, _dt.datetime] = {}
    for (name, stamp) in (policy.get('channel_holds') or {}).items():
        try:
            when = _dt.datetime.fromisoformat(str(stamp))
        except (TypeError, ValueError):
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=_dt.timezone.utc)
        out[str(name)] = when
    return out

def _atomic_write_text(path, text: str) -> Path:
    """Compatibility facade over the shared atomic storage port."""
    from core.storage import atomic_write_text
    return atomic_write_text(path, text)

def lock_path(data_dir) -> Path:
    """波次执行锁：`run(go=True)` 全程持有它。

    它同时是「此刻正在写外部站点」的唯一真实信号——挖矿靠它判断写窗口，
    读取方见 `supply_mine.wave_lock_held()`。作业状态不是信号：作业只在结算后
    才落盘，读它读不到"正在跑"。
    """
    return Path(data_dir) / 'state' / 'engagement-cycle.lock'

def stop_path(data_dir, night: str, channel: str) -> Path:
    return Path(data_dir) / 'state' / 'stops' / ('%s-%s.json' % (night, channel))

def _recent_stop_count(data_dir, night: str, channel: str, window: int=_LAZY_DEFAULT) -> int:
    """同一渠道在最近若干天里被停过几次（不含当晚，同账号才算）。"""
    if window is _LAZY_DEFAULT:
        window = STOP_ESCALATION_WINDOW_NIGHTS
    try:
        anchor = _dt.date.fromisoformat(night)
    except ValueError:
        return 0
    from core import scheduled_scope
    account = scheduled_scope.account(channel)
    count = 0
    for path in stop_path(data_dir, night, channel).parent.glob('????-??-??-%s.json' % channel):
        try:
            day = _dt.date.fromisoformat(path.name[:10])
        except ValueError:
            continue
        if day >= anchor or (anchor - day).days > window:
            continue
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        if account and record.get('account') not in {None, account}:
            continue
        count += 1
    return count

def escalated_cooldown(data_dir, night: str, channel: str, cooldown: int=_LAZY_DEFAULT) -> int:
    """本次停手该冷却多久：基础冷却 × 2^历史停手次数，封顶 6 小时。"""
    if cooldown is _LAZY_DEFAULT:
        cooldown = STOP_COOLDOWN_SEC
    base = max(0, int(cooldown))
    repeats = _recent_stop_count(data_dir, night, channel)
    if not repeats:
        return base
    return min(STOP_ESCALATION_CAP_SEC, base * 2 ** min(repeats, 8))

def is_stopped(data_dir, night: str, channel: str) -> bool:
    return stop_path(data_dir, night, channel).is_file()

def stop_record(data_dir, night: str, channel: str) -> Optional[Dict[str, Any]]:
    path = stop_path(data_dir, night, channel)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}

def stop_state(data_dir, night: str, channel: str, *, now: Optional[_dt.datetime]=None, cooldown: int=_LAZY_DEFAULT) -> str:
    """closed=没停过；open=仍在冷却；half_open=冷却已过，可放一条试探。

    停止文件没有可读时间戳时按 open 处理：无法证明冷却已过就继续停，
    宁可少发，不拿真账号试错。
    """
    if cooldown is _LAZY_DEFAULT:
        cooldown = STOP_COOLDOWN_SEC
    from core import scheduled_scope
    account = scheduled_scope.account(channel)
    history = stop_path(data_dir, night, channel).parent
    for previous in sorted(history.glob('????-??-??-%s.json' % channel)):
        previous_night = previous.name[:10]
        if previous_night >= night:
            continue
        older = stop_record(data_dir, previous_night, channel)
        if older and account and (older.get('account') not in {None, account}):
            continue
        if older and _rate_limit_open(older):
            return 'open'
        if older and older.get('requires_human_resolution'):
            ref = older.get('unresolved_ref')
            if not ref or not any((row.get('ref') == ref and row.get('result') in {'committed', 'failed', 'rejected'} for row in Ledger(Path(data_dir) / 'ledger.jsonl').results())):
                return 'open'
    record = stop_record(data_dir, night, channel)
    if record is None or (account and record.get('account') not in {None, account}):
        return 'closed'
    if _rate_limit_open(record):
        return 'open'
    if record.get('requires_human_resolution'):
        ref = str(record.get('unresolved_ref') or '')
        if not ref:
            return 'open'
        rows = Ledger(Path(data_dir) / 'ledger.jsonl').results()
        original = next((row for row in rows if row.get('ref') == ref), None)
        if original is None or original.get('result') == 'indeterminate':
            return 'open'
    at = _parse(record.get('at'))
    if at is None:
        return 'open'
    when = now or _now()
    reset = _parse(record.get('reset_at'))
    if reset is not None:
        return 'open' if when < reset else 'half_open'
    if (when - at).total_seconds() >= escalated_cooldown(data_dir, night, channel, cooldown):
        return 'half_open'
    return 'open'

def clear_stopped(data_dir, night: str, channel: str) -> bool:
    try:
        stop_path(data_dir, night, channel).unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False
