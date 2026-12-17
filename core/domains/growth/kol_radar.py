"""Two-tier KOL early-reply opportunity radar for X.

Grounded in 2026-12-14/15 X cold-start GTM learnings:
- Small accounts (<500 followers) get minimal organic feed reach on standalone posts.
- Replying within 30 minutes of a Tier-1 maintainer or Tier-2 active builder post
  with a visual proof asset (PNG/MP4) and NO external link yields far higher
  impressions and profile conversions than late text-only replies.

This module scores candidate X posts deterministically against a two-tier
watchlist + optional precision target filter, recommending exact reply strategy
(``visual_first_reply_no_link`` / ``maintainer_thanks`` / ``standard_reply`` / ``skip``).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from core.domains.policies import target_filter

SCHEMA = "growovo.kol-radar/1"


def _parse_iso(ts: Any) -> Optional[datetime]:
    raw = str(ts or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def load_watchlist(path: Path) -> Dict[str, Any]:
    """Normalize a KOL watchlist JSON (supports flat list or tiered dict)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    handles: Dict[str, Dict[str, Any]] = {}

    def _add(entry: Any, default_tier: str, default_track: str = "") -> None:
        if isinstance(entry, str):
            h = entry.strip().lstrip("@").lower()
            if h:
                handles[h] = {"handle": h, "tier": default_tier, "track": default_track}
        elif isinstance(entry, dict):
            h = str(entry.get("handle") or entry.get("username") or "").strip().lstrip("@").lower()
            if h:
                handles[h] = {
                    "handle": h,
                    "tier": str(entry.get("tier") or default_tier),
                    "track": str(entry.get("track") or entry.get("product") or default_track).lower(),
                    "role": str(entry.get("role") or entry.get("why") or ""),
                    "followers": entry.get("followers"),
                }

    if isinstance(raw, list):
        for item in raw:
            _add(item, "tier2")
    elif isinstance(raw, dict):
        for key, val in raw.items():
            low_k = str(key).lower()
            if isinstance(val, list):
                tier = "tier1" if ("tier1" in low_k or "maintainer" in low_k or "core" in low_k) else "tier2"
                track = "verovo" if "verovo" in low_k else ("vidovo" if "vidovo" in low_k else "")
                for item in val:
                    _add(item, tier, track)
            elif isinstance(val, dict):
                # e.g. {"verovo": {"tier1": [...], "tier2": [...]}}
                track = low_k if low_k in ("verovo", "vidovo") else ""
                for sub_k, sub_v in val.items():
                    if isinstance(sub_v, list):
                        tier = "tier1" if ("tier1" in str(sub_k).lower() or "maintainer" in str(sub_k).lower()) else "tier2"
                        for item in sub_v:
                            _add(item, tier, track)
    return {"handles": handles, "count": len(handles)}


