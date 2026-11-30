"""策略单源：代码只给结构、保守下限和缺省，实际节奏值来自一份策略文件。

原来的形态是两处真值：

  * `engagement_cycle.DEFAULT_POLICY`——代码里的**完整**策略；
  * `data/policies/engagement-cycle.json`——本机的策略文件。

两者都能改节奏，谁生效取决于"文件里有没有这个键"。由此产生四类问题：

  1. 文件少写一个键，就静默继承代码值；报告里看不出这一波用了哪一半。
  2. 代码调高缺省值（例如 2026-11-28 的 X 429 之后），所有没写这个键的现场
     一起变，而文件里写了这个键的现场不变——同一份代码两种节奏。
  3. 文件写一个比事故教训更激进的数字（`min_gap_sec: 30`），代码照单全收。
  4. `effective_policy.sha256` 哈希的是**合并结果**，升级代码就会变，
     没法用它回答"这一波到底按哪份配置跑的"。

本模块把三件事分开，别的模块不再自己合并：

  结构    `SECTIONS` / `REQUIRED_SECTIONS` 声明允许出现哪些段、必需哪些段；
          表外的段保留并记为 `unknown_sections`，不静默丢弃也不当错误。
  下限    `FLOORS` 只放有事故证据的键（X 的 300/120 来自 2026-11-28 04:03 的
          429）。文件低于下限时**抬到下限**并记 `floors_applied`：下限本身是
          保守值，抬上去继续跑是安全的，所以不阻塞，但必须看得见。
          作业级 `policy_overrides` 不走这条：那是 Owner 对单个作业签的例外，
          已绑进审批记录，抬升等于静默改小他签的内容。
  来源    每个叶子键标 `file`/`default`，另外给文件哈希与生效策略哈希，
          两者分开，才能区分"配置变了"和"代码默认值变了"。

`load()` 返回合并后的策略和来源报告；`display()` 给 readiness 用的紧凑投影
（生效值 + 来源哈希 + 自洽性问题）。
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

SCHEMA = "growovo.policy-source/1"
FILE_RELATIVE = Path("policies") / "engagement-cycle.json"

# 代码里的缺省是"保守下限 + 结构"，不是第二份策略：文件写了的键一律以文件为准，
# 没写的键才会落到这里，并且每一个都进报告的 `defaulted`。
DEFAULT_POLICY = {
    "window": {"start_hour": 22, "end_hour": 7, "waves_per_night": 9,
               # 单波预算：一行最早能排到多久之后。缺省 3000 秒与旧的
               # `--budget-sec` 缺省一致；文件里可写大（线上 3600）。
               "budget_sec": 3000},
    "platforms": {
        "x": {
            # 2026-11-28 04:03 实测：X 在 publish/reply 各 90 秒、波内 10 秒间隔下
            # 累计触发 429，渠道停批、后续三波 X 动作全部未执行。
            "publish": {"min_gap_sec": 300, "per_hour": 10, "per_night": 90},
            "reply": {"min_gap_sec": 120, "per_hour": 20, "per_night": 180},
        },
        "github": {"reply": {"min_gap_sec": 45, "per_hour": 15, "per_night": 135}},
        "discord": {"publish": {"min_gap_sec": 25, "per_hour": 9, "per_night": 108},
                    "reply": {"min_gap_sec": 25, "per_hour": 6, "per_night": 60}},
    },
    "interleave": {"priority": ["x", "github", "discord"], "min_gap_sec": 15,
                   # 默认 wave_targets 合计 54（10+20+15+9）；上限低于这个数时
                   # 每波都会静默丢掉差额，看起来像缺货。
                   "max_actions_per_wave": 54,
                   "max_consecutive_per_channel": 2,
                   "rotation_gap_sec": 120},
    "inbox": {"per_actor_cap": 2, "lookback_hours": 36, "auto_collect": False,
              "order": ["x", "github", "discord"]},
    "queue": {"max_age_hours": 12},
    "quota": {"hour_mode": "rolling"},
    "supply": {
        "wave_targets": {"x/publish": 10, "x/reply": 20,
                         "github/reply": 15, "discord/publish": 9},
        "prefetch": {"enabled": False, "lookahead_waves": 2,
                     "sources": ["github", "content"], "max_queries": 3,
                     "per_query": 10, "gap_sec": 15, "days": 14},
    },
    "channels": {"discord_allowed_ids": []},
    "bridge": {"session": ""},
    "wave_stops": {"cooldown_sec": 1800, "probe_actions": 1},
}

# 只放有事故证据的下限。没有证据的键不放：凭感觉加下限会把 Owner 的配置改坏，
# 而且会让"下限"退化成第二份缺省，回到本模块要解决的那个问题。
FLOORS = {
    # I-OVO-NIGHT480-X-429-001：90 秒节奏下 X 连续 429，渠道停批。
    "platforms.x.publish.min_gap_sec": 300,
    "platforms.x.reply.min_gap_sec": 120,
}
FLOOR_BASIS = {
    "platforms.x.publish.min_gap_sec": "2026-11-28 04:03 X 429 后实测口径",
    "platforms.x.reply.min_gap_sec": "2026-11-28 04:03 X 429 后实测口径",
}

# 允许出现的顶层段及其类型。表外的段不丢，只标 unknown；类型不对的段不合并。
SECTIONS = {
    "version": int, "suite": str, "timezone": str,
    "window": dict, "platforms": dict, "interleave": dict, "inbox": dict,
    "queue": dict, "quota": dict, "supply": dict, "channels": dict,
    "bridge": dict, "wave_stops": dict, "wave_preflight": dict,
    "content_rules": dict, "channel_holds": dict, "channel_holds_note": str,
}
# 少了这些段，节奏无从谈起；缺了不报错，但 `complete` 为假，readiness 看得见。
REQUIRED_SECTIONS = ("platforms", "interleave", "supply")

POLICY_LOAD_OK = "ok"
POLICY_LOAD_MISSING = "missing"
POLICY_LOAD_INVALID = "invalid"
POLICY_LOAD_UNREADABLE = "unreadable"

# 策略文件与命令行都没给单波预算时，回到旧的 `--budget-sec` 缺省。
DEFAULT_WAVE_BUDGET_SEC = 3000


def wave_budget_sec(policy: Dict[str, Any], requested: Any = 0) -> int:
    """单波预算：显式给的正数优先，否则取策略 `window.budget_sec`。

    `window.budget_sec` 原来只写在策略文件里、没有任何代码读它：注释说每波
    3600 秒，执行时的真上限一直是 CLI 的 3000 秒缺省，一波排到 25–30 条就
    停（`wave_budget`），把 `max_actions_per_wave` 抬到 61 也到不了。

    显式参数优先是有意的：签名作业把自己和 `expire_after_sec` 取小后的
    `budget_sec` 绑进了审批记录，不能因为策略文件改大就跑过它签的窗口。
    只有"没给"（0/空/写坏）才落到策略文件。
    """
    if isinstance(requested, bool):
        requested = 0
    try:
        explicit = int(requested or 0)
    except (TypeError, ValueError):
        explicit = 0
    if explicit > 0:
        return explicit
    window = policy.get("window") if isinstance(policy, dict) else None
    try:
        configured = int((window or {}).get("budget_sec") or 0)
    except (TypeError, ValueError):
        configured = 0
    return configured if configured > 0 else DEFAULT_WAVE_BUDGET_SEC


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_sha256(policy: Dict[str, Any]) -> str:
    """生效策略的确定性哈希（合并后的结果，与文件哈希分开）。"""
    raw = json.dumps(policy or {}, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def policy_path(data_dir) -> Path:
    return Path(data_dir) / FILE_RELATIVE


def _leaves(value: Any, prefix: Tuple[str, ...] = ()) -> Iterator[Tuple[Tuple[str, ...], Any]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _leaves(item, prefix + (str(key),))
    else:
        yield prefix, value


def _has_leaf(payload: Any, parts: Tuple[str, ...]) -> bool:
    node = payload
    for part in parts:
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return not isinstance(node, dict)


def _merge(target: Dict[str, Any], extra: Dict[str, Any]) -> None:
    """文件覆盖缺省：dict 递归合并，其余整体替换（与旧的 load_policy 同语义）。"""
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)


def _dig(policy: Dict[str, Any], dotted: str) -> Any:
    node: Any = policy
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _put(policy: Dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    node = policy
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def apply_floors(policy: Dict[str, Any], *, source: str = "file",
                 applied: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """把低于下限的节奏值抬到下限；返回实际抬升的键。

    只抬数字型下限。值不是数字（写坏、写成字符串）时不猜，留着让类型检查报。
    """
    raised: List[Dict[str, Any]] = []
    for key, floor in FLOORS.items():
        value = _dig(policy, key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if value < floor:
            _put(policy, key, floor)
            raised.append({"key": key, "was": value, "floor": floor,
                           "applied": floor, "source": source,
                           "basis": FLOOR_BASIS.get(key, "")})
    if applied is not None:
        applied.extend(raised)
    return raised


def _hour_span(start: Any, end: Any) -> float:
    """单窗口小时数；跨零点按环绕计算，起止相同视为整日。"""
    try:
        start = int(start)
        end = int(end)
    except (TypeError, ValueError):
        return 0.0
    if not (0 <= start <= 24 and 0 <= end <= 24):
        return 0.0
    return float((end - start) % 24 or 24)


def _window_hours(window: Dict[str, Any]) -> float:
    """执行窗口总小时数：优先多窗口列表，其次单一 start/end。"""
    spans = [_hour_span((item or {}).get("start_hour"), (item or {}).get("end_hour"))
             for item in (window.get("windows") or []) if isinstance(item, dict)]
    total = sum(span for span in spans if span)
    if total:
        return total
    return _hour_span(window.get("start_hour"), window.get("end_hour"))


def _capacity_per_hour(spec: Dict[str, Any]) -> float:
    """动作级每小时产能：`per_hour` 与 `3600/min_gap_sec` 取小。"""
    if not isinstance(spec, dict):
        return 0.0
    capacity = 0.0
    per_hour = spec.get("per_hour")
    if isinstance(per_hour, int) and not isinstance(per_hour, bool) and per_hour > 0:
        capacity = float(per_hour)
    gap = spec.get("min_gap_sec")
    if isinstance(gap, int) and not isinstance(gap, bool) and gap > 0:
        gap_capacity = 3600.0 / gap
        capacity = gap_capacity if capacity <= 0 else min(capacity, gap_capacity)
    return capacity


def feasibility(policy: Dict[str, Any], *, window_hours: float = 0.0) -> Dict[str, Any]:
    """计划可行性：按配置产能估算每夜可达动作数，并与供给目标对账。

    产能 = min(per_hour, 3600/min_gap_sec) × 窗口小时数，再以 per_night 封顶；
    目标 = wave_targets × waves_per_night。两者都是"每夜动作数"。
    这是配置级估算：真实供给、授权、平台风控与执行回执仍由各自门禁负责，
    缺口只说明"按当前节奏计划不可达"，不替代执行结论。
    """
    window = policy.get("window") if isinstance(policy, dict) else None
    window = window if isinstance(window, dict) else {}
    hours = float(window_hours or 0.0) or _window_hours(window)
    waves = window.get("waves_per_night")
    if isinstance(waves, bool) or not isinstance(waves, int) or waves <= 0:
        waves = 1
    targets = (policy.get("supply") or {}).get("wave_targets") or {}
    platforms = policy.get("platforms") or {}
    actions: Dict[str, Dict[str, Any]] = {}
    gaps: List[Dict[str, Any]] = []
    for key, target in targets.items():
        if isinstance(target, bool) or not isinstance(target, int) or target <= 0:
            continue
        channel, _, action = str(key).partition("/")
        spec = (platforms.get(channel) or {}).get(action) or {}
        hourly = _capacity_per_hour(spec)
        nightly = hourly * hours if hours > 0 else 0.0
        per_night = spec.get("per_night")
        if isinstance(per_night, int) and not isinstance(per_night, bool) and per_night > 0:
            nightly = min(nightly, float(per_night)) if nightly > 0 else float(per_night)
        nightly_target = target * waves
        gap = max(0.0, nightly_target - nightly)
        actions[key] = {
            "target_per_wave": target,
            "waves_per_night": waves,
            "nightly_target": nightly_target,
            "hourly_capacity": round(hourly, 2),
            "nightly_capacity": round(nightly, 2),
            "gap": round(gap, 2),
            "coverage": round(nightly / nightly_target, 3) if nightly_target else None,
            "feasible": gap <= 0,
        }
        if gap > 0:
            gaps.append({"key": key, "target": nightly_target,
                         "capacity": round(nightly, 2), "gap": round(gap, 2)})
    return {
        "schema_version": "growovo.plan-feasibility/1",
        "window_hours": round(hours, 2),
        "feasible": not gaps,
        "actions": actions,
        "gaps": gaps,
        "boundary": "配置级产能估算；不替代真实供给、授权、平台风控与执行回执",
    }


def self_check(policy: Dict[str, Any]) -> List[Dict[str, str]]:
    """策略自洽性：配置之间互相矛盾时给出事实，不改值。"""
    facts: List[Dict[str, str]] = []
    interleave = policy.get("interleave") or {}
    limit = int(interleave.get("max_actions_per_wave") or 0)
    targets = (policy.get("supply") or {}).get("wave_targets") or {}
    total = sum(int(value or 0) for value in targets.values()
                if isinstance(value, int) and not isinstance(value, bool))
    if limit and total > limit:
        facts.append({
            "code": "WAVE_TARGETS_EXCEED_CAP",
            "fact": "wave_targets 合计 %d 条，但 max_actions_per_wave 只有 %d；"
                    "每波会静默少排 %d 条" % (total, limit, total - limit),
        })
    for channel, actions in (policy.get("platforms") or {}).items():
        if not isinstance(actions, dict):
            continue
        for action, spec in actions.items():
            if not isinstance(spec, dict):
                continue
            gap = spec.get("min_gap_sec")
            per_hour = spec.get("per_hour")
            if not isinstance(gap, int) or not isinstance(per_hour, int) or gap <= 0 or per_hour <= 0:
                continue
            if gap * per_hour > 3600:
                facts.append({
                    "code": "MIN_GAP_EXCEEDS_HOURLY_CAP",
                    "fact": "%s/%s 的 min_gap_sec=%d 与 per_hour=%d 不可能同时成立："
                            "按间隔一小时最多 %d 条"
                            % (channel, action, gap, per_hour, 3600 // gap),
                })
    plan = feasibility(policy)
    for gap in plan["gaps"]:
        facts.append({
            "code": "TARGET_UNREACHABLE",
            "fact": "%s 每夜目标 %d 条，但按 per_hour/min_gap 与 %.1f 小时窗口"
                    "最多 %s 条，缺口 %s 条（覆盖率 %s%%）"
                    % (gap["key"], gap["target"], plan["window_hours"],
                       gap["capacity"], gap["gap"],
                       round(100.0 * gap["capacity"] / gap["target"], 1)),
        })
    return facts


def _read_file(data_dir) -> Dict[str, Any]:
    path = policy_path(data_dir)
    out: Dict[str, Any] = {"path": path, "payload": None, "text": "",
                           "status": POLICY_LOAD_MISSING, "error": ""}
    if not path.is_file():
        out["error"] = "policies/engagement-cycle.json 不存在，全部使用内置缺省"
        return out
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        out.update(status=POLICY_LOAD_UNREADABLE, error=str(exc))
        return out
    out["text"] = text
    try:
        payload = json.loads(text)
    except ValueError as exc:
        out.update(status=POLICY_LOAD_INVALID, error=str(exc))
        return out
    if not isinstance(payload, dict):
        out.update(status=POLICY_LOAD_INVALID, error="顶层不是 JSON 对象，整份策略被忽略")
        return out
    out.update(status=POLICY_LOAD_OK, payload=payload)
    return out


def _shape_problems(payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
    invalid = []
    for key, expected in SECTIONS.items():
        if key not in payload:
            continue
        value = payload[key]
        ok = isinstance(value, expected) and not (
            expected is int and isinstance(value, bool))
        if not ok:
            invalid.append({"key": key, "expected": expected.__name__,
                            "got": type(value).__name__})
    unknown = sorted(str(key) for key in payload if key not in SECTIONS)
    missing = [key for key in REQUIRED_SECTIONS if key not in payload]
    return invalid, unknown, missing


def load(data_dir) -> Dict[str, Any]:
    """唯一的策略加载入口：返回 `{"policy": ..., "report": ...}`。"""
    read = _read_file(data_dir)
    payload = read["payload"]
    policy = copy.deepcopy(DEFAULT_POLICY)
    file_sha = _sha256_text(read["text"]) if read["text"] else ""
    applied: List[Dict[str, Any]] = []
    invalid: List[Dict[str, Any]] = []
    unknown: List[str] = []
    missing: List[str] = []
    if payload is not None:
        invalid, unknown, missing = _shape_problems(payload)
        usable = {key: value for key, value in payload.items()
                  if key not in {row["key"] for row in invalid}}
        _merge(policy, usable)
    source = "file" if payload is not None else "default"
    apply_floors(policy, source=source, applied=applied)
    defaulted = [".".join(parts) for parts, _ in _leaves(policy)
                 if payload is None or not _has_leaf(payload, parts)]
    version = payload.get("version") if payload else None
    facts = self_check(policy)
    if payload is not None and not (isinstance(version, int)
                                    and not isinstance(version, bool) and version > 0):
        facts.insert(0, {"code": "POLICY_VERSION_MISSING",
                         "fact": "策略文件没有整数 version，无法把这一版配置与报告对上"})
    report = {
        "schema_version": SCHEMA,
        "status": read["status"],
        "path": str(read["path"]),
        "defaults": payload is None,
        "error": read["error"],
        "version": version,
        "file_sha256": file_sha,
        "effective_sha256": canonical_sha256(policy),
        "complete": not missing,
        "missing_sections": missing,
        "unknown_sections": unknown,
        "invalid_sections": invalid,
        "defaulted": defaulted,
        "floors_applied": applied,
        "self_check": facts,
        "feasibility": feasibility(policy),
    }
    return {"policy": policy, "report": report}


def load_policy(data_dir) -> Dict[str, Any]:
    """只要合并后的策略（保留旧的调用面）。"""
    return load(data_dir)["policy"]


def report(data_dir) -> Dict[str, Any]:
    """只要来源报告，不告警（告警由调用方按自己的频率发）。"""
    return load(data_dir)["report"]


def display(data_dir) -> Dict[str, Any]:
    """readiness 用的紧凑投影：生效值 + 来源哈希 + 自洽性事实。"""
    loaded = load(data_dir)
    policy, report_in = loaded["policy"], loaded["report"]
    platforms: Dict[str, Any] = {}
    for channel, actions in (policy.get("platforms") or {}).items():
        if not isinstance(actions, dict):
            continue
        platforms[channel] = {
            action: {key: spec.get(key) for key in ("min_gap_sec", "per_hour", "per_night")}
            for action, spec in actions.items() if isinstance(spec, dict)}
    window = policy.get("window") or {}
    interleave = policy.get("interleave") or {}
    targets = (policy.get("supply") or {}).get("wave_targets") or {}
    configured = sum(int(value or 0) for value in targets.values()
                     if isinstance(value, int) and not isinstance(value, bool))
    return {
        "schema_version": SCHEMA,
        "status": report_in["status"],
        "path": report_in["path"],
        "version": report_in["version"],
        "file_sha256": report_in["file_sha256"],
        "effective_sha256": report_in["effective_sha256"],
        "defaults": report_in["defaults"],
        "complete": report_in["complete"],
        "missing_sections": report_in["missing_sections"],
        "defaulted_count": len(report_in["defaulted"]),
        "defaulted": report_in["defaulted"][:12],
        "floors_applied": report_in["floors_applied"],
        "self_check": report_in["self_check"],
        "feasibility": report_in["feasibility"],
        "effective": {
            "window": {key: window.get(key)
                       for key in ("start_hour", "end_hour", "windows",
                                   "waves_per_night", "budget_sec")},
            "platforms": platforms,
            "interleave": {key: interleave.get(key)
                           for key in ("min_gap_sec", "max_actions_per_wave",
                                       "max_consecutive_per_channel", "rotation_gap_sec")},
            "supply": {"wave_targets": targets, "configured_total": configured},
            "wave_stops": dict(policy.get("wave_stops") or {}),
            "quota": dict(policy.get("quota") or {}),
        },
        # 不写时间戳：readiness 报告要按内容哈希去重存档，多一个"现在几点"
        # 会让同一份评估每次存成新证据，immutable 就去重不掉了。
        "note": "生效值来自策略文件；未写在该文件里的键逐个列在 defaulted，"
                "低于事故下限的值会被抬升并记在 floors_applied。",
    }


def drift(left: Dict[str, Any], right: Dict[str, Any]) -> List[Dict[str, Any]]:
    """两份策略的叶子差异，用来回答"文件与缺省到底差在哪"。"""
    left_map = {parts: value for parts, value in _leaves(left)}
    right_map = {parts: value for parts, value in _leaves(right)}
    out = []
    for parts in sorted(set(left_map) | set(right_map)):
        a, b = left_map.get(parts), right_map.get(parts)
        if a != b:
            out.append({"key": ".".join(parts), "left": a, "right": b})
    return out
