from __future__ import annotations
import json
import sysconfig
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from dataclasses import MISSING as _LAZY_DEFAULT

def assess_eligibility(row: Dict[str, Any], *, purpose: str='strategy', on: Optional[Union[str, date]]=None) -> Dict[str, Any]:
    """Explain whether one record may be used for strategy or only an experiment.

    This function is deliberately conservative: missing provenance never inherits
    eligibility from ``kind='rule'`` or from a large ``support`` number.
    """
    purpose = str(purpose or 'strategy').lower()
    if purpose in ('content', 'playbook'):
        purpose = 'craft'
    if purpose not in ('strategy', 'craft', 'experiment', 'generalization'):
        raise ValueError('purpose 必须是 strategy / craft / experiment / generalization')
    today = _as_date(on) or date.today()
    kind = normalize_knowledge_type(row.get('knowledge_type'))
    reasons: List[str] = []
    if not kind:
        reasons.append('缺少或无法识别 knowledge_type')
    canonical = canonicalize_url(row.get('canonical_url'))
    if not canonical and kind not in (MULTI_SOURCE_PRACTICE, UNVERIFIED_LEAD):
        reasons.append('缺少有效 canonical_url')
    rights_review = _rights_review(row, today)
    reasons.extend(rights_review['issues'])
    if _relevance_score(row) < 0.5:
        reasons.append('相关性不足或尚未复核')
    human_review = _human_review(row, today, canonical)
    ingest_review = _ingest_review(row, today)
    review_grade = human_review['grade']
    if review_grade != 'traceable_review' and ingest_review['grade'] == 'ingest_verified':
        review_grade = 'ingest_verified'
    if purpose in ('strategy', 'generalization'):
        if review_grade != 'traceable_review':
            reasons.extend(human_review['issues'])
            if review_grade == 'ingest_verified':
                reasons.append('多源实践只做了采集核验；正式策略需要人工批量签核')
            elif human_review['grade'] == 'internal_self_report':
                reasons.append('内部自报只能生成限定实验，正式策略需要可追溯审查')
    elif review_grade not in ('traceable_review', 'internal_self_report', 'ingest_verified'):
        reasons.extend(human_review['issues'])
        if ingest_review['issues']:
            reasons.extend(ingest_review['issues'])
    origin = str(row.get('origin') or row.get('source_type') or '').lower()
    if ('asr' in origin or 'transcript' in origin) and 'asr' not in row and ('is_asr' not in row):
        reasons.append('转写内容缺少 ASR 标记')
    status = str(row.get('status') or '').strip().lower()
    if row.get('expired') is True or status in INACTIVE_STATES:
        reasons.append('记录已过期、撤回或被替代')
    valid_from = _as_date(row.get('valid_from'))
    if row.get('valid_from') and valid_from is None:
        reasons.append('valid_from 日期无效')
    elif valid_from and valid_from > today:
        reasons.append('记录尚未生效')
    valid_until = _as_date(row.get('valid_until') or row.get('expires_at'))
    if (row.get('valid_until') or row.get('expires_at')) and valid_until is None:
        reasons.append('有效期日期无效')
    elif valid_until and valid_until < today:
        reasons.append('记录已超过有效期')
    if kind:
        date_fields = {OFFICIAL_RULE: ('current_verified_at', 'verified_at', 'reviewed_at', 'published'), FIRST_PARTY_TEST: ('tested_at', 'observed_at', 'published'), MULTI_SOURCE_PRACTICE: ('observed_at', 'collected_at', 'published')}.get(kind, ('published', 'observed_at', 'tested_at'))
        observed = next((_as_date(row.get(f)) for f in date_fields if _as_date(row.get(f))), None)
        if observed is None:
            reasons.append('缺少可判断新鲜度的有效日期')
        elif observed > today:
            reasons.append('来源日期在未来')
        else:
            try:
                window = int(row.get('freshness_days') or TRACK_FRESH_DAYS[kind])
                if window <= 0 or (kind == SHORT_TERM_TACTIC and window > 30):
                    raise ValueError
                if (today - observed).days > window:
                    reasons.append(f'超过 {kind} 的 {window} 天新鲜度窗口')
            except (TypeError, ValueError):
                reasons.append('freshness_days 无效')
    sources = _independent_sources(row, canonical)
    support = _support(row)
    generalizable = False
    if kind == OFFICIAL_RULE:
        current = row.get('currently_effective', row.get('current', row.get('effective')))
        if current is False or (current is not True and status not in CURRENT_STATES):
            reasons.append('官方规则没有当前有效标记')
        if not _official(row):
            reasons.append('没有官方权威身份证据')
        if len(sources) != 1 or support != 1:
            reasons.append('官方规则必须只对应一个官方权威来源')
        generalizable = True
    elif kind == REPRODUCIBLE_METHOD:
        if not str(row.get('mechanism') or '').strip():
            reasons.append('可复现方法缺少机制解释')
        if support < MIN_SUPPORT or len(sources) < MIN_SUPPORT:
            reasons.append('可复现方法至少需要两个独立来源')
        if not _independently_reproduced(row):
            reasons.append('缺少独立复现证据')
        generalizable = support >= MIN_SUPPORT and len(sources) >= MIN_SUPPORT
    elif kind == SINGLE_EXPERT:
        if support != 1 or len(sources) != 1:
            reasons.append('单篇资深经验必须保持单篇来源边界')
        if not _verified_author_and_scenario(row):
            reasons.append('作者或场景真实性尚未核验')
        if purpose in ('strategy', 'craft'):
            reasons.append('单篇资深经验只能生成实验，不能直接进入策略或内容规范')
    elif kind == SHORT_TERM_TACTIC:
        generalizable = support >= MIN_SUPPORT and len(sources) >= MIN_SUPPORT
        if purpose in ('strategy', 'craft') and (not generalizable):
            reasons.append('support=1 的短期技巧只能生成实验，不能当普遍规律')
    elif kind == MULTI_SOURCE_PRACTICE:
        if support < MIN_SUPPORT or len(sources) < MIN_SUPPORT:
            reasons.append('多源实践至少需要两篇独立来源')
        if not str(row.get('action') or '').strip():
            reasons.append('多源实践缺少可执行动作 action')
        generalizable = False
    elif kind == UNVERIFIED_LEAD:
        reasons.append('单源/未复核线索：只能展示，不能进策略或实验')
        generalizable = False
    elif kind == FIRST_PARTY_TEST:
        if not str(row.get('action') or '').strip():
            reasons.append('自有实测缺少动作')
        if 'result' not in row or row.get('result') in (None, ''):
            reasons.append('自有实测缺少结果')
        if _sample_size(row) < 1:
            reasons.append('自有实测缺少有效样本量')
        if not _cost_present(row):
            reasons.append('自有实测缺少成本')
        generalizable = False
    if purpose == 'generalization' and (not generalizable):
        reasons.append('该记录只能限定场景使用，不能普遍化')
    return {'eligible': not reasons, 'reasons': reasons, 'knowledge_type': kind, 'purpose': purpose, 'canonical_url': canonical, 'support': support, 'independent_sources': sources, 'asr': _asr_used(row), 'generalizable': generalizable, 'rights_review': rights_review, 'review_grade': review_grade, 'ingest_review': ingest_review, 'review_records': human_review['records'], 'source_domains': human_review['source_domains'], 'experiment_only': kind == SINGLE_EXPERT or (kind == SHORT_TERM_TACTIC and support < MIN_SUPPORT) or human_review['grade'] == 'internal_self_report'}

