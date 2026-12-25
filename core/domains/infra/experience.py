#!/usr/bin/env python3
"""用户经验库：别人真跑过之后写下来的东西，带出处与样本量。

为什么单独一层：平台官方规则只告诉你「不能做什么」，用户经验才告诉你
「怎么做才有用」——限流看哪个指标、标题粘到搜索框验证、删笔记会掉权重……
这些在官方文档里永远找不到。

使用纪律：
  support 只数独立来源，不等于资格，也不等于独立复现。
  support =1 只能生成实验；官方规则与自有实测也不能被改写为普遍规律。
  旧 kind 仅用于展示，进入策略必须按 knowledge_type 通过 eligible()。
"""
from __future__ import annotations

import json
import sysconfig
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DATA = Path(__file__).resolve().parents[3] / "docs" / "playbooks" / "经验库" / "experience.jsonl"
if not DATA.is_file():
    DATA = Path(sysconfig.get_path("data")) / "share" / "growovo" / "experience.jsonl"
CORPUS = DATA.parent / "corpus"

# 用户经验会过时：平台规则和玩法两三个月就变一轮。
# 所以每条经验必须带发布时间，超过窗口的自动标记为「待刷新」。
FRESH_DAYS = 60
MIN_SUPPORT = 2     # 少于两篇独立提到的，只能算线索
_CACHE: Optional[List[Dict[str, Any]]] = None


# ---------------------------------------------------------------- 经验资格
#
# ``kind`` 是旧库的人工提炼/逐字复现/话题展示分类，不能代表证据资格。
# 新写入策略的记录必须显式带 knowledge_type，并通过下面的逐轨校验。
OFFICIAL_RULE = "official_rule"
REPRODUCIBLE_METHOD = "reproducible_method"
SINGLE_EXPERT = "single_expert_experience"
SHORT_TERM_TACTIC = "short_term_tactic"
FIRST_PARTY_TEST = "own_test"
OWN_TEST = FIRST_PARTY_TEST

# 2026-11-17 新增：旧语料里大量「多篇独立来源说了同一件事」的记录既不是
# 官方规则，也没有人逐条复现过。以前它们卡在「没有 knowledge_type」，
# 现在给它们一个明确的、低一档的轨道：
#   multi_source_practice  多源实践：≥2 篇独立来源 + 采集日期 + 权利依据；
#                          可用于内容工艺与实验，不能当平台许可，也不普遍化。
#   unverified_lead        单源线索：明确标成线索，永远不作为规则使用。
MULTI_SOURCE_PRACTICE = "multi_source_practice"
UNVERIFIED_LEAD = "unverified_lead"
KNOWLEDGE_TYPES = (
    OFFICIAL_RULE, REPRODUCIBLE_METHOD, SINGLE_EXPERT,
    SHORT_TERM_TACTIC, FIRST_PARTY_TEST,
    MULTI_SOURCE_PRACTICE, UNVERIFIED_LEAD,
)
KNOWLEDGE_ALIASES = {
    "official": OFFICIAL_RULE,
    "official-rule": OFFICIAL_RULE,
    "官方规则": OFFICIAL_RULE,
    "reproducible": REPRODUCIBLE_METHOD,
    "reproducible-method": REPRODUCIBLE_METHOD,
    "可复现方法": REPRODUCIBLE_METHOD,
    "single_expert": SINGLE_EXPERT,
    "expert_experience": SINGLE_EXPERT,
    "单篇资深经验": SINGLE_EXPERT,
    "short_term": SHORT_TERM_TACTIC,
    "tactic": SHORT_TERM_TACTIC,
    "短期技巧": SHORT_TERM_TACTIC,
    "first_party_test": FIRST_PARTY_TEST,
    "first-party": FIRST_PARTY_TEST,
    "自有实测": FIRST_PARTY_TEST,
    "multi_source": MULTI_SOURCE_PRACTICE,
    "multi-source": MULTI_SOURCE_PRACTICE,
    "synthesized": MULTI_SOURCE_PRACTICE,
    "多源实践": MULTI_SOURCE_PRACTICE,
    "多源印证": MULTI_SOURCE_PRACTICE,
    "lead": UNVERIFIED_LEAD,
    "single_source": UNVERIFIED_LEAD,
    "单源线索": UNVERIFIED_LEAD,
}
# 不同知识不能使用同一个 60 天窗口。尤其短期技巧必须更快衰减。
TRACK_FRESH_DAYS = {
    OFFICIAL_RULE: 365,
    REPRODUCIBLE_METHOD: 180,
    SINGLE_EXPERT: 180,
    SHORT_TERM_TACTIC: 14,
    FIRST_PARTY_TEST: 90,
    MULTI_SOURCE_PRACTICE: 120,
    UNVERIFIED_LEAD: 60,
}
RIGHTS_CLEARED = {
    "owned", "licensed", "permission_granted", "permitted", "cleared",
    "public_domain", "fair_use", "official", "official_terms",
    "cc0", "cc_by", "cc_by_sa",
}
CURRENT_STATES = {"current", "effective", "active", "in_effect", "valid"}
INACTIVE_STATES = {"expired", "stale", "retracted", "superseded", "invalid", "archived"}
_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "gclid", "fbclid"}


# ---------------------------------------------------------------- 新鲜度与维护

import types as _types
import importlib as _importlib
from dataclasses import MISSING as _LAZY_DEFAULT
_part_0 = _importlib.import_module('core.domains.infra.experience_parts.part_1')
_part_1 = _importlib.import_module('core.domains.infra.experience_parts.part_2')
_part_2 = _importlib.import_module('core.domains.infra.experience_parts.part_3')
def _bind_local(value,g):
    if not isinstance(value,_types.FunctionType): return value
    fn=_types.FunctionType(value.__code__,g,value.__name__,value.__defaults__,value.__closure__)
    fn.__kwdefaults__=value.__kwdefaults__;fn.__annotations__=dict(getattr(value,'__annotations__',{}));fn.__dict__.update(getattr(value,'__dict__',{}))
    return fn
_g=globals()
for _n in ['_first', 'normalize_knowledge_type', 'canonicalize_url', '_rights_review', '_rights_ok', '_relevance_score', '_domain', '_evidence_domains', '_human_review', '_human_reviewed', '_asr_used', '_as_date', '_source_key', '_independent_sources', '_support', '_official', '_verified_author_and_scenario', '_independently_reproduced', '_sample_size', '_cost_present', '_ingest_review']:
    _v=getattr(_part_0,_n,None)
    if _v is not None:
        _v=_bind_local(_v,_g);setattr(_part_0,_n,_v);_g[_n]=_v
for _n in ['assess_eligibility', 'is_eligible', 'eligible', 'adopt_rows', 'save_rows', 'load', 'for_platform', 'graded', 'coverage']:
    _v=getattr(_part_1,_n,None)
    if _v is not None:
        _v=_bind_local(_v,_g);setattr(_part_1,_n,_v);_g[_n]=_v
for _n in ['render', 'as_prompt_lines', '_age_days', 'freshness', 'stale', 'maintenance_plan']:
    _v=getattr(_part_2,_n,None)
    if _v is not None:
        _v=_bind_local(_v,_g);setattr(_part_2,_n,_v);_g[_n]=_v
del _n, _v
