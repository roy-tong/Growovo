"""Deterministic policy lint for Growovo's effective policy.

`policy_source.self_check` covers three numeric contradictions. This module
adds the operational checks that caused silent under-scheduling in real runs:
unknown targets, expired holds, quota caps below nightly targets, stale owner
attestations and drift between the workspace strategy file and the packaged
fallback. It also owns the append-only decision trace and the usage summary.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import policy_source

SCHEMA = "growovo.policy-lint/1"
ERROR_CODES = {"WAVE_TARGETS_EXCEED_CAP", "MIN_GAP_EXCEEDS_HOURLY_CAP",
               "TARGET_UNREACHABLE"}


def _now(value: Optional[datetime]) -> datetime:
    if value is not None:
        return value
    return datetime.now(timezone.utc)


def _parse_time(value: Any) -> Optional[datetime]:
    text = str(value or "").strip().replace("Z", "+00:00")
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _money(value: Any) -> int:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def _load(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _strategy_drift(data_dir: Path) -> Optional[str]:
    workspace = _load(data_dir / "policies" / "supply-strategy.json")
    packaged = _load(Path(__file__).resolve().parents[2] / "supply_strategy_data.json")
    if not workspace or not packaged:
        return None
    if json.dumps(workspace, sort_keys=True, ensure_ascii=False) != \
            json.dumps(packaged, sort_keys=True, ensure_ascii=False):
        return "workspace supply-strategy.json differs from packaged supply_strategy_data.json"
    return None


def lint(data_dir, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    data = Path(data_dir)
    loaded = policy_source.load(data)
    policy = loaded["policy"]
    report = loaded["report"]
    current = _now(now)
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    for fact in report.get("self_check") or []:
        bucket = errors if fact.get("code") in ERROR_CODES else warnings
        bucket.append({"code": fact["code"], "detail": fact.get("fact", ""),
                       "source": "self_check"})

    platforms = policy.get("platforms") or {}
    plan = policy_source.plan_of(policy)
    wave_targets = plan.get("wave_targets") or {}
    for key in wave_targets:
        channel, _, action = str(key).partition("/")
        if channel not in platforms or action not in (platforms.get(channel) or {}):
            errors.append({
                "code": "UNKNOWN_TARGET",
                "detail": "wave_targets 引用了未配置的平台/动作：%s" % key,
                "source": "supply.wave_targets",
            })

    for channel, until in (policy.get("channel_holds") or {}).items():
        parsed = _parse_time(until)
        if parsed is None:
            errors.append({"code": "INVALID_CHANNEL_HOLD",
                           "detail": "%s 的停止时间无法解析：%s" % (channel, until),
                           "source": "channel_holds"})
        elif parsed <= current:
            errors.append({"code": "EXPIRED_CHANNEL_HOLD",
                           "detail": "%s 的停止时间已过期（%s），仍在策略里"
                                     % (channel, parsed.isoformat()),
                           "source": "channel_holds"})

    windows = plan.get("waves_per_night")
    waves = windows if isinstance(windows, int) and not isinstance(windows, bool) else 1
    quotas = _load(data / "policies" / "account-quotas.json")
    for account in quotas.get("accounts") or []:
        if not isinstance(account, dict):
            continue
        platform = str(account.get("platform") or "")
        caps = account.get("daily_caps") if isinstance(account.get("daily_caps"), dict) else {}
        for action, cap in caps.items():
            target = _money(wave_targets.get(platform + "/" + action)) * waves
            if target and _money(cap) and target > _money(cap):
                errors.append({
                    "code": "TARGET_EXCEEDS_DAILY_CAP",
                    "detail": "%s/%s 每夜目标 %d 条，账号 %s 的日上限只有 %d"
                              % (platform, action, target,
                                 account.get("handle") or account.get("account_id"), cap),
                    "source": "account-quotas.json",
                })
        for shared in account.get("shared_daily_caps") or []:
            if not isinstance(shared, dict):
                continue
            actions = [str(action) for action in shared.get("actions") or []]
            cap = _money(shared.get("cap"))
            total = sum(_money(wave_targets.get(platform + "/" + action)) * waves
                        for action in actions)
            if cap and total > cap:
                errors.append({
                    "code": "TARGET_EXCEEDS_SHARED_CAP",
                    "detail": "账号 %s 的共享日上限 %d，但 %s 每夜合计 %d"
                              % (account.get("handle") or account.get("account_id"),
                                 cap, "/".join(actions), total),
                    "source": "account-quotas.json",
                })

    drift = _strategy_drift(data)
    if drift:
        errors.append({"code": "STRATEGY_SOURCE_DRIFT", "detail": drift,
                       "source": "supply-strategy"})

    for path in sorted((data / "policies").glob("owner-attested-*.json")):
        document = _load(path)
        until = _parse_time(document.get("window_end"))
        if until is not None and until <= current:
            warnings.append({
                "code": "EXPIRED_OWNER_ATTESTATION",
                "detail": "%s 的授权窗口已过期（%s）" % (path.name, until.isoformat()),
                "source": path.name,
            })

    # 家族判决词：PASS / PASS_WITH_GAP / FAIL。以前这里写的是「PASS 加 WARNINGS」
    # 那种旧拼法，不在 contracts/family-vocabulary.json 的七判决里，消费者按
    # status 分支会踩空；警告就是缺口，用 PASS_WITH_GAP。
    status = "FAIL" if errors else ("PASS_WITH_GAP" if warnings else "PASS")
    return {
        "schema": SCHEMA,
        "status": status,
        "errors": errors,
        "warnings": warnings,
        "policy_sha256": report.get("effective_sha256"),
        "plan_sha256": report.get("plan_sha256"),
        "policy_source": report.get("status"),
        "self_check": report.get("self_check") or [],
        "boundary": "只检查配置之间的事实冲突；不证明平台许可、账号授权或真实执行。",
    }


def append_trace(data_dir, trace: Dict[str, Any], *, night: str = "", wave: str = "") -> None:
    """Append one plan/execution decision trace; never rewrite earlier waves."""
    path = Path(data_dir) / "state" / "policy-trace.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"schema": "growovo.policy-trace/1", "night": night, "wave": wave,
           "policy_sha256": str(trace.get("policy_sha256") or ""),
           "approved_targets": trace.get("approved_targets") or {},
           "planned": trace.get("planned") or {},
           "shortfalls": trace.get("shortfalls") or {},
           "blocking_reasons": trace.get("blocking_reasons") or {},
           "skipped_reasons": trace.get("skipped_reasons") or {}}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def usage(data_dir) -> Dict[str, Any]:
    """Aggregate decision traces into configured/planned/shortfall by action."""
    path = Path(data_dir) / "state" / "policy-trace.jsonl"
    rows = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    by_action: Dict[str, Dict[str, int]] = {}
    skips: Counter = Counter()
    for row in rows:
        targets = row.get("approved_targets") or {}
        planned = row.get("planned") or {}
        shortfalls = row.get("shortfalls") or {}
        for key in set(targets) | set(planned) | set(shortfalls):
            entry = by_action.setdefault(str(key), {"configured": 0, "planned": 0,
                                                    "shortfall": 0, "runs": 0})
            entry["configured"] += int(targets.get(key) or 0)
            entry["planned"] += int(planned.get(key) or 0)
            entry["shortfall"] += int(shortfalls.get(key) or 0)
            entry["runs"] += 1
        for reason, count in (row.get("skipped_reasons") or {}).items():
            skips[str(reason)] += int(count or 0)
    zero_plan = sorted(key for key, entry in by_action.items()
                       if entry["configured"] > 0 and entry["planned"] == 0)
    return {
        "schema": "growovo.policy-usage/1",
        "runs": len(rows),
        "policies": sorted({str(row.get("policy_sha256") or "") for row in rows} - {""}),
        "by_action": dict(sorted(by_action.items())),
        "zero_plan_actions": zero_plan,
        "top_skips": [{"reason": reason, "count": count}
                      for reason, count in skips.most_common(10)],
        "boundary": ("零排程不等于无效规则：可能是额度、授权或队列为空；"
                     "先看 shortfall 与 skipped 原因，再决定 shadow/retire"),
    }