def score_candidate(
    post: Dict[str, Any],
    watchlist: Dict[str, Any],
    *,
    filter_policy: Optional[Dict[str, Any]] = None,
    now: Optional[datetime] = None,
    golden_window_min: int = 30,
    max_age_hours: float = 12.0,
) -> Dict[str, Any]:
    """Score one X post for early-reply leverage."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    handle = str(post.get("actor") or post.get("author") or post.get("handle") or "").strip().lstrip("@").lower()
    entry = (watchlist.get("handles") or {}).get(handle)
    tier = str(entry.get("tier") if entry else "unlisted")

    published = _parse_iso(post.get("published_at") or post.get("created_at"))
    age_min: Optional[float] = None
    if published is not None:
        age_min = max(0.0, (now - published).total_seconds() / 60.0)

    replies = int((post.get("engagement") or {}).get("replies", post.get("replies", 0)) or 0)
    likes = int((post.get("engagement") or {}).get("likes", post.get("likes", 0)) or 0)

    filter_verdict = (
        target_filter.evaluate({**post, "channel": "x", "action": "reply"}, filter_policy)
        if filter_policy
        else {"allowed": True, "matched_track": entry.get("track") if entry else "",
              "matched_keywords": [], "rejected_reasons": []}
    )

    score = 0
    reasons: List[str] = []

    if tier == "tier1":
        score += 40
        reasons.append("tier1_watchlist")
    elif tier == "tier2":
        score += 25
        reasons.append("tier2_watchlist")

    if age_min is not None:
        if age_min <= golden_window_min:
            score += 35
            reasons.append("golden_window_%dm" % int(age_min))
        elif age_min <= 120:
            score += 20
            reasons.append("fresh_%dm" % int(age_min))
        elif age_min <= max_age_hours * 60:
            score += 8
            reasons.append("within_window")
        else:
            score -= 25
            reasons.append("stale_post")

    # Early uncrowded reply slot gives much higher visibility.
    if replies <= 5:
        score += 15
        reasons.append("uncrowded_replies:%d" % replies)
    elif replies <= 20:
        score += 8
    elif replies > 80:
        score -= 10
        reasons.append("crowded_replies:%d" % replies)

    if likes >= 50:
        score += 10
        reasons.append("high_velocity_likes:%d" % likes)

    kw_count = len(filter_verdict.get("matched_keywords") or [])
    if kw_count:
        score += min(20, kw_count * 6)
        reasons.append("pain_keywords:%d" % kw_count)

    if not filter_verdict.get("allowed"):
        recommendation = "skip_filtered"
        score = min(score, 0)
    elif age_min is not None and age_min > max_age_hours * 60:
        recommendation = "skip_stale"
    elif tier == "tier1":
        recommendation = "maintainer_visual_reply_no_link"
    elif age_min is not None and age_min <= golden_window_min and score >= 55:
        recommendation = "golden_visual_first_reply_no_link"
    elif score >= 35:
        recommendation = "visual_reply_no_link"
    else:
        recommendation = "skip_low_leverage"

    return {
        "target": str(post.get("target") or post.get("url") or ""),
        "actor": "@" + handle if handle else "",
        "tier": tier,
        "track": filter_verdict.get("matched_track") or (entry.get("track") if entry else ""),
        "age_min": round(age_min, 1) if age_min is not None else None,
        "replies": replies,
        "likes": likes,
        "score": score,
        "recommendation": recommendation,
        "no_external_link": recommendation not in ("skip_filtered", "skip_stale", "skip_low_leverage"),
        "reasons": reasons,
        "rejected_reasons": filter_verdict.get("rejected_reasons") or [],
    }


def rank_opportunities(
    candidates: Iterable[Dict[str, Any]],
    watchlist: Dict[str, Any],
    *,
    filter_policy: Optional[Dict[str, Any]] = None,
    now: Optional[datetime] = None,
    golden_window_min: int = 30,
    max_age_hours: float = 12.0,
    limit: int = 20,
) -> Dict[str, Any]:
    """Score and rank candidate X posts, separating actionable hits from skips."""
    scored = [
        score_candidate(
            post, watchlist, filter_policy=filter_policy, now=now,
            golden_window_min=golden_window_min, max_age_hours=max_age_hours,
        )
        for post in candidates
        if isinstance(post, dict)
    ]
    actionable = [r for r in scored if not r["recommendation"].startswith("skip_")]
    skipped = [r for r in scored if r["recommendation"].startswith("skip_")]
    actionable.sort(key=lambda r: (-r["score"], r["age_min"] if r["age_min"] is not None else 99999.0))
    return {
        "schema": SCHEMA,
        "total": len(scored),
        "actionable_count": len(actionable),
        "skipped_count": len(skipped),
        "golden_count": sum(1 for r in actionable if r["recommendation"] == "golden_visual_first_reply_no_link"),
        "opportunities": actionable[:max(1, int(limit))],
        "skipped": skipped,
    }
