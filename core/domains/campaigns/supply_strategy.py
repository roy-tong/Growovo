"""供给发现的搜索策略：搜索词从产品事实里来，不写死在挖掘代码里。

2026-11-30 复审 G-01：`supply_mine` 里的 GitHub topics、X 查询串和「相关性特征」
都是 Verovo 的 AI 成本场景手写常量。产品一换领域（摄影软件、3D 打印、开源数据库），
挖掘器仍然只会在 AI 账单话题里找机会，等于把发现能力锁死在一个领域。

现在分两层：

  * **策略**（本模块）：`data/policies/supply-strategy.json` 声明默认用哪个 preset。
    preset 可以 `derive`（从 `data/family-facts.json` 的产品关键词派生搜索词），
    也可以显式给一串搜索词（例如 `verovo-ai-cost`，那是 Verovo 自己的领域）。
  * **执行**（`supply_mine`）：只拿策略里的词去搜，不再自带领域常量。

派生规则只看「词有多具体」，不看领域语义：多词短语优先（`"token accounting"`
比 `finops` 更能定位到具体问题），通用词（product / tool / open source）丢弃。
相关性门槛同样由策略给：命中任一 on-topic 特征才算候选，命中噪音词时要求再命中
一个求助/成本类信号词——否则 X 上搜 "token" 会整屏都是币圈。

读不到策略文件就回落到「从产品事实派生」，并通过 `load` 字段留痕；静默降级会让
定时任务在错误的搜索词下正常跑完，这比直接报错更难发现。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

POLICY_RELATIVE_PATH = Path("policies") / "supply-strategy.json"
DEFAULT_PRESET = "product-facts"

#: 平台噪音，与领域无关：X 上代币/币圈帖会命中任何含 token、agent 的搜索词。
NOISE_MARKERS = (
    "stablecoin", "blockchain", "defi", "nft", "memecoin", "presale", "staking",
    "onchain", "on-chain", "crypto", "web3", "tokenomics", "whitepaper",
    "token utility", "airdrop",
)

#: 噪音词与领域词同现时的翻盘词：真的在谈成本或故障才留着。
#: 这里只放强信号——"need"、"help"、"fee" 这类太泛，币圈软文里也有。
KEEP_WORDS = (
    "cost", "bill", "invoice", "spend", "pricing", "budget",
    "error", "bug", "fail", "slow", "crash",
)

#: 这些词放不进搜索串：搜回来的是整个品类，不是具体问题。
GENERIC_TERMS = {
    "product", "products", "tool", "tools", "app", "apps", "software", "platform",
    "service", "services", "startup", "saas", "solution", "feature", "features",
    "open source", "opensource", "devtool", "devtools", "developer", "developers",
    "indie hacker", "build in public", "community", "growth", "marketing",
    "ai", "agent", "agents",
}

GH_TOPIC_LIMIT = 12
X_QUERY_LIMIT = 10
MARKER_LIMIT = 60

#: 搜索串的上限：整句假设（icp 里的长句）当查询词啥也搜不到，只能截短或丢掉。
MAX_TERM_WORDS = 4
MAX_TERM_CHARS = 40
MAX_CJK_TERM_CHARS = 12
_PUNCT = "。，、；：！？,;:!?/\\|()（）"

#: 拆词时丢掉的连接词：它们出现在任何话题里，当相关性特征等于没有门槛。
_FILLER_WORDS = {"based", "using", "with", "without", "between", "before",
                 "after", "under", "above", "their", "there", "which", "while",
                 "other", "every", "should", "would", "could"}

_CACHE: Dict[tuple, Dict[str, Any]] = {}


class StrategyError(RuntimeError):
    pass


def policy_path(data_dir=None) -> Path:
    if data_dir is None:
        data_dir = Path(__file__).resolve().parents[3] / "data"
    return Path(data_dir) / POLICY_RELATIVE_PATH


def facts_path(data_dir=None) -> Path:
    if data_dir is None:
        data_dir = Path(__file__).resolve().parents[3] / "data"
    return Path(data_dir) / "family-facts.json"


def _stamp(path: Path) -> tuple:
    try:
        stat = path.stat()
    except OSError:
        return ("missing",)
    return (stat.st_mtime_ns, stat.st_size)


def packaged_data_dir() -> Path:
    """仓库自带的那份 data/：工作区没有策略文件时回落到它，而不是回落到「没有词」。"""
    return Path(__file__).resolve().parents[3] / "data"


def load_policy(data_dir=None) -> Dict[str, Any]:
    """读策略文件；工作区缺失时回落到仓库自带策略，并在 `load` 里说明来源。"""
    path = policy_path(data_dir)
    status, error = "ok", ""
    if not path.is_file() and path != policy_path(packaged_data_dir()):
        packaged = policy_path(packaged_data_dir())
        if not packaged.is_file():
            packaged = Path(__file__).resolve().parents[2] / "supply_strategy_data.json"
        if packaged.is_file():
            path = packaged
            status = "fallback_packaged"
            error = "工作区没有 policies/supply-strategy.json，使用随包策略"
    stamp = _stamp(path)
    key = ("policy", str(path), stamp, status)
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    payload: Dict[str, Any] = {}
    if not path.is_file():
        status = "missing"
        error = "policies/supply-strategy.json 不存在，搜索词从产品事实派生"
    else:
        try:
            got = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            status, error = "invalid", str(exc)
        else:
            if isinstance(got, dict):
                payload = got
            else:
                status, error = "invalid", "顶层不是 JSON 对象"
    out = {
        "version": int(payload.get("version") or 1),
        "default": str(payload.get("default") or DEFAULT_PRESET),
        "noise_markers": list(payload.get("noise_markers") or NOISE_MARKERS),
        "keep_words": list(payload.get("keep_words") or KEEP_WORDS),
        "presets": dict(payload.get("presets") or {}),
        "load": {"status": status, "path": str(path), "error": error},
    }
    if not out["presets"]:
        out["presets"] = {DEFAULT_PRESET: {"derive": "family-facts"}}
    if len(_CACHE) > 32:
        _CACHE.clear()
    _CACHE[key] = out
    return out


def load_facts(data_dir=None) -> Dict[str, Any]:
    path = facts_path(data_dir)
    if not path.is_file():
        return {}
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _clean(word: Any) -> str:
    text = re.sub(r"\s+", " ", str(word or "")).strip().strip('"').lower()
    return text


def _usable(term: str) -> bool:
    """能不能当搜索词：整句、带标点的长句、只有泛词的短语都不行。"""
    if not term or term in GENERIC_TERMS:
        return False
    if any(ch in term for ch in _PUNCT):
        return False
    words = term.split(" ")
    if len(words) > MAX_TERM_WORDS or len(term) > MAX_TERM_CHARS:
        return False
    if len(words) == 1 and len(term) < 4:
        return False
    if re.search(r"[一-鿿]", term) and len(term) > MAX_CJK_TERM_CHARS:
        return False
    return True


def _ranked_terms(raw: Iterable[Any]) -> List[str]:
    """按「具体程度」排序：多词短语在前，通用词直接丢。"""
    seen = set()
    scored = []
    for index, item in enumerate(raw):
        term = _clean(item)
        if term in seen or not _usable(term):
            continue
        seen.add(term)
        words = term.split(" ")
        score = 4 if len(words) >= 2 else 0
        score += min(3, len(words))
        scored.append((-score, index, term))
    return [term for _score, _index, term in sorted(scored)]


def _keywords_from_facts(facts: Dict[str, Any]) -> List[str]:
    """只取「产品自己声明的词」：关键词、人群标签、产品名分词。

    不取 icp 假设句（整句当搜索词搜不回东西）也不取 value_events（那是结果指标，
    比如「回复被作者回应」，不是任何人会在 issue 里写的词）。
    """
    product = facts.get("product") or {}
    raw: List[str] = [str(k) for k in product.get("keywords") or []]
    for row in facts.get("icp") or []:
        raw.extend(str(t) for t in row.get("tags") or [])
    raw.extend(re.split(r"[^0-9A-Za-z一-鿿]+", str(product.get("name") or "")))
    return raw


def derive(facts: Dict[str, Any], product_name: str = "") -> Dict[str, Any]:
    """从产品事实派生搜索词与相关性特征；不引入任何领域常量。"""
    terms = _ranked_terms(_keywords_from_facts(facts))
    if not terms:
        raise StrategyError("family-facts 里没有可用的产品关键词，无法派生搜索词")
    topics = ['"%s"' % term for term in terms[:GH_TOPIC_LIMIT]]
    queries = ['"%s" lang:en' % term for term in terms[:X_QUERY_LIMIT]]
    markers: List[str] = []
    for term in terms:
        if term not in markers:
            markers.append(term)
        if " " in term:
            # 「token accounting」的帖子也可能只提 accounting 或 token spend；
            # 但拆出来的词要够具体——"based"、"growth"、"agent" 这种会把整屏都放进来。
            for word in term.split(" "):
                if len(word) < 5 or word in GENERIC_TERMS or word in _FILLER_WORDS:
                    continue
                if word not in markers:
                    markers.append(word)
    if product_name:
        for word in re.split(r"[^0-9a-zA-Z一-鿿]+", product_name.lower()):
            if len(word) >= 4 and word not in markers:
                markers.append(word)
    return {"gh_topics": topics, "x_queries": queries,
            "on_topic_markers": markers[:MARKER_LIMIT], "off_topic_markers": []}


def _profile_strategy(profile):
    supply = profile.get("supply") or {}
    if supply.get("gh_topics") or supply.get("x_queries"):
        return {
            "gh_topics": [str(item) for item in supply.get("gh_topics") or []],
            "x_queries": [str(item) for item in supply.get("x_queries") or []],
            "on_topic_markers": [item.lower() for item in
                                 (supply.get("gh_topics") or []) + (supply.get("x_queries") or [])],
            "off_topic_markers": [],
        }, "profile:explicit"
    keywords = list(profile.get("keywords") or [])
    if not keywords:
        return None, ""
    from core import product_profile
    audience = profile.get("audience") or {}
    facts = {
        "product": {"name": profile.get("name") or "",
                    "what": profile.get("what") or "",
                    "keywords": keywords},
        "icp": [{"hypothesis": audience.get("trigger") or ""}] if audience.get("trigger") else [],
    }
    body = derive(facts, str(profile.get("name") or ""))
    return body, "profile:derive"


def resolve(data_dir=None, name: Optional[str] = None,
            facts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """取一份可执行策略：工作区产品档案 → preset 名 → 搜索词与相关性门槛。"""
    policy = load_policy(data_dir)
    profile = None
    if not name:
        try:
            from core import product_profile
            profile = product_profile.load(data_dir)
        except Exception:
            profile = None
    profile_body, profile_source = (None, "")
    if profile and not name:
        if (profile.get("supply") or {}).get("preset"):
            name = (profile.get("supply") or {})["preset"]
        else:
            profile_body, profile_source = _profile_strategy(profile)
            if profile_body:
                name = "__product_profile__"
    preset_name = str(name or policy["default"])
    presets = policy["presets"]
    if preset_name == "__product_profile__" and profile_body:
        preset = {"why": "从工作区产品档案派生搜索词"}
        body = profile_body
        source = profile_source
    else:
        if preset_name not in presets:
            raise StrategyError("未知搜索策略：%s（可选 %s）"
                                % (preset_name, "、".join(sorted(presets))))
        preset = presets[preset_name] or {}
        body = None
        source = ""
    if body is None:
        if preset.get("derive"):
            facts = facts if facts is not None else load_facts(data_dir)
            body = derive(facts, str((facts.get("product") or {}).get("name") or ""))
            source = "derive:%s" % preset["derive"]
        else:
            body = {
                "gh_topics": [str(item) for item in preset.get("gh_topics") or []],
                "x_queries": [str(item) for item in preset.get("x_queries") or []],
                "on_topic_markers": [str(item).lower() for item in
                                     preset.get("on_topic_markers") or []],
                "off_topic_markers": [str(item).lower() for item in
                                      preset.get("off_topic_markers") or []],
            }
            source = "preset"
    if not body["gh_topics"] and not body["x_queries"]:
        raise StrategyError("搜索策略 %s 没有给任何搜索词" % preset_name)
    return {
        "name": preset_name,
        "source": source,
        "profile": ({"id": profile.get("id"), "mode": "profile"} if profile else None),
        "why": str(preset.get("why") or ""),
        "gh_topics": body["gh_topics"],
        "x_queries": body["x_queries"],
        "on_topic_markers": body["on_topic_markers"],
        "off_topic_markers": body["off_topic_markers"],
        "noise_markers": list(policy["noise_markers"]),
        "keep_words": list(policy["keep_words"]),
        "load": dict(policy["load"]),
    }


def on_topic(text: str, strategy: Dict[str, Any]) -> bool:
    """X 抽回的正文是否真的在谈这份策略关心的问题。"""
    low = str(text or "").lower()
    if not low:
        return False
    markers = strategy.get("on_topic_markers") or []
    if markers and not any(marker in low for marker in markers):
        return False
    noise = list(strategy.get("off_topic_markers") or []) + \
        list(strategy.get("noise_markers") or [])
    if any(marker in low for marker in noise):
        keep = strategy.get("keep_words") or []
        return any(word in low for word in keep)
    return True
