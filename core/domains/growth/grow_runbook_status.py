"""Status explanation, incidents and diagnostics"""
from __future__ import annotations

from .grow_runbook_common import (
    Any,
    C01_ERROR_CODES,
    Callable,
    DEFAULT_ACTIONS_PER_WEEK,
    DEFAULT_TARGET,
    Dict,
    List,
    Optional,
    Path,
    RunbookError,
    STEP_STATES,
    Sequence,
    TASK_RESULT_HEADLINES,
    TASK_RESULT_NEXT_STEPS,
    TASK_RESULT_STATUSES,
    Tuple,
    _DELEGATION_STATE,
    _MATRIX_BY_CODE,
    _PREVIEW_ANGLES,
    _PREVIEW_FORMULAS,
    _STATE_LABELS,
    _auto_channels,
    _auto_hint,
    _belongs,
    _channel_actions,
    _facts_state,
    _identity_state,
    _incident_id,
    _load_run,
    _login_state,
    _matrix,
    _now,
    _parse_day,
    _policy_state,
    _preview_candidates,
    _risk_block,
    _slug,
    _step,
    _text,
    _today,
    date,
    datetime,
    delivery_plan,
    json,
    re,
    run_path_for,
)

def _incident(run_id: str, kind: str, key: str, *, detail: str,
              severity: str, recovery: str, next_command: str,
              evidence: Optional[Dict[str, Any]] = None,
              detected_at: str = "") -> Dict[str, Any]:
    meta = _matrix(kind)
    return {
        "event_id": _incident_id(run_id, kind, key),
        "kind": kind,
        "title": meta["title"],
        "severity": severity,
        "detail": detail,
        "evidence": evidence or {},
        "recovery": recovery,
        "next_command": next_command,
        "error_code": meta["error_code"],
        "blocks_auto_retry": kind == "indeterminate_external_action",
        "detected_at": detected_at or _now(),
        "status": "open",
    }

