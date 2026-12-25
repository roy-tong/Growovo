from __future__ import annotations
import json
import sysconfig
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from dataclasses import MISSING as _LAZY_DEFAULT

def render(pid: str) -> str:
    from core.platforms import BY_ID
    name = BY_ID.get(pid, {}).get('name', pid)
    g = graded(pid)
    if not any(g.values()):
        return f'# {name} · 用户经验\n\n还没有收集到，别编。'
    craft = eligible(pid, purpose='craft')
    leads = [r for r in for_platform(pid) if normalize_knowledge_type(r.get('knowledge_type')) == UNVERIFIED_LEAD]
    lines = [f'# {name} · 用户经验', '', '> 两级用法：多源实践（≥2 篇独立来源、采集日期可查）可用于内容工艺，但不等于平台许可；单源线索只作选题参考。正式策略仍要求人工签核。', '']
    if craft:
        lines += ['## 可用于内容工艺（多源实践，采集核验）', '']
        for r in craft[:8]:
            lines.append(f"- **{r['claim']}**（{r['support']} 篇独立来源）")
            if r.get('action'):
                lines.append(f"  - 所以：{r['action']}")
        lines.append('')
    if leads:
        lines += [f'> 另有 {len(leads)} 条单源线索：只作选题参考，不能当规则。', '']
    if g['rule']:
        lines.append('## 人工提炼（历史展示，资格另审）')
        lines.append('')
        for (i, r) in enumerate(g['rule'], 1):
            lines.append(f"{i}. **{r['claim']}**（{r['support']} 篇提到）")
            lines.append(f"   - 所以：{r['action']}")
            lines.append(f"   - 出处：{'；'.join(r.get('sources') or [])}")
            lines.append('')
    if g.get('verbatim'):
        lines.append('## 多篇文章里复现的做法')
        lines.append('')
        for r in g['verbatim'][:8]:
            lines.append(f"- **{r['claim']}**（{r['support']} 篇）→ {r['action']}")
        lines.append('')
    if g.get('topic'):
        lines.append('## 话题观察（说明这是关键变量，不代表做法有效）')
        lines.append('')
        for r in g['topic'][:8]:
            n = r.get('topic_articles') or '?'
            lines.append(f"- {r['claim']}（{n} 篇谈到）")
        lines.append('')
    return '\n'.join(lines)

def as_prompt_lines(pid: str, limit: int=6, purpose: str='craft') -> List[str]:
    """给内容生产用的短句；默认走 craft 口径（多源实践可用，单源线索不可用）。"""
    return [r['action'] for r in eligible(pid, purpose=purpose)[:limit] if str(r.get('action') or '').strip()]

def _age_days(published: Optional[str]) -> Optional[int]:
    if not published:
        return None
    from datetime import date
    try:
        d = date.fromisoformat(str(published)[:10])
    except ValueError:
        return None
    return (date.today() - d).days

def freshness(pid: Optional[str]=None) -> Dict[str, Any]:
    """这批经验的时效：最新一条多久之前、多少条还在窗口内、中位年龄。"""
    rows = load()
    if pid:
        rows = [r for r in rows if r['platform'] == pid]
    ages = sorted((a for a in (_age_days(r.get('published')) for r in rows) if a is not None))
    in_window = [a for a in ages if a <= FRESH_DAYS]
    return {'claims': len(rows), 'dated': len(ages), 'undated': len(rows) - len(ages), 'fresh_claims': len(in_window), 'newest_days': ages[0] if ages else None, 'median_days': ages[len(ages) // 2] if ages else None, 'oldest_days': ages[-1] if ages else None, 'window_days': FRESH_DAYS, 'meets_window': bool(ages) and len(in_window) >= max(1, len(rows) // 2)}

def stale(window: int=_LAZY_DEFAULT) -> List[Dict[str, Any]]:
    """哪些平台该重新采了。没有日期的也算待刷新——无法证明它新。"""
    if window is _LAZY_DEFAULT:
        window = FRESH_DAYS
    from core.platforms import BY_ID
    out = []
    for pid in sorted({r['platform'] for r in load()}):
        rows = [r for r in load() if r['platform'] == pid]
        ages = sorted((a for a in (_age_days(r.get('published')) for r in rows) if a is not None))
        need = not ages or ages[0] > window
        out.append({'platform': pid, 'name': BY_ID.get(pid, {}).get('name', pid), 'claims': len(rows), 'newest_days': ages[0] if ages else None, 'needs_refresh': need, 'why': '没有发布时间，无法证明是新的' if not ages else f'最新一条已是 {ages[0]} 天前，超过 {window} 天窗口'})
    return out

def maintenance_plan(window: int=_LAZY_DEFAULT) -> Dict[str, Any]:
    """维护计划：哪些平台要重采、采多少、多久一次。"""
    if window is _LAZY_DEFAULT:
        window = FRESH_DAYS
    s = stale(window)
    todo = [x for x in s if x['needs_refresh']]
    return {'window_days': window, 'min_support': MIN_SUPPORT, 'target_per_platform': 50, 'refresh_cadence_days': window // 2, 'platforms_needing_refresh': todo, 'command': 'python3 scripts/harvest_experience.py --platform <id> --pages 50', 'note': '经验是主观的，样本不足就不该当结论：单平台至少 50 条、每条至少 2 篇独立来源、且发布时间在窗口内，三个条件同时满足才算可信'}
