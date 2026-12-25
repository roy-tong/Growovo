"""夜间互动循环：读通知回回复 → 实时选路 → 额度与间隔 → 逐条写。

分工：
  inbox_replies  只读收集通知里的回复（不发送）
  engagement_cycle（本模块）排序、限流、调度，逐条调用 action_gateway
  action_gateway 统一选择传输；action_runner 统一回执、任务结果与操作日志
  browser_write  owner-attested 单条门禁 + 执行 + 回读 + 账本（不重复记账）

三条硬约束贯穿全模块：
  1. 只有回读命中的 committed 才算成功；失败/未知不重试。
  2. 每个外部对象每夜最多 per_actor_cap 次动作（默认 2）。
  3. 平台出现风控信号立即停该渠道，不换马甲、不降间隔。

一条可见性约束：X 时间线与发帖框只在可见标签页渲染（后台标签页或锁屏时
visibilityState 为 hidden）。browser_write 对 X 抛 tab_hidden 时，本模块把
整个 X 渠道推迟到后续波次：不发送、不占额度、不写账本，队列原样保留；
Discord 与 GitHub 不受影响。
"""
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
# 策略单源在 policy_source：`DEFAULT_POLICY` 是代码给的保守缺省与结构，
# 实际节奏值以 data/policies/engagement-cycle.json 为准，来源逐键可查。
from core.policy_source import (DEFAULT_PLAN, DEFAULT_POLICY, DEFAULT_WAVE_BUDGET_SEC, FLOORS,
                            POLICY_LOAD_INVALID, POLICY_LOAD_MISSING,
                            POLICY_LOAD_OK, POLICY_LOAD_UNREADABLE,
                            feasibility as _policy_source_feasibility,
                            load as _policy_source_load,
                            plan_of as _policy_source_plan,
                            report as _policy_source_report,
                            wave_budget_sec)


from core.operations_log import CONTENT_BEARING_WRITE_ACTIONS as TEXT_REQUIRED_ACTIONS


# `POLICY_LOAD_*` 与 `DEFAULT_POLICY` 都从 policy_source 导入并在此转出，
# 保持 `cycle.POLICY_LOAD_INVALID` 这类既有调用面不变。
_WARNED_POLICY_LOADS: set = set()


_CAMPAIGN_DATE = re.compile(r"night-(\d{4})(\d{2})(\d{2})")




STOP_COOLDOWN_SEC = 1800
STOP_PROBE_ACTIONS = 1
# 同一个渠道反复被停，冷却按次翻倍（1h、2h、4h，封顶 6h），并最多回溯一周。
# 一次性平台抖动和「这个账号这周一直在被拦」需要不同的恢复节奏；原来两者都
# 走同一个手写常量 1800 秒。
STOP_ESCALATION_WINDOW_NIGHTS = 7
STOP_ESCALATION_CAP_SEC = 6 * 3600

import types as _types
import importlib as _importlib
_part_0 = _importlib.import_module('core.domains.campaigns.engagement_cycle_parts.budget_1')
_part_1 = _importlib.import_module('core.domains.campaigns.engagement_cycle_parts.core_1')
_part_2 = _importlib.import_module('core.domains.campaigns.engagement_cycle_parts.core_2')
_part_3 = _importlib.import_module('core.domains.campaigns.engagement_cycle_parts.execution_1')
_part_4 = _importlib.import_module('core.domains.campaigns.engagement_cycle_parts.execution_2')
_part_5 = _importlib.import_module('core.domains.campaigns.engagement_cycle_parts.planning_1')
_part_6 = _importlib.import_module('core.domains.campaigns.engagement_cycle_parts.planning_2')
_part_7 = _importlib.import_module('core.domains.campaigns.engagement_cycle_parts.queueing_1')
def _rebind_facade_function(value, g):
    if not isinstance(value, _types.FunctionType):
        return value
    bound = _types.FunctionType(value.__code__, g, value.__name__, value.__defaults__, value.__closure__)
    bound.__kwdefaults__ = value.__kwdefaults__
    bound.__annotations__ = dict(getattr(value, '__annotations__', {}))
    bound.__dict__.update(getattr(value, '__dict__', {}))
    return bound
_g = globals()
for _name in ['policy_load_report', '_warn_policy_degraded', 'load_policy', 'quota_enforced', 'budget_rows', '_stale_limit', '_rate_limit_open', 'acknowledge_rate_limit', 'quota_snapshot']:
    _value = getattr(_part_0, _name, None)
    if _value is not None:
        _value = _rebind_facade_function(_value, _g)
        setattr(_part_0, _name, _value)
        _g[_name] = _value
for _name in ['_now', '_parse', 'bridge_session', '_use_session', 'night_start', 'night_key', 'action_spec', 'channel_gap', 'channel_floor', 'action_gap', 'duration_stats', 'expected_duration', 'interleave_rules', '_ledger_account', '_usage_in_scope', 'recent_streak', 'hour_mode', 'usage', 'safety_rows', '_normalize', '_candidate_key', 'stable_id', '_stale', 'stale_rows', '_age_hours', '_channel_holds', '_atomic_write_text', 'lock_path', 'stop_path', '_recent_stop_count', 'escalated_cooldown', 'is_stopped', 'stop_record', 'stop_state', 'clear_stopped']:
    _value = getattr(_part_1, _name, None)
    if _value is not None:
        _value = _rebind_facade_function(_value, _g)
        setattr(_part_1, _name, _value)
        _g[_name] = _value
for _name in ['mark_stopped', '_safe_path_component', 'smoke']:
    _value = getattr(_part_2, _name, None)
    if _value is not None:
        _value = _rebind_facade_function(_value, _g)
        setattr(_part_2, _name, _value)
        _g[_name] = _value
for _name in ['run']:
    _value = getattr(_part_3, _name, None)
    if _value is not None:
        _value = _rebind_facade_function(_value, _g)
        setattr(_part_3, _name, _value)
        _g[_name] = _value
for _name in ['_run']:
    _value = getattr(_part_4, _name, None)
    if _value is not None:
        _value = _rebind_facade_function(_value, _g)
        setattr(_part_4, _name, _value)
        _g[_name] = _value
for _name in ['wave_gap_state', 'plan']:
    _value = getattr(_part_5, _name, None)
    if _value is not None:
        _value = _rebind_facade_function(_value, _g)
        setattr(_part_5, _name, _value)
        _g[_name] = _value
for _name in ['wave_summary_path']:
    _value = getattr(_part_6, _name, None)
    if _value is not None:
        _value = _rebind_facade_function(_value, _g)
        setattr(_part_6, _name, _value)
        _g[_name] = _value
for _name in ['queue_text_errors', 'choose_next', '_queue_key', '_row_queued_at', '_interleave_by_target', 'load_queue', 'save_queue', '_merge_inbox_rows', '_inbox_identity', '_fill_inbox_rows', 'merge_inbox', 'update_inbox', 'enqueue', 'collect_inbox_report', 'collect_inbox']:
    _value = getattr(_part_7, _name, None)
    if _value is not None:
        _value = _rebind_facade_function(_value, _g)
        setattr(_part_7, _name, _value)
        _g[_name] = _value
del _name, _value


_lock_path = lock_path  # 旧名保留：模块内还有调用点按 _lock_path 取路径
