"""AIMD adaptive pacing and queue runner for high-throughput owner-attested channels.

Replaces one-off shell runners with a persistent, testable Growovo state machine:
- Sliding 1-hour window + humanized jitter + per-action gap floors
- Daily shared cap with explicit buffer (e.g. 480/day under 500 X Premium cap)
- Multiplicative decrease on HTTP 429 / soft rate-limit:
    * 1st 429 -> 15 min cooldown, downshift to safe_30 (30/h, 120s)
    * 2nd 429 within 2h -> 60 min cooldown, lock at conservative_25 (25/h, 144s)
- Additive recovery after 60 min clean operation: safe_30 -> climb_40 -> cruise_48
- Immediate hard stop on captcha / phone verification / automation warning / login loss
- Consecutive non-429 error circuit breaker (skips & target_rejected do not trip it)
"""
from __future__ import annotations

import json
import os
import random
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA = "growovo.aimd-pacing/1"

HARD_STOP_KEYWORDS = (
    "captcha",
    "verify your phone",
    "verify your identity",
    "automated",
    "account is locked",
    "account suspended",
    "suspended",
    "browser disconnected",
    "not logged in",
    "login_required",
)

SOFT_429_KEYWORDS = (
    "rate limit exceeded",
    "rate limit",
    "http 429",
    "429 too many",
    "too many requests",
    "try again later",
)

PROFILES: Dict[str, Dict[str, Any]] = {
    "conservative": {
        "start_tier": "safe_30",
        "tiers": {
            "safe_30": {"base_gap_sec": 120.0, "max_per_hour": 30},
            "conservative_25": {"base_gap_sec": 144.0, "max_per_hour": 25},
        },
        "climb_order": ("safe_30",),
        "jitter_min": -4.0,
        "jitter_max": 12.0,
        "min_gap_floor_sec": 115.0,
        "publish_gap_floor_sec": 300.0,
        "daily_shared_cap": 240,
        "first_429_cooldown_sec": 1800,
        "second_429_cooldown_sec": 3600,
        "climb_clean_sec": 3600,
        "max_consecutive_errors": 3,
    },
    "owner_attested_x_48": {
        "start_tier": "cruise_48",
        "tiers": {
            "cruise_48": {"base_gap_sec": 72.0, "max_per_hour": 48},
            "climb_40": {"base_gap_sec": 88.0, "max_per_hour": 40},
            "safe_30": {"base_gap_sec": 120.0, "max_per_hour": 30},
            "conservative_25": {"base_gap_sec": 144.0, "max_per_hour": 25},
        },
        "climb_order": ("safe_30", "climb_40", "cruise_48"),
        "jitter_min": -6.0,
        "jitter_max": 14.0,
        "min_gap_floor_sec": 62.0,
        "publish_gap_floor_sec": 180.0,
        "daily_shared_cap": 480,
        "first_429_cooldown_sec": 900,
        "second_429_cooldown_sec": 3600,
        "climb_clean_sec": 3600,
        "max_consecutive_errors": 3,
    },
}


def _match_kw(text: str, keywords: Sequence[str]) -> str:
    low = str(text or "").lower()
    for kw in keywords:
        if kw in low:
            return kw
    return ""


def _utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def state_path(data_dir, channel: str) -> Path:
    return Path(data_dir) / "state" / ("aimd-%s.json" % str(channel or "x").lower())


