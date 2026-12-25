from __future__ import annotations
import json
import sysconfig
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from dataclasses import MISSING as _LAZY_DEFAULT

def _first(data: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, ''):
            return data[key]
    return None

def normalize_knowledge_type(value: Any) -> str:
    """Return the canonical track name, or an empty string for unknown types."""
    key = str(value or '').strip().lower()
    return KNOWLEDGE_ALIASES.get(key, key if key in KNOWLEDGE_TYPES else '')

def canonicalize_url(value: Any) -> str:
    """Validate an HTTP(S) canonical URL without following it or reading credentials."""
    raw = str(value or '').strip()
    if not raw or any((ch.isspace() for ch in raw)):
        return ''
    try:
        u = urlsplit(raw)
        if u.scheme.lower() not in ('http', 'https') or not u.hostname:
            return ''
        if u.username is not None or u.password is not None:
            return ''
        host = (u.hostname or '').lower()
        if u.port:
            host = f'{host}:{u.port}'
        query = urlencode([(k, v) for (k, v) in parse_qsl(u.query, keep_blank_values=True) if k.lower() not in _TRACKING_PARAMS])
        path = u.path or '/'
        return urlunsplit((u.scheme.lower(), host, path, query, ''))
    except (TypeError, ValueError):
        return ''

def _rights_review(row: Dict[str, Any], today: date) -> Dict[str, Any]:
    """权利布尔值只是旧自报；正式资格需要依据、确认人、时间和审查记录。"""
    value = row.get('rights', row.get('rights_status'))
    detail = value if isinstance(value, dict) else {}
    status = _first(detail, 'status', 'license') if detail else value
    if not status:
        status = row.get('rights_status')
    status = str(status or '').strip().lower().replace('-', '_')
    basis = str(_first(detail, 'basis', 'rights_basis') or row.get('rights_basis') or status).strip()
    confirmed_by = str(_first(detail, 'confirmed_by', 'reviewer') or row.get('rights_confirmed_by') or '').strip()
    confirmed_at = _first(detail, 'confirmed_at', 'reviewed_at') or row.get('rights_confirmed_at')
    evidence_ref = str(_first(detail, 'evidence_ref', 'record_ref', 'review_ref') or row.get('rights_evidence_ref') or '').strip()
    issues: List[str] = []
    if status not in RIGHTS_CLEARED or not basis:
        issues.append('没有明确可用的权利依据')
    if not confirmed_by:
        issues.append('权利依据缺少确认人 rights_confirmed_by')
    confirmed_date = _as_date(confirmed_at)
    if not confirmed_at or confirmed_date is None:
        issues.append('权利依据缺少有效确认时间 rights_confirmed_at')
    elif confirmed_date > today:
        issues.append('权利确认时间在未来')
    if not evidence_ref:
        issues.append('权利依据缺少可追溯记录 rights_evidence_ref')
    grade = 'traceable_review' if not issues else 'internal_self_report' if status in RIGHTS_CLEARED else 'unreviewed'
    return {'ok': not issues, 'grade': grade, 'status': status or 'unknown', 'basis': basis, 'confirmed_by': confirmed_by, 'confirmed_at': confirmed_at, 'evidence_ref': evidence_ref, 'issues': issues, 'legacy_flag_ignored': row.get('rights_cleared') is True}

def _rights_ok(row: Dict[str, Any]) -> bool:
    return _rights_review(row, date.today())['ok']

def _relevance_score(row: Dict[str, Any]) -> float:
    value = row.get('relevance', row.get('relevant'))
    if isinstance(value, dict):
        value = value.get('score', value.get('status'))
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value) if 0 <= float(value) <= 1 else 0.0
    labels = {'high': 1.0, 'relevant': 1.0, 'related': 1.0, 'platform_match': 1.0, 'medium': 0.5, 'partial': 0.5, 'low': 0.25, 'irrelevant': 0.0, 'unrelated': 0.0, 'unreviewed': 0.0}
    return labels.get(str(value or '').strip().lower(), 0.0)

def _domain(value: Any) -> str:
    raw = str(value or '').strip().lower()
    if not raw:
        return ''
    if '://' in raw:
        return str(urlsplit(raw).hostname or '').rstrip('.')
    return raw.split('/', 1)[0].split(':', 1)[0].rstrip('.')