def is_eligible(row: Dict[str, Any], *, purpose: str='strategy', on: Optional[Union[str, date]]=None) -> bool:
    return assess_eligibility(row, purpose=purpose, on=on)['eligible']

def eligible(subject: Any=None, *, rows: Optional[Iterable[Dict[str, Any]]]=None, pid: Optional[str]=None, platform: Optional[str]=None, purpose: str='strategy', knowledge_type: Optional[str]=None, on: Optional[Union[str, date]]=None) -> Any:
    """Query eligible records, or return a boolean when passed one record.

    ``eligible('reddit')`` reads the bundled library; ``eligible(rows=...)``
    filters an imported collection; ``eligible(record)`` is a convenience gate.
    """
    if isinstance(subject, dict):
        return is_eligible(subject, purpose=purpose, on=on)
    if isinstance(subject, str):
        pid = subject
    elif subject is not None:
        if rows is not None:
            raise ValueError('rows 不能重复提供')
        rows = subject
    pid = pid or platform
    if pid:
        from core.platforms import BY_ID
        if pid not in BY_ID:
            for (key, value) in BY_ID.items():
                if pid == value.get('name') or pid in value.get('aliases', ()):
                    pid = key
                    break
    wanted = normalize_knowledge_type(knowledge_type) if knowledge_type else ''
    if knowledge_type and (not wanted):
        return []
    out = []
    for row in load() if rows is None else rows:
        if pid and row.get('platform') != pid:
            continue
        if wanted and normalize_knowledge_type(row.get('knowledge_type')) != wanted:
            continue
        if is_eligible(row, purpose=purpose, on=on):
            out.append(row)
    return out

