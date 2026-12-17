"""Precision targeting and stop-loss filter for outbound candidates and queues.

Prevents outbound drift into irrelevant repositories/posts (e.g. generic infra
repos when targeting AI billing or 360 spatial video) by enforcing:
1. Active product scope (blocking paused/non-flagship outbound products)
2. Hard repository/actor denylists and archived/locked/star-floor guards
3. Multi-signal pain-keyword thresholds per track (e.g. >= 2 distinct matches)
4. X reply link hygiene (flagging or blocking external links in X replies)

Policy file: ``data/policies/target-filter.json`` (workspace-scoped, optional).
Compatible with both generic ``tracks`` maps and ``*_track`` keys (such as
``verovo_track`` / ``vidovo_track``).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA = "growovo.target-filter/1"
POLICY_RELATIVE_PATH = Path("policies") / "target-filter.json"

_GH_REPO_URL_RE = re.compile(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", re.I)
_GH_REPO_SHORTHAND_RE = re.compile(r"^(?:issue:|discussion:)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:#\d+)?$")
_URL_RE = re.compile(r"https?://\S+", re.I)


def policy_path(data_dir) -> Path:
    return Path(data_dir) / POLICY_RELATIVE_PATH


def load(data_dir=None, *, path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Load precision target-filter policy; returns None when absent (non-breaking)."""
    target = Path(path) if path is not None else (policy_path(data_dir) if data_dir is not None else None)
    if target is None or not target.is_file():
        return None
    raw = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("target-filter policy must be a JSON object: %s" % target)
    return normalize_policy(raw, source=str(target))


def _extract_tracks(raw: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    tracks: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw.get("tracks"), dict):
        for name, spec in raw["tracks"].items():
            if isinstance(spec, dict):
                tracks[str(name).strip().lower()] = dict(spec)
    for key, val in raw.items():
        if key.endswith("_track") and isinstance(val, dict):
            name = key[:-len("_track")].strip().lower()
            if name and name not in tracks:
                tracks[name] = dict(val)
    return tracks


def normalize_policy(raw: Dict[str, Any], *, source: str = "") -> Dict[str, Any]:
    tracks = {}
    for name, spec in _extract_tracks(raw).items():
        kws = [str(k).strip().lower() for k in (spec.get("required_keywords") or []) if str(k).strip()]
        excl = [str(k).strip().lower() for k in (spec.get("exclude_keywords") or []) if str(k).strip()]
        tracks[name] = {
            "required_keywords": kws,
            "require_min_keyword_matches": max(1, int(spec.get("require_min_keyword_matches") or 2)),
            "exclude_keywords": excl,
            "preferred_action_order": list(spec.get("preferred_action_order") or []),
            "default_cta_urls": list(spec.get("default_cta_urls") or []),
        }
    return {
        "schema": SCHEMA,
        "version": str(raw.get("version") or "1"),
        "source": source,
        "active_flagships": [str(x).strip().lower() for x in (raw.get("active_flagships") or []) if str(x).strip()],
        "paused_outbound_products": [str(x).strip().lower() for x in (raw.get("paused_outbound_products") or []) if str(x).strip()],
        "hard_denylist_repos": sorted({str(x).strip().lower() for x in (raw.get("hard_denylist_repos") or []) if str(x).strip()}),
        "hard_denylist_actors": sorted({str(x).strip().lstrip("@").lower() for x in (raw.get("hard_denylist_actors") or []) if str(x).strip()}),
        "min_stars": int(raw.get("min_stars") or 0),
        "no_links_in_x_reply": bool(raw.get("no_links_in_x_reply", False)),
        "strict_no_links_in_x_reply": bool(raw.get("strict_no_links_in_x_reply", False)),
        "tracks": tracks,
    }


def _extract_repo(item: Dict[str, Any]) -> str:
    direct = str(item.get("repo") or "").strip()
    if "/" in direct:
        return direct.lower()
    for field in ("target", "url"):
        val = str(item.get(field) or "").strip()
        m = _GH_REPO_URL_RE.search(val)
        if m:
            return m.group(1).lower()
        m2 = _GH_REPO_SHORTHAND_RE.match(val)
        if m2:
            return m2.group(1).lower()
    for tag in (item.get("tags") or []):
        s = str(tag or "").strip()
        if "/" in s and " " not in s and not s.startswith("http"):
            return s.lower()
    return ""


def _keyword_matches(haystack_low: str, keywords: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for kw in keywords:
        if not kw:
            continue
        if len(kw) <= 4 and kw.isalnum():
            if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(kw), haystack_low):
                hits.append(kw)
        else:
            if kw in haystack_low:
                hits.append(kw)
    return hits