def _row(code: str, state: str, detail: str, *,
         error_code: Optional[str] = None,
         event_ids: Sequence[str] = (),
         evidence: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    meta = _matrix(code)
    return {
        "code": code, "title": meta["title"], "state": state,
        "detail": detail, "handling": meta["handling"],
        "recovery": meta["recovery"],
        "error_code": error_code or meta["error_code"],
        "event_ids": list(event_ids), "evidence": evidence or {},
    }

def _read_ledger(data_dir) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    from core.ledger import Ledger
    try:
        return Ledger(Path(data_dir) / "ledger.jsonl").all(), None
    except Exception as exc:  # noqa: BLE001 坏账本 fail closed，转成告警
        return [], f"{type(exc).__name__}: {exc}"

def _suppression_error(data_dir) -> Optional[str]:
    try:
        from core.gates import load_suppressions
        load_suppressions(Path(data_dir))
        return None
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"

def _readings_state(data: Dict[str, Any]) -> Dict[str, Any]:
    days = ((data.get("telemetry") or {}).get("days") or {})
    latest_error = None
    latest_day = ""
    reading_days = 0
    for day, entry in sorted(days.items()):
        readings = (entry or {}).get("readings") or {}
        if readings.get("error"):
            latest_error = str(readings.get("error"))[:200]
            latest_day = str(day)
        if readings.get("followers") is not None:
            reading_days += 1
    return {"reading_days": reading_days, "days": len(days),
            "latest_error": latest_error, "latest_error_day": latest_day}

def _supply_state(run, data_dir, data: Dict[str, Any],
                  today: str) -> Dict[str, Any]:
    from core.grow_v2 import GrowRunV2
    from core.ledger import Ledger
    run_id = _text(data.get("id"))
    try:
        ledger = Ledger(Path(data_dir) / "ledger.jsonl")
        committed = GrowRunV2._committed_targets(ledger, data)
        state = run._supply_state(data, Path(data_dir), today, committed)
        queues = list(GrowRunV2._discover_queues(Path(data_dir), run_id))
        stale = 0
        for path in queues:
            queue = GrowRunV2._load_queue(path)
            stale += GrowRunV2._count_stale(queue, on=today,
                                            committed_targets=committed)
        return {"gap": int(state.get("gap") or 0),
                "staged": int(state.get("staged") or 0),
                "stale": stale, "note": state.get("note", "")}
    except Exception as exc:  # noqa: BLE001 供给检查失败不阻塞其余诊断
        return {"gap": 0, "staged": 0, "stale": 0,
                "note": f"供给检查跳过：{exc}"}

def _scan(data_dir, run_path=None, run_id: str = "", *,
          on: Optional[str] = None,
          login_probe: Optional[Callable[[str], Dict[str, Any]]] = None,
          now: Optional[str] = None) -> Dict[str, Any]:
    from core import grow_lock, timezone_windows as tw
    data_dir = Path(data_dir)
    run, data = _load_run(data_dir, run_path, run_id)
    run_id = _text(data.get("id"))
    today = on or _today()
    incidents: List[Dict[str, Any]] = []
    rows: List[Dict[str, Any]] = []
    by_kind: Dict[str, List[str]] = {}

    def add(incident: Dict[str, Any]) -> None:
        incidents.append(incident)
        by_kind.setdefault(incident["kind"], []).append(incident["event_id"])

    # --- 账本 / 抑制表 ---
    ledger_rows, ledger_error = _read_ledger(data_dir)
    suppression_error = _suppression_error(data_dir)
    corrupt = []
    if ledger_error:
        corrupt.append(("ledger", ledger_error))
    if suppression_error:
        corrupt.append(("suppression", suppression_error))
    if corrupt:
        for key, error in corrupt:
            add(_incident(
                run_id, "ledger_or_suppression_corrupt", key,
                detail=f"{key} 读不了：{error}",
                severity="blocking",
                recovery=("修好坏数据再恢复：坏行不能当没有，"
                          "修复后跑 mkt doctor 证明完整性"),
                next_command="mkt doctor",
                evidence={"source": key, "error": error},
                detected_at=now or _now()))
        rows.append(_row("ledger_or_suppression_corrupt", "blocked",
                         "账本/抑制表损坏，读写已 fail closed",
                         event_ids=by_kind["ledger_or_suppression_corrupt"]))
    else:
        rows.append(_row("ledger_or_suppression_corrupt", "ok",
                         "账本与抑制表可读"))

    # --- 未知回执（indeterminate） ---
    indeterminate = [rec for rec in ledger_rows
                     if _text(rec.get("result")) == "indeterminate"
                     and _belongs(_text(rec.get("campaign")), run_id)]
    for rec in indeterminate:
        key = _text(rec.get("ref")) or f"{rec.get('ts')}|{rec.get('target')}"
        ref = _text(rec.get("ref"))
        add(_incident(
            run_id, "indeterminate_external_action", key,
            detail=(f"动作结果未知：{rec.get('channel')}:{rec.get('action')} → "
                    f"{rec.get('target')}（可能已发出，禁止自动重试）"),
            severity="blocking",
            recovery=("人工到平台后台核对这条是否已发；"
                      f"mkt ledger resolve {ref or '<ref>'} --result "
                      "committed|failed --by <谁> --note <依据>，"
                      "再 mkt grow resume --after-reconciliation"),
            next_command=(f"mkt ledger resolve {ref} --result committed "
                          "--by <谁> --note <平台后台截图/链接>"
                          if ref else "人工核对账本记录缺少 ref 的那条"),
            evidence={"ref": ref, "target": _text(rec.get("target")),
                      "channel": _text(rec.get("channel")),
                      "action": _text(rec.get("action")),
                      "ts": _text(rec.get("ts"))},
            detected_at=now or _text(rec.get("ts")) or _now()))
    rows.append(_row(
        "indeterminate_external_action",
        "blocked" if indeterminate else "ok",
        (f"{len(indeterminate)} 条未知回执待人工裁决" if indeterminate
         else "没有未裁决的外部动作"),
        event_ids=by_kind.get("indeterminate_external_action", [])))

    # --- 授权 / 账号 ---
    from core.execution_policy import get_policy
    policy = None
    policy_error = None
    try:
        policy = get_policy(data_dir)
    except Exception as exc:  # noqa: BLE001
        policy_error = str(exc)
    actions = [str(a) for a in data.get("actions") or []]
    account = _text((data.get("guards") or {}).get("account_id"))
    policy_problem = None
    if policy_error:
        policy_problem = f"授权文件读不了：{policy_error}"
    elif not isinstance(policy, dict) or not policy:
        policy_problem = "没有常驻授权：真实写会被拒"
    elif policy.get("revoked"):
        policy_problem = "授权已被撤销"
    else:
        expires_at = _text(policy.get("expires_at"))
        expiry = None
        if expires_at:
            try:
                expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            except ValueError:
                expiry = None
        if expiry is not None:
            current = datetime.now(expiry.tzinfo) if expiry.tzinfo else datetime.now()
            if current >= expiry:
                policy_problem = f"授权已过期：{expires_at}"
        if not policy_problem:
            allowed = {str(a) for a in policy.get("allow_actions") or []}
            missing = [a for a in actions if a not in allowed]
            if missing:
                policy_problem = "授权未覆盖动作：" + "、".join(missing)
    if policy_problem:
        add(_incident(
            run_id, "account_or_policy", "policy",
            detail=policy_problem, severity="blocking",
            recovery=("重新确认授权账号与身份后由人重新授权；"
                      "不要用旧的批准继续真实写"),
            next_command=('mkt policy enable --by "$USER" --actions '
                          + ",".join(sorted(actions or ["x:reply"]))
                          + " --days 30"),
            evidence={"status": data.get("status"), "actions": actions},
            detected_at=now or _now()))
        rows.append(_row("account_or_policy", "blocked", policy_problem,
                         event_ids=by_kind["account_or_policy"]))
    else:
        expiry = _text(policy.get("expires_at")) if isinstance(policy, dict) else ""
        rows.append(_row("account_or_policy", "ok",
                         f"授权有效（到期：{expiry or '长期'}）"))

    # --- 登录 / 浏览器（只有显式探测才下结论） ---
    channels = [str(c) for c in data.get("channels") or []]
    login_state = None
    if login_probe is not None and channels:
        login_state = _login_state(channels[0], login_probe)
        status = _text(login_state.get("status"))
        if status == "logged_out":
            add(_incident(
                run_id, "browser_unavailable", f"login:{channels[0]}",
                detail=f"{channels[0]} 浏览器登录态缺失，真实写已停",
                severity="blocking",
                recovery=(f"在调试 Chrome 里登录 {channels[0]} 后重跑 "
                          "mkt grow doctor，再恢复"),
                next_command="mkt grow doctor",
                evidence=login_state, detected_at=now or _now()))
        elif status == "cdp_unavailable":
            add(_incident(
                run_id, "browser_unavailable", "cdp",
                detail="调试浏览器不可用：" + _text(login_state.get("error")),
                severity="blocking" if data.get("go") else "warning",
                recovery=("重启调试 Chrome，重新做账号身份证明后再恢复；"
                          "读数标记降级，不伪造 0"),
                next_command="./launch.command",
                evidence=login_state, detected_at=now or _now()))
        elif status == "unknown":
            add(_incident(
                run_id, "browser_unavailable", "login-unknown",
                detail="登录态未确认：" + _text(login_state.get("error")),
                severity="warning",
                recovery="先确认调试浏览器停在该站点并已登录",
                next_command="mkt grow doctor",
                evidence=login_state, detected_at=now or _now()))
        browser_ids = by_kind.get("browser_unavailable", [])
        rows.append(_row(
            "browser_unavailable", "blocked" if browser_ids else "ok",
            (login_state.get("status") or "unknown")
            + ("：" + _text(login_state.get("error"))
               if login_state.get("error") else ""),
            event_ids=browser_ids))
    else:
        rows.append(_row("browser_unavailable", "unknown",
                         "未现场探测登录态（mkt grow doctor 或 incident --list --probe-login）"))

    # --- 读数 ---
    readings = _readings_state(data)
    if readings["latest_error"]:
        add(_incident(
            run_id, "readings_degraded", "reading-error",
            detail=(f"{readings['latest_error_day']} 读数失败："
                    f"{readings['latest_error']}；缺数写取不到，不伪造 0"),
            severity="warning",
            recovery=("恢复读数后核对；读数失败时缺数写取不到，不伪造 0；"
                      "必要时先只做不受读数约束的低风险活动"),
            next_command="mkt grow doctor",
            evidence={"error": readings["latest_error"],
                      "day": readings["latest_error_day"]},
            detected_at=now or _now()))
        rows.append(_row("readings_degraded", "warn",
                         f"读数失败：{readings['latest_error'][:80]}",
                         event_ids=by_kind["readings_degraded"]))
    elif (data.get("measurement") or {}).get("readers") and not readings["reading_days"]:
        add(_incident(
            run_id, "readings_degraded", "no-reading",
            detail="配置了读数账号但还没有任何有效读数；缺数不写 0",
            severity="warning",
            recovery="先跑 tick 读数；失败时保持取不到，不伪造 0",
            next_command="mkt grow doctor",
            evidence=readings, detected_at=now or _now()))
        rows.append(_row("readings_degraded", "warn", "还没有有效读数",
                         event_ids=by_kind["readings_degraded"]))
    else:
        rows.append(_row("readings_degraded", "ok",
                         f"{readings['reading_days']}/{max(1, readings['days'])} 天有读数"))

    # --- 供给 ---
    supply = _supply_state(run, data_dir, data, today)
    if supply["gap"] or supply["stale"]:
        add(_incident(
            run_id, "supply_shortage", "gap" if supply["gap"] else "stale",
            detail=(f"未来供给缺口 {supply['gap']} 条"
                    + (f"，另有 {supply['stale']} 条过期未发" if supply["stale"] else "")
                    + "；不用旧文案填补"),
            severity="warning",
            recovery="按需求单生产新内容，过审后 mkt grow stage 入队",
            next_command=f"mkt grow briefs {run_id}",
            evidence=supply, detected_at=now or _now()))
        rows.append(_row("supply_shortage", "warn", supply["note"] or "供给不足",
                         event_ids=by_kind["supply_shortage"]))
    else:
        rows.append(_row("supply_shortage", "ok", "未来供给充足"))

    # --- 重复启动 ---
    try:
        lock = grow_lock.lock_status(Path(run.path))
    except Exception as exc:  # noqa: BLE001
        lock = {"held": None, "note": str(exc)}
    if lock.get("held") is True:
        add(_incident(
            run_id, "duplicate_instance", "lock",
            detail="另一实例正在执行（单实例锁被占用）；本实例不执行",
            severity="warning",
            recovery=("另实例不执行、但必须可被识别与管理：确认它在跑什么；"
                      f"要接管先 mkt grow pause {run_id}，停稳后再 resume"),
            next_command=f"mkt grow pause {run_id}",
            evidence=lock, detected_at=now or _now()))
        rows.append(_row("duplicate_instance", "warn",
                         "另一实例持锁运行中",
                         event_ids=by_kind["duplicate_instance"]))
    elif lock.get("held") is None:
        rows.append(_row("duplicate_instance", "unknown",
                         lock.get("note") or "锁状态未知"))
    else:
        rows.append(_row("duplicate_instance", "ok", "单实例锁空闲"))

    # --- 时区 ---
    windows = data.get("windows") if isinstance(data.get("windows"), dict) else {}
    audience = _text(windows.get("audience")) or "us-west"
    iana = _text(windows.get("iana"))
    zone_ok = audience in tw.AUDIENCES
    if zone_ok and iana:
        zone_ok = tw.zone_for(audience, iana) is not None
    if not zone_ok:
        add(_incident(
            run_id, "timezone_switch", f"tz:{audience}",
            detail=f"窗口时区不可用：audience={audience!r}, iana={iana!r}",
            severity="blocking",
            recovery=("用 RunSpec 的 IANA 时区重算窗口（不要用本机时区顶替），"
                      "并校验时间戳与日配额"),
            next_command="mkt grow launch <id> --audience us-west ...",
            evidence={"audience": audience, "iana": iana,
                      "host_timezone": datetime.now().astimezone().tzinfo.__str__()},
            detected_at=now or _now()))
        rows.append(_row("timezone_switch", "blocked",
                         "窗口时区不可用",
                         event_ids=by_kind["timezone_switch"]))
    else:
        resolved = tw.audience_iana(audience, iana)
        rows.append(_row("timezone_switch", "ok",
                         f"窗口按 IANA {resolved} 计算",
                         evidence={"audience": audience, "iana": resolved}))

    return {"run": run_id, "rows": rows, "incidents": incidents,
            "blocking": sum(1 for i in incidents
                            if i["severity"] == "blocking"),
            "has_pending_external_effect": bool(indeterminate),
            "login_state": login_state}

def list_incidents(data_dir, run_path=None, *, run_id: str = "",
                   on: Optional[str] = None,
                   login_probe: Optional[Callable[[str], Dict[str, Any]]] = None,
                   now: Optional[str] = None) -> Dict[str, Any]:
    scan = _scan(data_dir, run_path, run_id, on=on,
                 login_probe=login_probe, now=now)
    return {"run": scan["run"], "incidents": scan["incidents"],
            "count": len(scan["incidents"]), "blocking": scan["blocking"],
            "has_pending_external_effect": scan["has_pending_external_effect"]}

def diagnose(data_dir, run_path=None, *, run_id: str = "",
             on: Optional[str] = None,
             login_probe: Optional[Callable[[str], Dict[str, Any]]] = None,
             now: Optional[str] = None) -> Dict[str, Any]:
    scan = _scan(data_dir, run_path, run_id, on=on,
                 login_probe=login_probe, now=now)
    return {"run": scan["run"], "rows": scan["rows"],
            "blocking": scan["blocking"], "incidents": scan["incidents"]}

def _last_updated(data: Dict[str, Any], run_path: Path) -> str:
    stamps: List[str] = []
    for row in data.get("history") or []:
        if isinstance(row, dict) and row.get("at"):
            stamps.append(_text(row["at"]))
    for row in data.get("decisions") or []:
        if isinstance(row, dict) and row.get("at"):
            stamps.append(_text(row["at"]))
    heartbeat = (data.get("heartbeat") or {}).get("last_tick")
    if heartbeat:
        stamps.append(_text(heartbeat))
    stamps = [s for s in stamps if s]
    if stamps:
        return max(stamps)
    try:
        return datetime.fromtimestamp(
            Path(run_path).stat().st_mtime).isoformat(timespec="seconds")
    except OSError:
        return ""

def _quota_remaining(data_dir, data: Dict[str, Any], on: str) -> Dict[str, Any]:
    from core import grow_schedule as gs
    from core.ledger import Ledger
    run_id = _text(data.get("id"))
    week = gs.week_start_of(on, _text(data.get("started")) or on)
    daily = gs.split_week(int((data.get("quota") or {}).get("actions_per_week") or 0),
                          week, (data.get("quota") or {}).get("action_weights"))
    today_quota = daily.get(on, {})
    used: Dict[str, int] = {}
    try:
        for rec in Ledger(Path(data_dir) / "ledger.jsonl").all():
            if _text(rec.get("result")) != "committed":
                continue
            if not _belongs(_text(rec.get("campaign")), run_id):
                continue
            if _text(rec.get("ts"))[:10] != on:
                continue
            action = _text(rec.get("action")) or "?"
            used[action] = used.get(action, 0) + 1
    except Exception:  # noqa: BLE001 账本坏了由告警负责，这里不崩
        used = {}
    planned = sum(int(v) for v in today_quota.values())
    done = sum(used.values())
    return {"date": on, "planned": planned, "used": done,
            "remaining": max(0, planned - done), "by_action": today_quota,
            "used_by_action": used}

def _data_coverage(data_dir, data: Dict[str, Any]) -> Dict[str, Any]:
    readings = _readings_state(data)
    source = False
    try:
        from core import outcome_layers
        source = bool(outcome_layers.has_authorized_imports(
            Path(data_dir), run_id=_text(data.get("id"))))
    except Exception:  # noqa: BLE001
        source = False
    return {"reading_days": readings["reading_days"],
            "telemetry_days": readings["days"],
            "product_event_source": source,
            "note": ("业务事件源未接入：激活只报 unknown，不写 0" if not source
                     else "业务事件源已接入")}

def delegation_block(*, run_id, canonical_status, next_actor, next_action,
                     blocked_code, result_ref, scope, recovery_entry, gaps=0):
    """C-01-Lite 最小委托投影：八个字段 + 一句边界。只投影，不改状态。"""
    mapped = _DELEGATION_STATE.get(str(canonical_status or ""), "BLOCKED")
    if mapped == "READY" and int(gaps or 0):
        mapped = "PARTIAL"
    return {
        "task_id": str(run_id or ""),
        "task_state": mapped,
        "next_actor": str(next_actor or ""),
        "next_required_action": str(next_action or ""),
        "blocked_reason_code": blocked_code,
        "result_ref": result_ref,
        "authorization_scope": scope,
        "recovery_entry": recovery_entry,
        "delegation_boundary": ("投影只说明这次运行推进到哪一步；DELIVERED 不等于"
                                "获得用户或收入，L3 UNKNOWN 不等于 0"),
    }

def task_result_block(*, run_id, canonical_status, next_actor, next_action,
                      next_command, blocked_code, artifacts, goal_status=None,
                      data_coverage=None, gaps=0, quota_remaining=None):
    """Project shared business status while keeping operational and outcome gaps separate."""
    canonical = _text(canonical_status)
    if canonical == "completed":
        status = "completed"
    elif canonical == "cancelled":
        status = "unable_to_complete"
    elif canonical == "draft":
        status = "waiting_external"
    elif canonical in ("ready_to_arm", "paused", "needs_attention"):
        status = "needs_decision"
    elif blocked_code in ("REVIEW_REQUIRED", "INDETERMINATE_EXTERNAL_ACTION"):
        status = "needs_decision"
    elif blocked_code in ("AUTH_REQUIRED", "INPUT_REQUIRED", "RATE_LIMITED", "STALE_SOURCE"):
        status = "waiting_external"
    elif blocked_code:
        status = "unable_to_complete"
    elif int(gaps or 0):
        status = "partial_result"
    else:
        status = "running"

    completed = []
    used = int((quota_remaining or {}).get("used") or 0)
    if used:
        completed.append(
            "Confirmed %d operational action(s); this does not establish growth or activation." % used)
    if len(artifacts) > 1:
        completed.append("Operational result artifacts are available for review.")
    if canonical == "completed":
        completed.append("The growth run completed; business outcomes remain separately observed.")
    observations = ["Current growth-run state: %s." % (canonical or "unknown")]
    coverage = data_coverage if isinstance(data_coverage, dict) else {}
    if coverage.get("note"):
        observations.append(str(coverage["note"]))
    goal = goal_status if isinstance(goal_status, dict) else {}
    if goal.get("note"):
        observations.append(str(goal["note"]))

    missing = []
    if blocked_code:
        missing.append({
            "code": str(blocked_code),
            "detail": str(next_action or "Resolve the operations blocker."),
            "scope": "external_action" if blocked_code == "INDETERMINATE_EXTERNAL_ACTION"
                     else "operations",
            "blocking": True,
        })
    if coverage and not coverage.get("product_event_source"):
        missing.append({
            "code": "PRODUCT_EVENT_SOURCE_MISSING",
            "detail": str(coverage.get("note") or
                          "Product events are unavailable; activation and retention stay unknown."),
            "scope": "activation_retention",
            "blocking": False,
        })
    if int(gaps or 0):
        missing.append({
            "code": "CONTENT_SUPPLY_GAP",
            "detail": "%d content supply gap(s) remain; stale content is not reused automatically." % int(gaps),
            "scope": "content_supply",
            "blocking": False,
        })
    action = {
        "kind": "command" if _text(next_command) else "instruction",
        "description": str(next_action or "Inspect the growth run status."),
        "requires_user": next_actor == "human" or status == "needs_decision",
    }
    if _text(next_command):
        action["command"] = _text(next_command)
    return {
        "schema": "ovo.task-result/1",
        "task_id": str(run_id or ""),
        "product": "growovo",
        "status": status,
        "completed": completed,
        "observations": observations,
        "evidence_refs": list(artifacts),
        "missing_conditions": missing,
        "next_actions": [action],
        "user_decision_required": status == "needs_decision",
        "resume_ref": str(run_id or ""),
    }

def explain_status(data_dir, run_path=None, *, run_id: str = "",
                   on: Optional[str] = None,
                   login_probe: Optional[Callable[[str], Dict[str, Any]]] = None,
                   now: Optional[str] = None) -> Dict[str, Any]:
    """状态解释：canonical 状态 + C-01 字段 + 下一步命令。只读。"""
    from core.grow_v2 import GrowRunV2

    data_dir = Path(data_dir)
    run, data = _load_run(data_dir, run_path, run_id)
    on = on or _today()
    scan = _scan(data_dir, run.path, on=on,
                 login_probe=login_probe, now=now)
    incidents = scan["incidents"]
    blocking = [i for i in incidents if i["severity"] == "blocking"]
    pending = scan["has_pending_external_effect"]
    indeterminate = [i for i in incidents
                     if i["kind"] == "indeterminate_external_action"]
    status = _text(data.get("status"))
    if status in ("paused", "cancelled"):
        ux_state = "BLOCKED"
    elif blocking:
        ux_state = "BLOCKED"
    elif status == "draft":
        ux_state = "NEEDS_INPUT"
    elif status == "ready_to_arm":
        ux_state = "NEEDS_INPUT"
    elif status == "needs_attention":
        ux_state = "NEEDS_REVIEW"
    elif status == "completed":
        ux_state = "DELIVERED"
    else:
        ux_state = "READY"
    next_actor = "none" if status == "completed" else (
        "system" if status == "active" and not blocking and not pending
        else "human")
    try:
        goal_status = GrowRunV2._goal_progress(data, data_dir)
    except Exception:  # noqa: BLE001
        goal_status = {"metric": (data.get("goal") or {}).get("metric"),
                       "current": None, "note": "目标进度读取失败"}
    artifacts = [str(run.path)]
    preview = Path(data_dir) / "grow" / _text(data.get("id")) / "start-preview.json"
    if preview.is_file():
        artifacts.append(str(preview))
    cards = Path(data_dir) / "grow" / _text(data.get("id")) / "cards"
    if cards.is_dir():
        artifacts.extend(str(p) for p in sorted(cards.glob("*"))[-4:])
    run_id = _text(data.get("id"))
    if indeterminate:
        incident = indeterminate[0]
        blocked_code = "INDETERMINATE_EXTERNAL_ACTION"
        next_action = (f"先核对平台回执 {incident['event_id']}，再恢复："
                       f"mkt grow resume {run_id} --after-reconciliation "
                       f"{incident['event_id']} --by <operator>")
        next_command = (f"mkt grow resume {run_id} --after-reconciliation "
                        f"{incident['event_id']} --by <operator>")
    elif blocking:
        incident = blocking[0]
        blocked_code = incident["error_code"]
        next_action = f"{incident['title']}：{incident['recovery']}"
        next_command = incident["next_command"]
    elif status in ("ready_to_arm", "draft"):
        blocked_code = "AUTH_REQUIRED" if status == "ready_to_arm" else "INPUT_REQUIRED"
        next_action = ("人工确认授权范围与配额后开闸（向导不会替你开）"
                       if status == "ready_to_arm"
                       else "先补齐登录/授权/身份，再 arm")
        next_command = (f"mkt grow arm {run_id}" if status == "ready_to_arm"
                        else "mkt grow doctor")
    elif status in ("paused", "needs_attention"):
        blocked_code = "REVIEW_REQUIRED"
        next_action = "人工确认后恢复：mkt grow resume <id> --by <operator> --note <处理说明>"
        next_command = f"mkt grow resume {run_id} --by <operator> --note <处理说明>"
    elif pending:
        blocked_code = "INDETERMINATE_EXTERNAL_ACTION"
        next_action = "有未裁决的外部动作：先 mkt grow incident <id> --list"
        next_command = f"mkt grow incident {run_id} --list"
    else:
        blocked_code = None
        decisions = [d for d in data.get("decisions") or []
                     if isinstance(d, dict) and d.get("on") == on]
        if not decisions and status == "active":
            next_action = "今天还没有决定：默认继续（mkt grow decide <id> --action continue）"
            next_command = f"mkt grow decide {run_id} --action continue"
        elif status == "active":
            next_action = "无需动作：调度器下一轮继续；先看日卡再决定"
            next_command = f"mkt grow tick {run_id}"
        else:
            next_action = status
            next_command = f"mkt grow status {run_id}"
    coverage = _data_coverage(data_dir, data)
    quota = _quota_remaining(data_dir, data, on)
    supply_gaps = len((data.get("supply_state") or {}).get("gap_reasons") or [])
    task_res = task_result_block(
        run_id=run_id, canonical_status=status, next_actor=next_actor,
        next_action=next_action, next_command=next_command, blocked_code=blocked_code,
        artifacts=artifacts, goal_status=goal_status, data_coverage=coverage,
        gaps=supply_gaps, quota_remaining=quota)
    c01_bundle = None
    try:
        from core.domains.business.contracts import export_c01_from_task_result
        arm_info = data.get("arm") if isinstance(data.get("arm"), dict) else {}
        auth_ref = str(arm_info.get("authorization_ref") or arm_info.get("approved_by") or (f"arm:{run_id}" if data.get("go") else ""))
        acct_id = str((data.get("guards") or {}).get("account_id") or "")
        c01_bundle = export_c01_from_task_result(
            task_res,
            campaign=run_id,
            account_refs=[acct_id] if acct_id else (),
            authorization_ref=auth_ref,
            workspace_id=str(data_dir),
        )
    except Exception:  # noqa: BLE001 - optional when ovo_acceptance is absent
        c01_bundle = None
    payload = {
        "schema": "growovo.status-explain/1",
        "run": run_id,
        "canonical_status": status,
        "ux_state": ux_state,
        "go": bool(data.get("go")),
        "next_actor": next_actor,
        "next_required_action": next_action,
        "next_command": next_command,
        "blocked_reason_code": blocked_code,
        "delegation": delegation_block(
            run_id=run_id, canonical_status=status, next_actor=next_actor,
            next_action=next_action, blocked_code=blocked_code,
            result_ref=(artifacts[0] if artifacts else None),
            scope={"actions": (data.get("quota") or {}).get("actions")
                   if isinstance(data.get("quota"), dict) else None,
                   "account_id": str((data.get("guards") or {}).get("account_id") or "")},
            recovery_entry=(next_command if status in ("paused", "needs_attention", "cancelled")
                            else None),
            gaps=supply_gaps),
        "task_result": task_res,
        "last_updated_at": _last_updated(data, run.path),
        "has_pending_external_effect": bool(pending),
        "artifact_refs": artifacts,
        "goal_status": goal_status,
        "quota_remaining": quota,
        "observation_window": {
            "start": (data.get("goal") or {}).get("starts"),
            "end": (data.get("goal") or {}).get("ends"),
            "days": (data.get("goal") or {}).get("window_days"),
            "days_observed": len((data.get("telemetry") or {}).get("days") or {}),
        },
        "data_coverage": coverage,
        "incidents": incidents,
        "faults": scan["rows"],
        "checks": [{"name": row["code"], "state": row["state"],
                    "detail": row["detail"], "fix": row["recovery"]}
                   for row in scan["rows"]],
    }
    if c01_bundle is not None:
        payload["c01_bundle"] = c01_bundle
    return payload