def _evidence_domains(row: Dict[str, Any], canonical: str) -> List[str]:
    values = [canonical] + _independent_sources(row, canonical)
    return sorted({domain for domain in (_domain(value) for value in values) if domain})

def _human_review(row: Dict[str, Any], today: date, canonical: str) -> Dict[str, Any]:
    raw_records: List[Dict[str, Any]] = []
    for value in (row.get('human_review'), row.get('review_record')):
        if isinstance(value, dict):
            raw_records.append(value)
    records = row.get('review_records')
    if isinstance(records, (list, tuple)):
        raw_records.extend((value for value in records if isinstance(value, dict)))
    expected_domains = _evidence_domains(row, canonical)
    assessments: List[Dict[str, Any]] = []
    for (index, review) in enumerate(raw_records, 1):
        reviewer = str(review.get('reviewer') or review.get('confirmed_by') or '').strip()
        reviewed_at = review.get('reviewed_at') or review.get('confirmed_at')
        record_ref = str(review.get('record_ref') or review.get('review_ref') or review.get('evidence_ref') or '').strip()
        review_type = str(review.get('review_type') or review.get('kind') or 'traceable').strip().lower()
        domains = sorted({domain for domain in (_domain(value) for value in review.get('source_domains') or row.get('source_domains') or []) if domain})
        issues: List[str] = []
        if str(review.get('status') or '').strip().lower() not in ('approved', 'reviewed', 'passed'):
            issues.append('复核记录 status 不是 approved/reviewed/passed')
        if not reviewer:
            issues.append('复核记录缺少 reviewer')
        reviewed_date = _as_date(reviewed_at)
        if not reviewed_at or reviewed_date is None:
            issues.append('复核记录缺少有效 reviewed_at')
        elif reviewed_date > today:
            issues.append('复核时间在未来')
        if not record_ref:
            issues.append('复核记录缺少 record_ref')
        if not domains:
            issues.append('复核记录缺少 source_domains')
        missing_domains = [domain for domain in expected_domains if domain not in domains]
        if missing_domains:
            issues.append('复核记录未覆盖来源域: ' + ', '.join(missing_domains))
        if review_type in ('self_report', 'internal_self_report', 'internal'):
            issues.append('内部自报不是可追溯审查')
        assessments.append({'id': str(review.get('id') or f'review-{index}'), 'reviewer': reviewer, 'reviewed_at': reviewed_at, 'record_ref': record_ref, 'source_domains': domains, 'issues': issues, 'traceable': not issues})
    if row.get('human_reviewed') is False:
        for assessment in assessments:
            assessment['traceable'] = False
            assessment['issues'] = list(dict.fromkeys(assessment['issues'] + ['human_reviewed=false 与复核记录冲突']))
    traceable = [item for item in assessments if item['traceable']]
    internal = [item for item in assessments if str(item.get('reviewer') or '').strip() and item.get('reviewed_at')]
    if traceable:
        grade = 'traceable_review'
    elif internal:
        grade = 'internal_self_report'
    else:
        grade = 'unreviewed'
    issues: List[str] = []
    if not assessments:
        issues.append('只有 human_reviewed 布尔值或没有复核记录；需要署名、时间、record_ref 和来源域')
    elif not traceable:
        best = sorted(assessments, key=lambda item: len(item['issues']))[0]
        issues.extend(best['issues'] or ['复核记录不可追溯'])
    return {'grade': grade, 'records': assessments, 'issues': issues, 'source_domains': expected_domains, 'legacy_flag_ignored': row.get('human_reviewed') is True}

def _human_reviewed(row: Dict[str, Any]) -> bool:
    canonical = canonicalize_url(row.get('canonical_url'))
    return _human_review(row, date.today(), canonical)['grade'] == 'traceable_review'

def _asr_used(row: Dict[str, Any]) -> bool:
    value = row.get('asr', row.get('is_asr', False))
    if isinstance(value, dict):
        value = value.get('used', value.get('enabled', False))
    return value is True or str(value).strip().lower() in ('1', 'true', 'yes')

def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        if re.fullmatch('\\d{10}(?:\\.\\d+)?', text):
            return datetime.fromtimestamp(float(text), tz=timezone.utc).date()
        if text.endswith('Z'):
            text = text[:-1] + '+00:00'
        return datetime.fromisoformat(text).date() if 'T' in text or ' ' in text else date.fromisoformat(text[:10])
    except (TypeError, ValueError, OSError, OverflowError):
        return None