def adopt_rows(rows: Iterable[Dict[str, Any]], *, min_support: int=_LAZY_DEFAULT, on: Optional[Union[str, date]]=None, dates: Optional[Dict[str, str]]=None, revisit_leads: bool=False, pipeline: str='experience-adopt') -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """给旧记录补 knowledge_type：多源实践 / 单源线索。

    这是机器分类，不是人工复核：
      - 多源实践要求 ≥min_support 篇独立来源 + 可判断的采集日期，
        补独立来源、权利依据（公开文章摘要、署名出处）和 ingest 记录；
      - 其余标成单源线索，明确不能当规则用。
    只改没类型的记录，已有 knowledge_type 的一条不动（可重复运行）。
    """
    if min_support is _LAZY_DEFAULT:
        min_support = MIN_SUPPORT
    today = _as_date(on) or date.today()
    out: List[Dict[str, Any]] = []
    report: Dict[str, Any] = {'total': 0, 'already_typed': 0, 'multi_source': 0, 'lead': 0, 'revisited': 0, 'platforms': {}, 'pipeline': pipeline}
    given = dict(dates or {})
    for (index, row) in enumerate(rows):
        item = dict(row)
        report['total'] += 1
        current = normalize_knowledge_type(item.get('knowledge_type'))
        if current and (not (revisit_leads and current == UNVERIFIED_LEAD)):
            report['already_typed'] += 1
            out.append(item)
            continue
        support = _support(item)
        sources = [str(x).strip() for x in item.get('sources') or [] if str(x).strip()]
        unique = sorted(set(sources))
        observed = _as_date(item.get('collected_at')) or _as_date(item.get('observed_at')) or _as_date(item.get('published'))
        date_basis = 'collected_at' if _as_date(item.get('collected_at')) else 'published'
        if observed is None:
            recorded = _as_date(given.get(str(item.get('claim') or '')))
            if recorded is not None:
                (observed, date_basis) = (recorded, 'first_recorded_in_git')
        can_multi = support >= min_support and len(unique) >= min_support and (observed is not None)
        pid = str(item.get('platform') or '')
        if can_multi:
            item['knowledge_type'] = MULTI_SOURCE_PRACTICE
            item.setdefault('independent_sources', unique)
            item['observed_at'] = observed.isoformat()
            item['relevance'] = 'platform_match'
            item['rights'] = {'status': 'fair_use', 'basis': 'public_post_summary_attributed', 'confirmed_by': pipeline, 'confirmed_at': today.isoformat(), 'evidence_ref': f'experience.jsonl#{pid}:{index + 1}'}
            item['ingest'] = {'pipeline': pipeline, 'version': 1, 'at': today.isoformat(), 'min_support': min_support, 'independent_sources': len(unique), 'date_basis': date_basis}
            report['multi_source'] += 1
            report['platforms'][pid] = report['platforms'].get(pid, 0) + 1
        else:
            item['knowledge_type'] = UNVERIFIED_LEAD
            reason = 'missing_date' if support >= min_support and len(unique) >= min_support else 'single_source'
            item['ingest'] = {'pipeline': pipeline, 'version': 1, 'at': today.isoformat(), 'reason': reason}
            if current:
                report['revisited'] += 1
            report['lead'] += 1
        out.append(item)
    return (out, report)

def save_rows(rows: Iterable[Dict[str, Any]], path: Optional[Path]=None) -> Path:
    """原子写回 experience.jsonl；写完清缓存，调用方不用自己 reload。"""
    global _CACHE
    target = Path(path) if path else DATA
    tmp = target.with_suffix(target.suffix + '.tmp')
    body = '\n'.join((json.dumps(r, ensure_ascii=False) for r in rows))
    tmp.write_text(body + '\n', encoding='utf-8')
    tmp.replace(target)
    if path is None:
        _CACHE = None
    return target

def load(path: Optional[Path]=None) -> List[Dict[str, Any]]:
    global _CACHE
    if path is None and _CACHE is not None:
        return _CACHE
    p = Path(path) if path else DATA
    rows: List[Dict[str, Any]] = []
    if p.exists():
        for line in p.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    if path is None:
        _CACHE = rows
    return rows

def for_platform(pid: str) -> List[Dict[str, Any]]:
    """这个平台的用户经验，按样本量排序。"""
    from core.platforms import BY_ID
    if pid not in BY_ID:
        for (k, v) in BY_ID.items():
            if pid == v.get('name') or pid in v.get('aliases', ()):
                pid = k
                break
    rows = [r for r in load() if r['platform'] == pid]
    rows.sort(key=lambda r: -int(r.get('support') or 0))
    return rows

def graded(pid: str) -> Dict[str, List[Dict[str, Any]]]:
    """按证据强度分三档，方案里不能混用：

    rule      人工提炼、有出处、可当依据
    verbatim  多篇文章里逐字复现，等于用户自己反复确认
    topic     很多篇都在谈这个主题——只说明它是关键变量，不说明某种做法有效
    """
    rows = for_platform(pid)
    out = {'rule': [], 'verbatim': [], 'topic': []}
    for r in rows:
        kind = r.get('kind') or ('verbatim' if int(r.get('support') or 0) >= 2 else 'topic')
        out.setdefault(kind, []).append(r)
    return out

def coverage() -> Dict[str, int]:
    out: Dict[str, int] = {}
    for r in load():
        out[r['platform']] = out.get(r['platform'], 0) + 1
    return dict(sorted(out.items(), key=lambda x: -x[1]))
