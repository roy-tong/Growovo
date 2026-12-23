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

Budget is reserved, not just counted: ``reserve()`` re-reads the state file and
takes the slot under an exclusive file lock, so two workers cannot both pass the
hourly/daily check on the same stale copy. ``record_outcome()`` then settles the
reservation: a definite no-execution releases the slot; committed, failed and
unknown outcomes retain it, because a lost response does not prove the external
action never happened. A corrupt state file or a surviving stop marker fails
closed into ``hard_stopped`` until a named operator clears it.
"""
from __future__ import annotations

import json
import os
import random
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA = "growovo.aimd-pacing/1"

#: Outcomes that prove the external action never happened; only these refund a
#: reserved slot. Everything else (committed, failed, indeterminate, unknown)
#: keeps the budget, because a lost or failed response is not proof of no effect.
NO_EXECUTION_REASONS = (
    "action_claim_exists", "already_done", "already_done_content",
    "target_isolated", "protected_account",
)
NO_EXECUTION_RESULTS = ("skipped", "dry-run", "target_rejected", "unavailable_or_unrenderable")
UNKNOWN_MARKERS = ("indeterminate", "unknown", "write_outcome_unknown", "needs_reconciliation")


class AimdLockError(RuntimeError):
    """The pacing state lock could not be taken; the caller must not proceed unlocked."""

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


def lock_path(data_dir, channel: str) -> Path:
    return Path(data_dir) / "state" / ("aimd-%s.lock" % str(channel or "x").lower())


def stop_marker_path(data_dir, channel: str) -> Path:
    """Survives state-file deletion or corruption so a hard stop cannot be lost."""
    return Path(data_dir) / "state" / ("aimd-%s.stop" % str(channel or "x").lower())


@contextmanager
def exclusive_lock(path: Path):
    """Cross-process exclusive lock; fail closed when flock is unavailable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            import fcntl
        except ImportError as exc:  # pragma: no cover - non-POSIX platform
            raise AimdLockError(
                "平台缺少 fcntl（%s）；无法保证 AIMD 预算预留的并发安全，拒绝无锁执行。" % exc
            ) from exc
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError as exc:
            raise AimdLockError("获取 AIMD 状态锁失败（%s：%s）；拒绝无锁执行。" % (path, exc)) from exc
        try:
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        os.close(fd)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_state(raw: Any) -> List[str]:
    """Structural problems that make a state file untrustworthy (fail closed)."""
    problems: List[str] = []
    if not isinstance(raw, dict):
        return ["state is not an object"]
    if not raw:
        return ["state is empty"]
    for key in ("hour_ts", "recent_429_ts"):
        rows = raw.get(key)
        if rows is None:
            continue
        if not isinstance(rows, list) or not all(_is_number(t) for t in rows):
            problems.append("%s must be a list of numbers" % key)
    for key in ("daily_count", "consecutive_errors"):
        value = raw.get(key)
        if value is not None and not (isinstance(value, int) and not isinstance(value, bool)):
            problems.append("%s must be an integer" % key)
        elif value is not None and value < 0:
            problems.append("%s must be non-negative" % key)
    for key in ("cooldown_until", "last_action_ts", "tier_entered_at"):
        value = raw.get(key)
        if value is not None and not _is_number(value):
            problems.append("%s must be a number" % key)
    if raw.get("hard_stopped") is not None and not isinstance(raw.get("hard_stopped"), bool):
        problems.append("hard_stopped must be a boolean")
    for key in ("pending_reservations", "settled_reservations"):
        rows = raw.get(key)
        if rows is None:
            continue
        if not isinstance(rows, dict):
            problems.append("%s must be an object" % key)
            continue
        for reservation_id, row in rows.items():
            if not isinstance(reservation_id, str) or not isinstance(row, dict):
                problems.append("%s entries must be objects keyed by reservation id" % key)
                break
            if key == "pending_reservations" and not _is_number(row.get("ts")):
                problems.append("pending reservation ts must be a number")
                break
    for key in ("tier", "channel", "hard_stop_signal"):
        if raw.get(key) is not None and not isinstance(raw.get(key), str):
            problems.append("%s must be a string" % key)
    return problems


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
            "pending_reservations": {},
            "settled_reservations": {},
            "state_corrupt": False,
        }

    def _fail_closed(self, signal: str, *, corrupt: bool, detail: str = "") -> Dict[str, Any]:
        """Enter hard_stopped and persist it in both the state file and the stop marker."""
        state = self._default_state()
        state.update({
            "hard_stopped": True,
            "hard_stop_signal": signal,
            "state_corrupt": bool(corrupt),
            "fail_closed_detail": detail[:300],
        })
        self._write_stop_marker(signal)
        return state

    def _write_stop_marker(self, signal: str) -> None:
        path = stop_marker_path(self.data_dir, self.channel)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"signal": signal, "at": self.now_fn()}, ensure_ascii=False) + "\n",
                            encoding="utf-8")
        except OSError:
            pass

    def _read_stop_marker(self) -> str:
        path = stop_marker_path(self.data_dir, self.channel)
        if not path.is_file():
            return ""
        try:
            return str((json.loads(path.read_text(encoding="utf-8")) or {}).get("signal") or "stop_marker")
        except (OSError, ValueError):
            return "stop_marker"

    def _load_or_init(self) -> Dict[str, Any]:
        if not self.path.is_file():
            state = self._default_state()
            marker = self._read_stop_marker()
            if marker:
                state["hard_stopped"] = True
                state["hard_stop_signal"] = marker
            return state
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            problems = _validate_state(raw)
        except (OSError, ValueError) as exc:
            problems = ["unreadable: %s" % exc]
        if problems:
            # A hard stop, cooldown or budget that lived in the old file cannot be
            # trusted any more. Quarantine the file and stop until a named
            # operator clears it; re-initialising silently would resume sending.
            quarantine = self.path.with_name("%s.corrupt-%d" % (self.path.name, int(float(self.now_fn()))))
            try:
                os.replace(self.path, quarantine)
            except OSError:
                quarantine = self.path
            state = self._fail_closed("state_corrupt", corrupt=True, detail="; ".join(problems))
            self.state = state
            self.save()
            return state
        base = self._default_state()
        base.update(raw)
        if base.get("tier") not in self.profile["tiers"]:
            base["tier"] = self.profile["start_tier"]
        base["profile"] = self.profile_name
        if not isinstance(base.get("pending_reservations"), dict):
            base["pending_reservations"] = {}
        marker = self._read_stop_marker()
        if marker:
            base["hard_stopped"] = True
            if not base.get("hard_stop_signal"):
                base["hard_stop_signal"] = marker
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

    def _plan_from_state(self, action: str, now: float) -> Dict[str, Any]:
        """Decide on the in-memory (already pruned) state without reserving anything."""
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

    def plan_next(self, action: str = "reply", now: Optional[float] = None) -> Dict[str, Any]:
        """Compute whether the next item can proceed, or how long to wait (no reservation)."""
        now = float(self.now_fn() if now is None else now)
        self._prune(now)
        self.evaluate_climb(now)
        return self._plan_from_state(action, now)

    def reserve(self, action: str = "reply", now: Optional[float] = None) -> Dict[str, Any]:
        """Take the next pacing slot under the state lock, or report why not.

        The state is re-read from disk inside the lock, so a second worker sees
        the first worker's reservation instead of a stale copy. When the plan
        allows the action now, the hourly slot, daily count and last-action gap
        are consumed immediately and a ``reservation_id`` is returned; the
        caller must settle it with ``record_outcome(..., reservation_id=...)``.
        """
        now = float(self.now_fn() if now is None else now)
        with exclusive_lock(lock_path(self.data_dir, self.channel)):
            self.state = self._load_or_init()
            self._prune(now)
            self.evaluate_climb(now)
            plan = self._plan_from_state(action, now)
            if plan.get("blocked") or float(plan.get("wait_sec") or 0.0) > 0:
                return dict(plan, reserved=False, reservation_id="")
            reservation_id = "%s-%d-%s" % (self.channel, int(now * 1000), os.urandom(4).hex())
            self.state["hour_ts"].append(now)
            self.state["daily_count"] = int(self.state.get("daily_count") or 0) + 1
            self.state["last_action_ts"] = now
            pending = self.state.setdefault("pending_reservations", {})
            pending[reservation_id] = {
                "ts": now,
                "action": str(action or "reply").lower(),
                "daily_day": self.state["daily_day"],
            }
            self.save()
            return dict(plan, reserved=True, reservation_id=reservation_id,
                        hour_used=len(self.state["hour_ts"]),
                        daily_count=int(self.state["daily_count"]))

    def _release_reservation(self, reservation_id: str, now: float) -> bool:
        pending = self.state.setdefault("pending_reservations", {})
        row = pending.pop(reservation_id, None)
        if not row:
            return False
        ts = float(row.get("ts") or 0.0)
        self.state["hour_ts"] = [float(t) for t in self.state.get("hour_ts") or [] if abs(float(t) - ts) > 1e-6]
        if row.get("daily_day") == self.state.get("daily_day"):
            self.state["daily_count"] = max(0, int(self.state.get("daily_count") or 0) - 1)
        if pending:
            self.state["last_action_ts"] = max(float(r.get("ts") or 0.0) for r in pending.values())
        else:
            self.state["last_action_ts"] = max([float(t) for t in self.state.get("hour_ts") or []] or [0.0])
        return True

    @staticmethod
    def _outcome_class(outcome: Dict[str, Any], reason: str, res: str) -> str:
        text = " ".join([
            res, reason,
            str((outcome or {}).get("error") or ""),
            str((outcome or {}).get("detail") or ""),
            str(((outcome or {}).get("engine") or {}).get("err") or ""),
        ]).lower()
        if res == "committed":
            return "committed"
        if (outcome.get("skipped") or reason in NO_EXECUTION_REASONS
                or res in NO_EXECUTION_RESULTS):
            return "no_execution"
        if any(marker in text for marker in UNKNOWN_MARKERS):
            return "unknown"
        return "error"

    def record_outcome(self, outcome: Dict[str, Any], *, signal_text: str = "",
                       now: Optional[float] = None, reservation_id: str = "") -> Dict[str, Any]:
        """Settle one execution result after re-reading the latest state under the budget lock.

        With ``reservation_id`` (the slot taken by :meth:`reserve`) the budget
        was already consumed; this settles it: a definite no-execution refunds
        the slot, while committed, failed and unknown outcomes keep it. An
        unknown outcome is kept and flagged ``needs_reconciliation`` instead of
        being treated as "nothing happened". Without ``reservation_id`` the
        legacy accounting applies (budget consumed only on ``committed``).
        """
        settled_now = float(self.now_fn() if now is None else now)
        with exclusive_lock(lock_path(self.data_dir, self.channel)):
            self.state = self._load_or_init()
            return self._record_outcome_loaded(
                outcome, signal_text=signal_text, now=settled_now, reservation_id=reservation_id
            )

    def _record_outcome_loaded(self, outcome: Dict[str, Any], *, signal_text: str = "",
                               now: float, reservation_id: str = "") -> Dict[str, Any]:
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
            self._write_stop_marker(hard_kw)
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

        if reservation_id:
            kind = self._outcome_class(outcome or {}, reason, res)
            reserved = self.state.get("pending_reservations") or {}
            settled_rows = self.state.setdefault("settled_reservations", {})
            previous = settled_rows.get(reservation_id)
            settled = "missing"
            if previous:
                settled = "replayed" if previous.get("outcome_class") == kind else "conflict"
            elif reservation_id in reserved:
                if kind == "no_execution":
                    self._release_reservation(reservation_id, now)
                    settled = "released"
                elif kind == "unknown":
                    # Budget stays consumed and the slot stays open until a
                    # readback decides whether the external action happened.
                    reserved[reservation_id]["outcome"] = kind
                    reserved[reservation_id]["needs_reconciliation"] = True
                    settled = "retained"
                else:
                    # committed / error: the slot stays consumed; nothing is pending.
                    reserved.pop(reservation_id, None)
                    settled = "retained"
                if kind != "unknown":
                    settled_rows[reservation_id] = {"outcome_class": kind, "settled_at": now}
            status = {"committed": "committed", "no_execution": "skipped"}.get(kind, res or kind)
            # The circuit breaker still applies to reserved runs: committed
            # resets it, errors and unknown outcomes advance it (an unknown
            # external result is not evidence that the channel is healthy).
            # Persist after the update: the next reserve() re-reads the file.
            if previous:
                pass
            elif kind == "committed":
                self.state["consecutive_errors"] = 0
            elif kind in ("error", "unknown"):
                self.state["consecutive_errors"] = int(self.state.get("consecutive_errors") or 0) + 1
            halt = int(self.state.get("consecutive_errors") or 0) >= int(self.profile["max_consecutive_errors"])
            self.save()
            return {"status": status, "halt": halt, "tier": self.state["tier"],
                    "outcome_class": kind, "reservation": settled,
                    "consecutive_errors": int(self.state.get("consecutive_errors") or 0),
                    "daily_count": int(self.state.get("daily_count") or 0)}

        # Neutral skips do not consume slots or trip the consecutive-error breaker.
        if (
            outcome.get("skipped")
            or reason in NO_EXECUTION_REASONS
            or res in NO_EXECUTION_RESULTS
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
            "state_corrupt": bool(self.state.get("state_corrupt")),
            "pending_reservations": len(self.state.get("pending_reservations") or {}),
        }

    def clear_hard_stop(self, *, by: str, reason: str) -> Dict[str, Any]:
        if not str(by or "").strip() or not str(reason or "").strip():
            raise ValueError("clearing hard stop requires named operator `by` and `reason`")
        self.state["hard_stopped"] = False
        self.state["hard_stop_signal"] = ""
        self.state["consecutive_errors"] = 0
        self.state["state_corrupt"] = False
        self.state["cleared_by"] = str(by).strip()
        self.state["cleared_reason"] = str(reason).strip()
        try:
            stop_marker_path(self.data_dir, self.channel).unlink()
        except OSError:
            pass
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

        # Live runs take the slot under the state lock before executing, so two
        # workers cannot both pass on a stale copy; dry runs only plan.
        reservation_id = ""
        while True:
            plan = ctrl.reserve(action=action) if go else ctrl.plan_next(action=action)
            if plan.get("blocked"):
                halt_reason = str(plan.get("reason") or "blocked")
                break
            wait_sec = float(plan.get("wait_sec") or 0.0)
            if not go or wait_sec <= 0:
                # A dry run previews every item without waiting for real gaps.
                reservation_id = str(plan.get("reservation_id") or "")
                break
            log("[aimd/%s] pacing %ss (%s, tier=%s)" % (channel, int(wait_sec), plan.get("wait_reason"), plan.get("tier")))
            sleep_fn(wait_sec)
        if halt_reason:
            break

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

        step = ctrl.record_outcome(rec, signal_text=sig, reservation_id=reservation_id)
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
