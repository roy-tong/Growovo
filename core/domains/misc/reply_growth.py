"""跨平台回复增长策略：选帖、草稿、主页承接与分层读数。

本模块只评估候选，不发送平台内容，也不把结构检查通过写成语义、增长或平台许可。
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

REVIEW_SCHEMA = "growovo.reply-growth-review/1"
EXECUTION_MODES = {"manual_only", "existing_authorized_path", "official_bot_only"}
URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
FOLLOW_BAIT_RE = re.compile(
    r"关注\s*我|求\s*关注|互\s*粉|follow\s+me|check\s+(?:out\s+)?my\s+profile|"
    r"visit\s+my\s+profile|check\s+my\s+page", re.IGNORECASE)
CONTACT_RE = re.compile(
    r"微信|wechat|v信|vx|手机号|电话|邮箱|email|二维码|qq|https?://|www\.",
    re.IGNORECASE)
SELF_LINK_RE = re.compile(r"我写的|我的项目|我们的项目|my\s+(?:project|repo)|our\s+(?:project|repo)",
                          re.IGNORECASE)
GENERIC_PRAISE = {
    "great post", "nice post", "so true", "thanks for sharing", "great points",
    "好文", "写得好", "写得不错", "支持", "同感", "说得好", "有用",
}
ALIASES = {"hn": "hackernews", "xhs": "xiaohongshu"}


def _canonical_path() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "policies" / "reply-growth.json"


def _packaged_path() -> Path:
    return Path(__file__).resolve().parents[2] / "reply_growth_data.json"


def load_registry(path: Optional[str] = None) -> Dict[str, Any]:
    selected = Path(path) if path else _canonical_path()
    if not selected.is_file() and not path:
        selected = _packaged_path()
    payload = json.loads(selected.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("platforms"), dict):
        raise ValueError("reply-growth 注册表必须包含 platforms 对象")
    return payload


def platform_spec(platform: str, registry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    name = ALIASES.get(str(platform or "").lower(), str(platform or "").lower())
    platforms = (registry or load_registry())["platforms"]
    if name not in platforms:
        raise ValueError("未知回复平台：%s（可选 %s）" % (platform, "、".join(sorted(platforms))))
    return dict(platforms[name], id=name)


def strategy_options(channels):
    registry = load_registry()
    result = {}
    for channel in channels:
        name = ALIASES.get(channel, channel)
        spec = registry["platforms"].get(name)
        if spec:
            result[name] = {
                "target_strategies": spec["target_strategies"], "reply_patterns": spec["reply_patterns"],
                "profile": spec["profile_required"], "metrics": spec["metrics"],
                "review_mode": spec["execution"], "send_authorized": False,
                "stop_conditions": spec["stop_conditions"], "source_refs": spec["source_refs"],
            }
    return result


def lint_registry(registry: Optional[Dict[str, Any]] = None) -> List[str]:
    registry = registry or load_registry()
    errors: List[str] = []
    required_facts = registry.get("required_target_facts") or []
    weights = registry.get("target_weights") or {}
    if set(required_facts) != set(weights):
        errors.append("required_target_facts 与 target_weights 不一致")
    pattern_ids: List[str] = []
    for name, spec in (registry.get("platforms") or {}).items():
        for field in ("name", "execution", "target_strategies", "reply_patterns",
                      "profile_required", "metrics", "stop_conditions", "source_refs"):
            if not spec.get(field):
                errors.append("%s 缺少 %s" % (name, field))
        if spec.get("execution") not in EXECUTION_MODES:
            errors.append("%s execution 无效" % name)
        if len(spec.get("target_strategies") or []) < 4:
            errors.append("%s 至少需要四种选帖策略" % name)
        if len(spec.get("reply_patterns") or []) < 6:
            errors.append("%s 至少需要六种回复结构" % name)
        pattern_ids.extend(str(row.get("id") or "") for row in spec.get("reply_patterns") or [])
        types = [str(row.get("type") or "") for row in spec.get("reply_patterns") or []]
        if len(types) != len(set(types)) or any(not value for value in types):
            errors.append("%s 回复 type 缺失或重复" % name)
        if not any(ref.get("kind") == "official" and ref.get("url")
                   for ref in spec.get("source_refs") or []):
            errors.append("%s 缺少官方来源" % name)
    if len(pattern_ids) != len(set(pattern_ids)):
        errors.append("回复 pattern id 必须全局唯一")
    return errors


def _present(value: Any) -> bool:
    return value is not None and value != "" and value != [] and value != {}


def _norm_body(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def _number(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def assess_target(candidate: Dict[str, Any], registry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    registry = registry or load_registry()
    spec = platform_spec(str(candidate.get("platform") or ""), registry)
    errors: List[str] = []
    warnings: List[str] = []
    missing: List[str] = []
    positive: List[str] = []
    if not str(candidate.get("url") or "").strip():
        errors.append("target_url_missing")
    for field in ("protected", "do_not_contact", "closed", "already_replied"):
        if candidate.get(field) is True:
            errors.append(field)
    score = 0.0
    for field in registry["required_target_facts"]:
        value = candidate.get(field)
        if not _present(value):
            missing.append(field)
        elif value is not True:
            errors.append("requirement_not_met:" + field)
        else:
            score += float(registry["target_weights"][field])
            positive.append(field)
    age = _number(candidate.get("post_age_minutes"))
    window = _number(spec.get("freshness_minutes"))
    if age is not None and window is not None:
        if age <= window:
            score += 3
            positive.append("freshness_window")
        else:
            warnings.append("freshness_window_passed")
    replies = _number(candidate.get("reply_count"))
    reply_cap = _number(spec.get("low_competition_reply_cap"))
    if replies is not None and reply_cap is not None:
        if replies <= reply_cap:
            score += 2
            positive.append("visible_reply_competition")
        else:
            warnings.append("high_reply_competition")
    if spec["id"] == "github" and candidate.get("reproduction_available") is True:
        score += 5
        positive.append("reproduction_available")
    same_author = int(_number(candidate.get("same_author_actions_today")) or 0)
    author_cap = int(spec.get("same_author_daily_cap") or 0)
    if author_cap and same_author >= author_cap:
        errors.append("same_author_daily_cap")
    if errors:
        status = "REJECTED"
    elif missing:
        status = "NEEDS_REVIEW"
    else:
        status = "ELIGIBLE"
    return {
        "status": status, "platform": spec["id"], "score": min(100, round(score, 2)),
        "missing_inputs": sorted(set(missing)), "errors": sorted(set(errors)),
        "warnings": sorted(set(warnings)), "positive_signals": positive,
        "execution": spec["execution"], "human_review_required": True,
        "send_authorized": False,
        "next_action": "补全缺失观察" if missing else "由人复核后准备回复" if status == "ELIGIBLE" else "跳过该目标",
    }


def review_draft(draft: Dict[str, Any], registry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    registry = registry or load_registry()
    spec = platform_spec(str(draft.get("platform") or ""), registry)
    body = str(draft.get("body") or "").strip()
    source_text = str(draft.get("source_text") or "")
    excerpt = str(draft.get("source_excerpt") or "").strip()
    errors: List[str] = []
    warnings: List[str] = []
    if not str(draft.get("target_url") or "").strip():
        errors.append("target_url_missing")
    if not body:
        errors.append("body_missing")
    if not source_text or not excerpt or excerpt not in source_text:
        errors.append("source_excerpt_mismatch")
    if draft.get("read_full_post") is not True:
        errors.append("full_source_not_read")
    allowed_types = {row["type"] for row in spec["reply_patterns"]}
    if str(draft.get("contribution_type") or "") not in allowed_types:
        errors.append("contribution_type_invalid")
    plain = re.sub(r"[\s!！。.~～]+", "", body).lower()
    generic = {re.sub(r"[\s!！。.~～]+", "", row).lower() for row in GENERIC_PRAISE}
    if plain in generic:
        errors.append("no_information_gain")
    if FOLLOW_BAIT_RE.search(body):
        errors.append("follow_bait")
    normalized = _norm_body(body)
    if normalized and any(normalized == _norm_body(row) for row in draft.get("prior_bodies") or []):
        errors.append("duplicate_body")
    if draft.get("makes_claim") is True and not (draft.get("evidence_refs") or []):
        errors.append("claim_evidence_missing")
    has_link = bool(URL_RE.search(body))
    link_policy = spec.get("link_policy")
    if has_link and link_policy == "warn":
        warnings.append("external_link_default_avoid")
    if link_policy == "block_contacts" and CONTACT_RE.search(body):
        errors.append("external_contact_or_redirection")
    if has_link and link_policy == "context_required":
        if draft.get("link_context_complete") is not True:
            errors.append("link_context_missing")
        if (draft.get("self_link") is True or SELF_LINK_RE.search(body)) \
                and draft.get("self_link_relevant") is not True:
            errors.append("self_link_relevance_missing")
    if spec["id"] == "hackernews" and (
            draft.get("authorship") != "human_original" or draft.get("ai_edited") is True):
        errors.append("human_authorship_required")
    return {
        "status": "FAIL" if errors else "PASS", "platform": spec["id"],
        "errors": sorted(set(errors)), "warnings": sorted(set(warnings)),
        "execution": spec["execution"], "human_review_required": True,
        "send_authorized": False,
        "semantic_review": {
            "relevance": "UNCHECKED", "fact_accuracy": "UNCHECKED",
            "tone": "UNCHECKED", "information_gain": "UNCHECKED",
        },
    }


def audit_profile(profile: Dict[str, Any], registry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    registry = registry or load_registry()
    spec = platform_spec(str(profile.get("platform") or ""), registry)
    missing: List[str] = []
    errors: List[str] = []
    for field in spec["profile_required"]:
        value = profile.get(field)
        if not _present(value):
            missing.append(field)
        elif isinstance(value, bool) and value is not True:
            errors.append(field)
    recent = profile.get("recent_originals") or []
    minimum = int(spec.get("min_recent_originals") or 0)
    if "recent_originals" in spec["profile_required"] and _present(recent) \
            and len(recent) < minimum:
        errors.append("recent_originals")
    bio = " ".join(str(profile.get(field) or "") for field in
                   ("bio", "headline", "about", "channel_description", "server_profile"))
    if spec.get("link_policy") == "block_contacts" and CONTACT_RE.search(bio):
        errors.append("external_contact_or_redirection")
    ready = not missing and not errors
    return {
        "status": "READY" if ready else "NEEDS_WORK", "platform": spec["id"],
        "missing_inputs": sorted(set(missing)), "errors": sorted(set(errors)),
        "profile_promise": spec["profile_required_note"],
        "human_review_required": True, "send_authorized": False,
        "next_action": "主页已具备结构条件，仍需人工检查实际页面" if ready else "先补齐主页承接，再扩大回复供给",
    }


def measure_funnel(observations: Dict[str, Any]) -> Dict[str, Any]:
    names = ("committed_replies", "reply_impressions", "author_replies", "profile_visits",
             "new_followers", "qualified_conversations", "first_value")
    counts: Dict[str, float] = {}
    for name in names:
        value = _number(observations.get(name))
        if observations.get(name) is None:
            counts[name] = None
            continue
        if value is None or not math.isfinite(value) or isinstance(observations[name], bool):
            raise ValueError("%s 需要有限数值" % name)
        if value < 0:
            raise ValueError("%s 不能为负" % name)
        counts[name] = int(value) if value.is_integer() else value

    def ratio(numerator: str, denominator: str) -> Optional[float]:
        if counts[numerator] is None or not counts[denominator]:
            return None
        return round(counts[numerator] / counts[denominator], 6)

    return {
        "counts": counts,
        "rates": {
            "author_reply_per_reply": ratio("author_replies", "committed_replies"),
            "profile_visit_per_impression": ratio("profile_visits", "reply_impressions"),
            "follow_per_profile_visit": ratio("new_followers", "profile_visits"),
            "qualified_conversation_per_reply": ratio("qualified_conversations", "committed_replies"),
            "first_value_per_qualified_conversation": ratio("first_value", "qualified_conversations"),
        },
        "boundary": "observed_funnel_not_causal_attribution",
        "note": "发送、曝光、主页访问、关注、合格对话和首次价值分别观察；同期变化不证明由回复导致。",
    }


def review_case(case: Dict[str, Any], registry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    registry = registry or load_registry()
    target = case.get("target") or {}
    draft = case.get("draft") or {}
    profile = case.get("profile") or {}
    platform = str(target.get("platform") or draft.get("platform") or profile.get("platform") or "")
    for row in (target, draft, profile):
        if row.get("platform") and platform_spec(str(row["platform"]), registry)["id"] != platform_spec(platform, registry)["id"]:
            raise ValueError("target、draft、profile 的 platform 必须一致")
    target_result = assess_target(dict(target, platform=platform), registry)
    draft_result = review_draft(dict(draft, platform=platform), registry)
    if target.get("url") != draft.get("target_url"):
        draft_result["errors"].append("target_url_mismatch")
        draft_result["status"] = "REJECTED"
    profile_result = audit_profile(dict(profile, platform=platform), registry)
    ready = (target_result["status"] == "ELIGIBLE" and draft_result["status"] == "PASS"
             and profile_result["status"] == "READY")
    return {
        "schema": REVIEW_SCHEMA,
        "status": "READY_FOR_HUMAN_REVIEW" if ready else "NEEDS_WORK",
        "platform": platform_spec(platform, registry)["id"],
        "target": target_result, "draft": draft_result, "profile": profile_result,
        "send_authorized": False, "business_outcome": "NOT_PROVEN",
        "next_action": "由人复核语义、事实和页面上下文；发送另走既有授权、配额和回读路径"
        if ready else "按各层 missing_inputs/errors 修正；不得为完成数量降低门槛",
    }