def _source_key(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get('canonical_url') or value.get('url') or value.get('source_id') or value.get('id') or ''
    return canonicalize_url(value) or str(value or '').strip()

def _independent_sources(row: Dict[str, Any], canonical: str) -> List[str]:
    raw = row.get('independent_sources')
    kind = normalize_knowledge_type(row.get('knowledge_type'))
    if raw is None and kind in (OFFICIAL_RULE, SINGLE_EXPERT):
        raw = [canonical]
    if raw is None and kind == MULTI_SOURCE_PRACTICE:
        raw = row.get('sources')
    if not isinstance(raw, (list, tuple, set)):
        return []
    return sorted({key for key in (_source_key(x) for x in raw) if key})

def _support(row: Dict[str, Any]) -> int:
    try:
        value = int(row.get('support', 1))
        return value if value >= 0 else 0
    except (TypeError, ValueError):
        return 0

def _official(row: Dict[str, Any]) -> bool:
    if row.get('official') is True or row.get('official_authority'):
        return True
    if str(row.get('source_type', '')).lower() in ('official', 'platform_official'):
        return True
    authority = row.get('authority')
    return isinstance(authority, dict) and authority.get('official') is True and bool(authority.get('name'))

def _verified_author_and_scenario(row: Dict[str, Any]) -> bool:
    (author, scenario) = (row.get('author'), row.get('scenario'))
    author_ok = bool(str(author or '').strip()) and row.get('author_verified') is True
    scenario_ok = bool(str(scenario or '').strip()) and row.get('scenario_verified') is True
    if isinstance(author, dict):
        author_ok = author.get('verified') is True and bool(author.get('name') or author.get('profile_url') or author.get('id'))
    if isinstance(scenario, dict):
        scenario_ok = scenario.get('verified') is True and bool(scenario.get('description') or scenario.get('context'))
    return author_ok and scenario_ok

def _independently_reproduced(row: Dict[str, Any]) -> bool:
    value = row.get('independent_reproductions', row.get('reproductions'))
    if value is None:
        value = row.get('independent_reproduced')
    if value is True:
        return True
    if isinstance(value, int) and (not isinstance(value, bool)):
        return value >= 1
    if isinstance(value, (list, tuple, set)):
        return len({_source_key(x) for x in value if _source_key(x)}) >= 1
    sources = row.get('independent_sources') or []
    return isinstance(sources, (list, tuple)) and sum((isinstance(x, dict) and x.get('reproduced') is True for x in sources)) >= 2

def _sample_size(row: Dict[str, Any]) -> int:
    value = row.get('sample', row.get('sample_size'))
    if isinstance(value, dict):
        value = value.get('count', value.get('n'))
    try:
        return int(value) if not isinstance(value, bool) and int(value) > 0 else 0
    except (TypeError, ValueError):
        return 0

def _cost_present(row: Dict[str, Any]) -> bool:
    value = row.get('cost')
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return value >= 0
    if isinstance(value, dict):
        amount = value.get('amount', value.get('value'))
        try:
            return amount is not None and float(amount) >= 0
        except (TypeError, ValueError):
            return False
    return False

def _ingest_review(row: Dict[str, Any], today: date) -> Dict[str, Any]:
    """机器可核的采集记录：不冒充人工复核，只证明来源数量与采集时间。

    这是 2026-11-17 为旧语料补的轨道。它证明的是「这条结论至少有两篇独立
    来源、采集日期可查」，不是「有人逐条读过并认可」。
    """
    ingest = row.get('ingest')
    issues: List[str] = []
    if not isinstance(ingest, dict) or not str(ingest.get('pipeline') or '').strip():
        issues.append('缺少采集记录 ingest.pipeline')
    at = (_as_date(ingest.get('at')) if isinstance(ingest, dict) else None) or _as_date(row.get('collected_at')) or _as_date(row.get('observed_at'))
    if at is None:
        issues.append('采集记录缺少有效日期')
    elif at > today:
        issues.append('采集日期在未来')
    sources = _independent_sources(row, canonicalize_url(row.get('canonical_url')))
    if len(sources) < MIN_SUPPORT:
        issues.append(f'多源实践至少需要 {MIN_SUPPORT} 篇独立来源')
    return {'grade': 'ingest_verified' if not issues else 'unreviewed', 'issues': issues, 'at': at.isoformat() if at else None, 'pipeline': (ingest or {}).get('pipeline') if isinstance(ingest, dict) else None}