def evaluate(item: Dict[str, Any], policy: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate one candidate or queue item against a normalized target-filter policy."""
    reasons: List[str] = []
    warnings: List[str] = []

    channel = str(item.get("channel") or "").strip().lower()
    action = str(item.get("action") or "reply").strip().lower()
    product = str(item.get("product") or item.get("track") or "").strip().lower()
    repo = _extract_repo(item)
    actor = str(item.get("actor") or item.get("author") or "").strip().lstrip("@").lower()

    paused = set(policy.get("paused_outbound_products") or ())
    active = set(policy.get("active_flagships") or ())
    if product:
        if product in paused:
            reasons.append("paused_product:%s" % product)
        elif active and product not in active:
            reasons.append("non_flagship_product:%s" % product)

    deny_repos = set(policy.get("hard_denylist_repos") or ())
    if repo and repo in deny_repos:
        reasons.append("denylisted_repo:%s" % repo)

    deny_actors = set(policy.get("hard_denylist_actors") or ())
    if actor and actor in deny_actors:
        reasons.append("denylisted_actor:%s" % actor)

    if item.get("archived") is True:
        reasons.append("repo_archived")
    if item.get("locked") is True:
        reasons.append("target_locked")

    min_stars = int(policy.get("min_stars") or 0)
    stars = item.get("stars")
    if min_stars > 0 and isinstance(stars, (int, float)) and not item.get("direct_tool_match"):
        if int(stars) < min_stars:
            reasons.append("below_min_stars:%d<%d" % (int(stars), min_stars))

    haystack = " ".join(
        str(item.get(k) or "")
        for k in ("title", "context", "body", "text", "repo", "target")
    ).lower()

    tracks = policy.get("tracks") or {}
    matched_track = ""
    matched_keywords: List[str] = []
    best_miss: Tuple[int, int, str] = (0, 0, "")
    if tracks:
        candidates_for_track = (
            [(product, tracks[product])] if (product and product in tracks) else list(tracks.items())
        )
        scored: List[Tuple[int, str, List[str]]] = []
        for tname, tspec in candidates_for_track:
            excl_hits = _keyword_matches(haystack, tspec.get("exclude_keywords") or ())
            if excl_hits:
                continue
            hits = _keyword_matches(haystack, tspec.get("required_keywords") or ())
            req = int(tspec.get("require_min_keyword_matches") or 2)
            if len(hits) >= req:
                scored.append((len(hits), tname, hits))
            elif len(hits) >= best_miss[0]:
                best_miss = (len(hits), req, tname)
        if scored:
            scored.sort(key=lambda row: (-row[0], row[1]))
            _, matched_track, matched_keywords = scored[0]
        else:
            reasons.append(
                "insufficient_pain_signals:%s(%d/%d)"
                % (best_miss[2] or "any", best_miss[0], best_miss[1] or 2)
            )

    reply_body = str(item.get("text") or "")
    if channel == "x" and action == "reply" and reply_body and _URL_RE.search(reply_body):
        if policy.get("strict_no_links_in_x_reply"):
            reasons.append("external_link_in_x_reply")
        elif policy.get("no_links_in_x_reply"):
            warnings.append("external_link_in_x_reply")

    return {
        "allowed": len(reasons) == 0,
        "matched_track": matched_track,
        "matched_keywords": matched_keywords,
        "rejected_reasons": reasons,
        "warnings": warnings,
        "repo": repo,
        "actor": actor,
    }


def filter_items(items: Iterable[Dict[str, Any]], policy: Dict[str, Any]) -> Dict[str, Any]:
    """Filter a list of candidates/queue rows and return kept, dropped, and reason counts."""
    kept: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    by_reason: Dict[str, int] = {}
    by_track: Dict[str, int] = {}
    total = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        total += 1
        verdict = evaluate(item, policy)
        enriched = dict(item)
        enriched["_filter"] = verdict
        if verdict["allowed"]:
            if verdict["matched_track"] and not enriched.get("track"):
                enriched["track"] = verdict["matched_track"]
            kept.append(enriched)
            tk = verdict["matched_track"] or "untracked"
            by_track[tk] = by_track.get(tk, 0) + 1
        else:
            dropped.append(enriched)
            for r in verdict["rejected_reasons"]:
                key = r.split(":", 1)[0]
                by_reason[key] = by_reason.get(key, 0) + 1
    return {
        "schema": SCHEMA,
        "policy_source": policy.get("source") or "",
        "total": total,
        "kept_count": len(kept),
        "dropped_count": len(dropped),
        "summary_by_track": by_track,
        "summary_by_reason": by_reason,
        "kept": kept,
        "dropped": dropped,
    }