class AimdController:
    """Stateful AIMD rate controller persisted under ``data/state/aimd-<channel>.json``."""

    def __init__(self, data_dir, *, channel: str = "x", profile: str = "owner_attested_x_48",
                 now_fn: Callable[[], float] = time.time,
                 rng: Optional[random.Random] = None):
        if profile not in PROFILES:
            raise ValueError("unknown AIMD profile %r (choices: %s)"
                             % (profile, ", ".join(sorted(PROFILES))))
        self.data_dir = Path(data_dir)
        self.channel = str(channel or "x").strip().lower()
        self.profile_name = profile
        self.profile = PROFILES[profile]
        self.now_fn = now_fn
        self.rng = rng or random.Random()
        self.path = state_path(self.data_dir, self.channel)
        self.state = self._load_or_init()

    def _default_state(self) -> Dict[str, Any]:
        now = float(self.now_fn())
        return {
            "schema": SCHEMA,
            "channel": self.channel,
            "profile": self.profile_name,
            "tier": self.profile["start_tier"],
            "tier_entered_at": now,
            "cooldown_until": 0.0,
            "last_action_ts": 0.0,
            "recent_429_ts": [],
            "hour_ts": [],
            "daily_day": _utc_day(now),
            "daily_count": 0,
            "consecutive_errors": 0,
            "hard_stopped": False,
            "hard_stop_signal": "",
        }

    def _load_or_init(self) -> Dict[str, Any]:
        if not self.path.is_file():
            return self._default_state()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self._default_state()
        if not isinstance(raw, dict):
            return self._default_state()
        base = self._default_state()
        base.update(raw)
        if base.get("tier") not in self.profile["tiers"]:
            base["tier"] = self.profile["start_tier"]
        base["profile"] = self.profile_name
        return base

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.state, ensure_ascii=False, indent=2)
        fd, tmp = tempfile.mkstemp(prefix=".aimd-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def _prune(self, now: float) -> None:
        self.state["hour_ts"] = [float(t) for t in (self.state.get("hour_ts") or []) if (now - float(t)) < 3600.0]
        self.state["recent_429_ts"] = [float(t) for t in (self.state.get("recent_429_ts") or []) if (now - float(t)) <= 7200.0]
        day = _utc_day(now)
        if self.state.get("daily_day") != day:
            self.state["daily_day"] = day
            self.state["daily_count"] = 0

    def evaluate_climb(self, now: Optional[float] = None) -> Optional[str]:
        """Step up one tier after a clean window (never climbs out of conservative_25 lock)."""
        now = float(self.now_fn() if now is None else now)
        self._prune(now)
        if self.state.get("hard_stopped") or now < float(self.state.get("cooldown_until") or 0.0):
            return None
        order = tuple(self.profile.get("climb_order") or ())
        cur = str(self.state.get("tier") or "")
        if cur not in order:
            return None
        idx = order.index(cur)
        if idx + 1 >= len(order):
            return None
        if (now - float(self.state.get("tier_entered_at") or 0.0)) >= float(self.profile["climb_clean_sec"]):
            nxt = order[idx + 1]
            self.state["tier"] = nxt
            self.state["tier_entered_at"] = now
            self.save()
            return nxt
        return None

    def plan_next(self, action: str = "reply", now: Optional[float] = None) -> Dict[str, Any]:
        """Compute whether the next item can proceed, or how long to wait."""
        now = float(self.now_fn() if now is None else now)
        self._prune(now)
        self.evaluate_climb(now)
        if self.state.get("hard_stopped"):
            return {"blocked": True, "reason": "hard_stopped",
                    "signal": self.state.get("hard_stop_signal") or "", "wait_sec": 0.0}
        if int(self.state.get("daily_count") or 0) >= int(self.profile["daily_shared_cap"]):
            return {"blocked": True, "reason": "daily_cap_reached",
                    "daily_count": int(self.state["daily_count"]),
                    "daily_cap": int(self.profile["daily_shared_cap"]), "wait_sec": 0.0}

        wait_sec = 0.0
        wait_reason = ""
        cd = float(self.state.get("cooldown_until") or 0.0) - now
        if cd > 0:
            wait_sec = max(wait_sec, cd)
            wait_reason = "cooldown"

        tier_spec = self.profile["tiers"][self.state["tier"]]
        max_per_hour = int(tier_spec["max_per_hour"])
        hour_ts = self.state["hour_ts"]
        if len(hour_ts) >= max_per_hour:
            slot_wait = (hour_ts[0] + 3605.0) - now
            if slot_wait > wait_sec:
                wait_sec = slot_wait
                wait_reason = "hourly_cap"

        last_ts = float(self.state.get("last_action_ts") or 0.0)
        if last_ts > 0:
            base_gap = float(tier_spec["base_gap_sec"])
            if str(action or "").lower() in ("publish", "article"):
                base_gap = max(base_gap, float(self.profile["publish_gap_floor_sec"]))
            jitter = self.rng.uniform(float(self.profile["jitter_min"]), float(self.profile["jitter_max"]))
            desired_gap = max(float(self.profile["min_gap_floor_sec"]), base_gap + jitter)
            gap_wait = (last_ts + desired_gap) - now
            if gap_wait > wait_sec:
                wait_sec = gap_wait
                wait_reason = "humanized_gap"

        return {
            "blocked": False,
            "tier": self.state["tier"],
            "max_per_hour": max_per_hour,
            "hour_used": len(hour_ts),
            "daily_count": int(self.state["daily_count"]),
            "daily_cap": int(self.profile["daily_shared_cap"]),
            "wait_sec": round(max(0.0, wait_sec), 2),
            "wait_reason": wait_reason,
        }

    def record_outcome(self, outcome: Dict[str, Any], *, signal_text: str = "",
                       now: Optional[float] = None) -> Dict[str, Any]:
        """Update AIMD state from one execution result dict."""
        now = float(self.now_fn() if now is None else now)
        self._prune(now)
        res = str((outcome or {}).get("result") or (outcome or {}).get("ledger_result") or "").strip().lower()
        reason = str((outcome or {}).get("reason") or "").strip().lower()
        combined = " ".join([
            str(signal_text or ""),
            str((outcome or {}).get("error") or ""),
            str((outcome or {}).get("detail") or ""),
            str(((outcome or {}).get("engine") or {}).get("err") or ""),
        ])

        hard_kw = _match_kw(combined, HARD_STOP_KEYWORDS)
        if hard_kw:
            self.state["hard_stopped"] = True
            self.state["hard_stop_signal"] = hard_kw
            self.save()
            return {"status": "hard_stop", "signal": hard_kw, "halt": True, "tier": self.state["tier"]}

        soft_kw = _match_kw(combined, SOFT_429_KEYWORDS)
        if soft_kw:
            self.state["recent_429_ts"].append(now)
            self._prune(now)
            if len(self.state["recent_429_ts"]) >= 2:
                self.state["tier"] = "conservative_25"
                self.state["tier_entered_at"] = now
                cd = int(self.profile["second_429_cooldown_sec"])
                self.state["cooldown_until"] = now + cd
                self.save()
                return {"status": "429_downshift_25", "signal": soft_kw, "cooldown_sec": cd,
                        "halt": False, "tier": self.state["tier"]}
            self.state["tier"] = "safe_30"
            self.state["tier_entered_at"] = now
            cd = int(self.profile["first_429_cooldown_sec"])
            self.state["cooldown_until"] = now + cd
            self.save()
            return {"status": "429_downshift_30", "signal": soft_kw, "cooldown_sec": cd,
                    "halt": False, "tier": self.state["tier"]}

        # Neutral skips do not consume slots or trip the consecutive-error breaker.
        if (
            outcome.get("skipped")
            or reason in ("action_claim_exists", "already_done", "already_done_content",
                          "target_isolated", "protected_account")
            or res in ("skipped", "dry-run", "target_rejected", "unavailable_or_unrenderable")
        ):
            self.save()
            return {"status": "skipped", "reason": reason or res or "skipped",
                    "halt": False, "tier": self.state["tier"]}

        if res == "committed":
            self.state["last_action_ts"] = now
            self.state["hour_ts"].append(now)
            self.state["daily_count"] = int(self.state.get("daily_count") or 0) + 1
            self.state["consecutive_errors"] = 0
            self.save()
            return {"status": "committed", "halt": False, "tier": self.state["tier"],
                    "daily_count": self.state["daily_count"]}

        self.state["last_action_ts"] = now
        self.state["consecutive_errors"] = int(self.state.get("consecutive_errors") or 0) + 1
        halt = self.state["consecutive_errors"] >= int(self.profile["max_consecutive_errors"])
        self.save()
        return {"status": res or "error", "halt": halt,
                "consecutive_errors": self.state["consecutive_errors"],
                "tier": self.state["tier"]}

    def status(self) -> Dict[str, Any]:
        now = float(self.now_fn())
        self._prune(now)
        tier = self.state["tier"]
        spec = self.profile["tiers"][tier]
        return {
            "schema": SCHEMA,
            "channel": self.channel,
            "profile": self.profile_name,
            "tier": tier,
            "base_gap_sec": spec["base_gap_sec"],
            "max_per_hour": spec["max_per_hour"],
            "hour_used": len(self.state["hour_ts"]),
            "daily_day": self.state["daily_day"],
            "daily_count": int(self.state["daily_count"]),
            "daily_cap": int(self.profile["daily_shared_cap"]),
            "cooldown_remaining_sec": max(0, int(float(self.state.get("cooldown_until") or 0.0) - now)),
            "recent_429_count_2h": len(self.state["recent_429_ts"]),
            "consecutive_errors": int(self.state.get("consecutive_errors") or 0),
            "hard_stopped": bool(self.state.get("hard_stopped")),
            "hard_stop_signal": str(self.state.get("hard_stop_signal") or ""),
        }

    def clear_hard_stop(self, *, by: str, reason: str) -> Dict[str, Any]:
        if not str(by or "").strip() or not str(reason or "").strip():
            raise ValueError("clearing hard stop requires named operator `by` and `reason`")
        self.state["hard_stopped"] = False
        self.state["hard_stop_signal"] = ""
        self.state["consecutive_errors"] = 0
        self.state["cleared_by"] = str(by).strip()
        self.state["cleared_reason"] = str(reason).strip()
        self.save()
        return self.status()


def run_paced_queue(
    data_dir,
    items: Sequence[Dict[str, Any]],
    *,
    channel: str = "x",
    profile: str = "owner_attested_x_48",
    account: str = "",
    go: bool = False,
    max_items: int = 480,
    executor: Optional[Callable[..., Dict[str, Any]]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], float] = time.time,
    rng: Optional[random.Random] = None,
    log: Callable[[str], None] = print,
) -> Dict[str, Any]:
    """Execute a queue through Growovo's gateway with AIMD adaptive pacing."""
    ctrl = AimdController(data_dir, channel=channel, profile=profile, now_fn=now_fn, rng=rng)
    if executor is None:
        from core import action_gateway
        executor = action_gateway.execute

    committed = 0
    skipped = 0
    errors = 0
    halt_reason = ""
    results: List[Dict[str, Any]] = []

    for idx, item in enumerate(items, start=1):
        if committed >= int(max_items):
            halt_reason = "max_items_reached"
            break
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or "reply").strip().lower()
        cid = str(item.get("id") or item.get("campaign") or f"{channel}-aimd-{idx}")
        target = str(item.get("target") or "").strip()
        actor = str(item.get("actor") or "").strip()
        text = str(item.get("text") or "").strip()
        title = str(item.get("title") or "").strip()
        media = item.get("media")
        if action != "engage" and not text:
            skipped += 1
            continue

        plan = ctrl.plan_next(action=action)
        if plan.get("blocked"):
            halt_reason = str(plan.get("reason") or "blocked")
            break
        wait_sec = float(plan.get("wait_sec") or 0.0)
        if go and wait_sec > 0:
            log("[aimd/%s] pacing %ss (%s, tier=%s)" % (channel, int(wait_sec), plan.get("wait_reason"), plan.get("tier")))
            sleep_fn(wait_sec)

        kw: Dict[str, Any] = {
            "channel": channel,
            "action": action,
            "data_dir": Path(data_dir),
            "campaign": cid,
            "go": bool(go),
            "target": target or None,
            "text": text,
            "transport": "browser-attach",
            "actor": actor,
            "account": account or str(item.get("account") or ""),
        }
        if media:
            kw["media"] = media
        if title:
            kw["title"] = title
        try:
            rec = executor(**kw)
            sig = ""
        except Exception as exc:  # noqa: BLE001 - capture StopChannel / ActionBlocked / BridgeError
            rec = {"ok": False, "result": "failed", "error": str(exc)}
            sig = str(exc)

        step = ctrl.record_outcome(rec, signal_text=sig)
        st = step["status"]
        if st == "committed":
            committed += 1
        elif st in ("skipped", "dry-run", "target_rejected", "unavailable_or_unrenderable"):
            skipped += 1
        else:
            errors += 1
        results.append({"id": cid, "action": action, "target": target, "status": st, "tier": step["tier"]})
        if step.get("halt"):
            halt_reason = "hard_stop:%s" % step.get("signal") if st == "hard_stop" else "consecutive_errors"
            break

    return {
        "schema": SCHEMA,
        "channel": channel,
        "profile": profile,
        "go": bool(go),
        "committed": committed,
        "skipped": skipped,
        "errors": errors,
        "halt_reason": halt_reason,
        "status": ctrl.status(),
        "results": results,
    }
