"""Start-plan construction, application and rendering"""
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

def build_start_plan(data_dir, *, facts_path, goal_id: str,
                     run_id: str = "", target: Optional[float] = None,
                     channels: Sequence[str] = ("email",),
                     actions: Sequence[str] = ("message",),
                     actions_per_week: int = DEFAULT_ACTIONS_PER_WEEK,
                     account: str = "", handle: str = "",
                     audience: str = "us-west", owner: str = "",
                     started: str = "", schedule: str = "foreground",
                     delivery: str = "local", email_owner: str = "",
                     email_authorized: bool = False,
                     source_systems: Sequence[str] = (),
                     login_probe: Optional[Callable[[str], Dict[str, Any]]] = None,
                     now: Optional[str] = None) -> Dict[str, Any]:
    """只读地算出九步计划；不写 run、不装调度、不发送。"""
    data_dir = Path(data_dir)
    channels = [str(c) for c in (channels or []) if _text(c)]
    actions = [str(a) for a in (actions or []) if _text(a)]
    source_systems = [str(s) for s in (source_systems or []) if _text(s)]
    run_id = _text(run_id)
    facts_state = _facts_state(facts_path)
    facts = facts_state.get("facts") if facts_state.get("ok") else {}
    if not run_id:
        product = (facts or {}).get("product") or {}
        run_id = (f"{_slug(product.get('name') or 'grow')}-"
                  f"{_today().replace('-', '')}")
    actions_list = ([f"{channels[0]}:{actions[0]}"]
                    if channels and actions else [])
    allowed_actions = _channel_actions(channels[0]) if channels else set()
    bad_actions = [a for a in actions
                   if allowed_actions and a not in allowed_actions]
    policy_state = _policy_state(data_dir, actions_list, account)
    identity_state = _identity_state(data_dir, account, policy_state)
    login_state = _login_state(channels[0] if channels else "", login_probe)
    delivery_state = delivery_plan(run_id, mode=delivery, owner=email_owner,
                                   email_authorized=email_authorized)
    risk = _risk_block(facts or {}, channels, actions, int(actions_per_week),
                       audience)
    preview = _preview_candidates(facts or {}, audience)

    steps: List[Dict[str, Any]] = []
    missing: List[str] = []
    blocking_issues: List[Dict[str, Any]] = []

    def record(issue: str, code: Optional[str] = None):
        if code:
            blocking_issues.append({"issue": issue, "code": code})

    # 1 doctor
    if not facts_state.get("ok"):
        missing.append("product_facts")
        steps.append(_step("doctor", "needs_input",
                           facts_state.get("detail", "事实包不可用"),
                           facts_state.get("fix", ""), blocking=True,
                           code="INPUT_REQUIRED"))
        record("facts", "INPUT_REQUIRED")
    elif bad_actions:
        steps.append(_step(
            "doctor", "needs_review",
            "渠道不支持的动作：" + "、".join(bad_actions),
            f"{channels[0]} 支持：" + "、".join(sorted(allowed_actions)),
            blocking=True, code="UNSUPPORTED_SCOPE"))
        record("scope", "UNSUPPORTED_SCOPE")
    elif not policy_state.get("ok"):
        steps.append(_step("doctor", "blocked",
                           policy_state.get("detail", "授权不可用"),
                           policy_state.get("fix", ""), blocking=True,
                           code=policy_state.get("code")))
        record("policy", policy_state.get("code"))
    elif login_state.get("status") in ("logged_out",):
        steps.append(_step(
            "doctor", "needs_input",
            f"{login_state.get('channel')} 未登录：真实写会被停",
            f"在调试 Chrome 里登录 {login_state.get('channel')} 后重跑 "
            "mkt grow doctor", blocking=True, code="AUTH_REQUIRED"))
        record("login", "AUTH_REQUIRED")
    elif login_state.get("status") == "cdp_unavailable":
        steps.append(_step(
            "doctor", "needs_input",
            "调试浏览器未连接：" + _text(login_state.get("error")),
            "先运行 ./launch.command 启动调试 Chrome，再重跑 mkt grow doctor",
            blocking=True, code="AUTH_REQUIRED"))
        record("browser", "AUTH_REQUIRED")
    elif policy_state.get("identity_ok") is False:
        steps.append(_step("doctor", "needs_review",
                           policy_state.get("detail", "账号身份未就绪"),
                           policy_state.get("fix", ""), blocking=True,
                           code="REVIEW_REQUIRED"))
        record("identity", "REVIEW_REQUIRED")
    elif not identity_state.get("ok"):
        steps.append(_step("doctor", "needs_review",
                           identity_state.get("detail", "身份未就绪"),
                           identity_state.get("fix", ""), blocking=True,
                           code=identity_state.get("code")))
        record("identity", identity_state.get("code"))
    else:
        login_note = ("；该渠道不需要浏览器登录态"
                      if login_state.get("status") == "not_applicable" else "")
        steps.append(_step("doctor", "ok",
                           "工作区、事实包、授权与登录态体检通过" + login_note,
                           "确认凭据与权限清单"))

    # 2 credentials
    if bad_actions:
        steps.append(_step("credentials", "needs_review",
                           "动作不在渠道能力范围内：" + "、".join(bad_actions),
                           f"{channels[0]} 支持：" + "、".join(sorted(allowed_actions)),
                           blocking=True, code="UNSUPPORTED_SCOPE"))
    elif not policy_state.get("ok"):
        missing.append("risk_policy")
        steps.append(_step("credentials", "blocked",
                           policy_state.get("detail", "缺少常驻授权"),
                           policy_state.get("fix", ""), blocking=True,
                           code=policy_state.get("code")))
    elif login_state.get("status") == "logged_out":
        steps.append(_step("credentials", "needs_input",
                           f"{login_state.get('channel')} 登录态缺失",
                           "登录后重跑 mkt grow doctor", blocking=True,
                           code="AUTH_REQUIRED"))
    elif login_state.get("status") in ("cdp_unavailable", "unknown"):
        steps.append(_step("credentials", "needs_input",
                           "登录态未确认：" + _text(login_state.get("error")),
                           "启动调试 Chrome 并登录后重跑 mkt grow doctor",
                           blocking=True, code="AUTH_REQUIRED"))
    else:
        steps.append(_step("credentials", "ok",
                           "授权覆盖动作：" + "、".join(actions_list),
                           "账号身份与授权账号一致后才能开闸"))

    # 3 identity
    identity_blocked = (not identity_state.get("ok")
                        or policy_state.get("identity_ok") is False)
    if identity_blocked:
        missing.append("verified_account")
        detail = (identity_state.get("detail") if not identity_state.get("ok")
                  else policy_state.get("detail"))
        fix = (identity_state.get("fix") if not identity_state.get("ok")
               else policy_state.get("fix"))
        code = (identity_state.get("code") if not identity_state.get("ok")
                else "REVIEW_REQUIRED")
        steps.append(_step("identity", "needs_review",
                           detail or "账号身份未证明", fix or "",
                           blocking=True, code=code))
    else:
        detail = identity_state.get("detail", "账号身份就绪")
        if policy_state.get("require_identity"):
            detail += "；授权要求真实发送前观测到同一账号"
        steps.append(_step("identity", "ok", detail,
                           "真实发送前仍会做一次账号身份观测（不接受自报）"))

    # 4 goal
    goal_ok = bool(_text(goal_id))
    if not goal_ok:
        missing.append("goal")
        steps.append(_step("goal", "needs_input", "还没有确认主目标",
                           "mkt grow start --goal awareness.followers ...",
                           blocking=True, code="INPUT_REQUIRED"))
    else:
        goal_step_state = "ok"
        goal_detail = f"主目标：{goal_id}"
        goal_next = "目标与指标来源已确认"
        if not facts_state.get("value_events"):
            missing.append("activation_definition")
            goal_step_state = "needs_review"
            goal_detail += "；没有激活事件定义（只能报告互动与执行结果，不显示激活=0）"
            goal_next = ("补 value_events（激活定义）或在 mkt grow events import "
                         "里声明授权来源")
        if not source_systems:
            missing.append("source_access")
            if goal_step_state == "ok":
                goal_step_state = "needs_review"
            goal_next = (goal_next + "；" if goal_step_state != "ok" else "") + \
                "业务事件源未声明：可先跑，但只报互动/执行结果"
        steps.append(_step("goal", goal_step_state, goal_detail, goal_next,
                           blocking=not goal_ok,
                           code="INPUT_REQUIRED" if not goal_ok else None))

    # 5 preview
    steps.append(_step("preview", "ok",
                       f"已生成 {len(preview)} 条离线候选预览（未入队、不可直发）",
                       "逐条人工看对象与内容；确认后再 mkt grow stage"))

    # 6 risk
    if not channels:
        steps.append(_step("risk", "needs_input", "还没有选择渠道",
                           f"加 --channels {_auto_hint()}（首次 live 只用可自主执行的渠道）",
                           blocking=True, code="INPUT_REQUIRED"))
    elif bad_actions:
        steps.append(_step(
            "risk", "needs_review",
            "渠道不支持的动作：" + "、".join(bad_actions),
            f"{channels[0]} 支持：" + "、".join(sorted(allowed_actions)),
            blocking=True, code="UNSUPPORTED_SCOPE"))
    elif risk["gated_channels"]:
        steps.append(_step("risk", "needs_review",
                           "渠道需要技术首跑确认：" + "、".join(risk["gated_channels"]),
                           f"当前可自主执行的渠道（{_auto_hint()}）；"
                           "其余先完成技术验证，平台风险仅提示",
                           blocking=True, code="UNSUPPORTED_SCOPE"))
        record("scope", "UNSUPPORTED_SCOPE")
    elif int(actions_per_week) < 1:
        steps.append(_step("risk", "needs_input", "配额必须 ≥1",
                           "加 --actions-per-week 1（最小配额起步）",
                           blocking=True, code="INPUT_REQUIRED"))
    else:
        steps.append(_step(
            "risk", "ok",
            f"风险与配额：{len(channels)} 个渠道、{int(actions_per_week)} 条/周、"
            f"单日上限 {risk['max_per_day']}、无自动扩量",
            "确认红线：" + ("、".join(risk["red_lines"]) or "（facts 未写）")))

    # 7 arm（永远等人）
    missing.append("required_human_review")
    steps.append(_step("arm", "pending_human",
                       "开闸必须由人显式执行；向导不会代签",
                       f"mkt grow arm {run_id}"))

    # 8 schedule
    schedule = _text(schedule or "foreground").lower()
    if schedule not in ("foreground", "scheduled"):
        steps.append(_step("schedule", "needs_input",
                           "模式只支持 foreground / scheduled",
                           "加 --schedule foreground 或 --schedule scheduled",
                           blocking=True, code="INPUT_REQUIRED"))
    else:
        loop_script = str(Path(data_dir) / "grow" / run_id / "run-loop.command")
        commands = ([loop_script, f"mkt grow daemon {run_id}"]
                    if schedule == "foreground"
                    else [f"mkt grow install {run_id}"])
        steps.append(_step("schedule", "ok",
                           ("前台常驻（Ctrl-C 停止）" if schedule == "foreground"
                            else "生成 launchd/crontab 文件，不自动加载"),
                           "；".join(commands)))

    # 9 delivery
    if delivery_state["mode"] == "email" and not delivery_state["email_authorized"]:
        steps.append(_step("delivery", "needs_review",
                           "日报默认本地文件；Email 发送未授权",
                           delivery_state["next_action"]))
    else:
        steps.append(_step("delivery", "ok",
                           f"日报模式：{delivery_state['mode']}（生成与发送分离）",
                           delivery_state["next_action"]))

    # 汇总状态：只有 blocking 步骤影响能否进入 ready_to_arm
    ux_state = "READY"
    for step in steps:
        if not step["blocking"]:
            continue
        if step["state"] == "blocked":
            ux_state = "BLOCKED"
            break
        if step["state"] == "needs_input" and ux_state != "BLOCKED":
            ux_state = "NEEDS_INPUT"
        elif step["state"] == "needs_review" and ux_state == "READY":
            ux_state = "NEEDS_REVIEW"
    blocked = next((i for i in blocking_issues if i["code"]), None)
    blocked_code = blocked["code"] if blocked else None
    can_apply = (facts_state.get("ok") and policy_state.get("ok")
                 and goal_ok and bool(channels) and not bad_actions
                 and not risk["gated_channels"]
                 and int(actions_per_week) >= 1)
    ready_to_arm = can_apply and ux_state == "READY"
    next_command, next_action = _next_for_plan(
        ux_state=ux_state, run_id=run_id, facts_state=facts_state,
        policy_state=policy_state, login_state=login_state,
        identity_state=identity_state, goal_ok=goal_ok,
        risk=risk, can_apply=can_apply, channels=channels,
        bad_actions=bad_actions)
    return {
        "schema": "growovo.start-plan/1",
        "generated_at": now or _now(),
        "data_dir": str(data_dir.resolve()),
        "run_id": run_id,
        "applied": False,
        "ux_state": ux_state,
        "can_apply": bool(can_apply),
        "ready_to_arm": bool(ready_to_arm),
        "blocked_reason_code": blocked_code,
        "missing": missing,
        "next_actor": "human",
        "next_required_action": next_action,
        "next_command": next_command,
        "steps": steps,
        "preview": preview,
        "risk": risk,
        "schedule": {
            "mode": schedule,
            "commands": ([str(Path(data_dir) / "grow" / run_id / "run-loop.command"),
                          f"mkt grow daemon {run_id}"]
                         if schedule == "foreground"
                         else [f"mkt grow install {run_id}"]),
            "files_only": schedule == "scheduled",
        },
        "delivery": delivery_state,
        "options": {
            "facts_path": str(Path(str(facts_path)).expanduser().resolve()),
            "goal_id": _text(goal_id),
            "run_id": run_id,
            "target": target,
            "channels": channels,
            "actions": actions,
            "actions_per_week": int(actions_per_week),
            "account": _text(account),
            "handle": _text(handle),
            "audience": _text(audience) or "us-west",
            "owner": _text(owner) or _text(email_owner),
            "started": _text(started) or _today(),
            "schedule": schedule,
            "delivery": delivery_state,
            "source_systems": source_systems,
        },
        "login_state": login_state,
        "policy_state": {k: v for k, v in policy_state.items() if k != "policy"},
    }

def _next_for_plan(*, ux_state: str, run_id: str, facts_state: Dict[str, Any],
                   policy_state: Dict[str, Any], login_state: Dict[str, Any],
                   identity_state: Dict[str, Any], goal_ok: bool,
                   risk: Dict[str, Any], can_apply: bool,
                   channels: Sequence[str] = (),
                   bad_actions: Sequence[str] = ()) -> Tuple[str, str]:
    if not facts_state.get("ok"):
        return (facts_state.get("fix", ""),
                facts_state.get("detail", "缺产品事实包"))
    if not channels:
        return (f"mkt grow start --channels {_auto_hint()} ...",
                "先选一个可自主执行的渠道（首次 live 只用一个）")
    if bad_actions:
        return ("mkt grow platforms",
                "渠道不支持这些动作：" + "、".join(bad_actions))
    if not policy_state.get("ok"):
        return (policy_state.get("fix", ""),
                policy_state.get("detail", "缺常驻授权"))
    if login_state.get("status") == "logged_out":
        channel = _text(login_state.get("channel"))
        return ("mkt grow doctor",
                f"在调试 Chrome 里登录 {channel} 后重跑 mkt grow doctor")
    if login_state.get("status") in ("cdp_unavailable", "unknown"):
        return ("mkt grow doctor",
                "启动调试 Chrome 并登录后重跑 mkt grow doctor")
    if not identity_state.get("ok"):
        return (identity_state.get("fix", ""),
                identity_state.get("detail", "账号身份未就绪"))
    if not goal_ok:
        return ("mkt grow start --goal awareness.followers ...",
                "确认主目标")
    if risk.get("gated_channels"):
        return ("mkt grow platforms",
                "这些渠道需要技术首跑确认：" + "、".join(risk["gated_channels"])
                + f"；可先使用 {_auto_hint()}，平台风险仅提示")
    if not can_apply:
        return ("mkt grow start --dry-run", "先补齐启动输入")
    if ux_state == "READY":
        return (f"mkt grow arm {run_id}",
                "人工确认授权范围与配额后开闸（向导不会替你开）")
    return ("mkt grow doctor", "先处理体检阻断项")

def apply_start_plan(plan: Dict[str, Any], data_dir=None,
                     *, dry_run: bool = False) -> Dict[str, Any]:
    """把计划落成 run：不 Arm、不发送、不联网；dry_run=True 只回显计划。"""
    from core.grow_v2 import GrowRunV2

    plan = dict(plan or {})
    if dry_run or plan.get("applied"):
        return dict(plan, applied=False, artifacts=plan.get("artifacts") or [])
    if not plan.get("can_apply"):
        raise RunbookError(plan.get("blocked_reason_code") or "INPUT_REQUIRED",
                           plan.get("next_required_action")
                           or "计划还不能落地：先补齐阻断项")
    options = dict(plan.get("options") or {})
    base = Path(data_dir or plan.get("data_dir") or ".")
    run_id = _text(options.get("run_id")) or plan["run_id"]
    path = run_path_for(base, run_id)
    if path.exists():
        raise RunbookError("INPUT_REQUIRED",
                           f"run {run_id!r} 已存在：先 mkt grow status {run_id}，"
                           "不要重复建")
    facts_state = _facts_state(options.get("facts_path"))
    if not facts_state.get("ok"):
        raise RunbookError("INPUT_REQUIRED",
                           facts_state.get("detail", "事实包不可用"))
    # 向导只建「计划」：不 arm、不执行。执行授权仍由 arm + 全部执行门禁负责，
    # 所以这里编译 RunSpec 而不走 launch 的 policy 预检（policy 状态已在步骤里
    # 单独判定；缺授权时 can_apply=False，根本到不了这里）。
    try:
        from core.grow_compile import compile_run
        spec = compile_run(
            run_id=run_id, facts=facts_state["facts"],
            goal_id=options["goal_id"], channels=list(options["channels"]),
            target=options.get("target"),
            actions_per_week=int(options.get("actions_per_week") or 7),
            started=options.get("started") or _today(),
            owner=options.get("owner") or "",
            account=options.get("account") or "",
            handle=options.get("handle") or "",
            audience=options.get("audience") or "us-west",
            actions=options.get("actions") or None,
            data_dir=base)
        spec["facts_ref"] = options["facts_path"]
    except Exception as exc:  # noqa: BLE001 编译失败给可行动的错误
        raise RunbookError("INPUT_REQUIRED",
                           f"启动计划编译失败：{type(exc).__name__}: {exc}") from exc
    GrowRunV2(path).save(spec)
    GrowRunV2._write_briefs(base, spec)

    run = GrowRunV2(path)
    data = run.load()
    data["go"] = False
    data["status"] = "ready_to_arm" if plan.get("ready_to_arm") else "draft"
    data["onboarding"] = {
        "schema": plan.get("schema"),
        "generated_at": plan.get("generated_at"),
        "ux_state": plan.get("ux_state"),
        "steps": [{k: step.get(k) for k in
                   ("name", "title", "state", "detail", "next_action")}
                  for step in plan.get("steps") or []],
        "preview_count": len(plan.get("preview") or []),
        "arm_required": True,
    }
    data["delivery"] = dict(plan.get("delivery") or {})
    data.setdefault("history", []).append({
        "at": _today(), "kind": "onboarding",
        "note": (f"向导建计划（{data['status']}）：九步完成，开闸仍需人工 "
                 f"mkt grow arm {run_id}")})
    run.save(data)
    preview_path = base / "grow" / run_id / "start-preview.json"
    preview_path.parent.mkdir(parents=True, exist_ok=True)
    preview_path.write_text(json.dumps({
        "run": run_id,
        "generated_at": plan.get("generated_at"),
        "preview": plan.get("preview") or [],
        "note": "预览不是队列：要发必须先人工确认对象与内容并 mkt grow stage",
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    artifacts = [str(path), str(preview_path)]
    schedule = (plan.get("schedule") or {}).get("mode") or "foreground"
    try:
        if schedule == "scheduled":
            installed = run.install(base, load=False)
            artifacts.extend([installed.get("path", ""),
                              installed.get("fallback", "")])
        else:
            artifacts.append(str(run.write_loop_script(base)))
    except Exception as exc:  # noqa: BLE001 调度文件失败不改变 run 状态
        artifacts.append(f"调度文件生成失败：{exc}")
    result = dict(plan, dry_run=False, applied=True, status=data["status"],
                  run_path=str(path), artifacts=[a for a in artifacts if a])
    return result

def render_start_plan(plan: Dict[str, Any]) -> str:
    lines = [f"# 启动向导 · {plan.get('run_id')}（{plan.get('ux_state')}）", ""]
    for index, step in enumerate(plan.get("steps") or [], 1):
        mark = _STATE_LABELS.get(step.get("state"), step.get("state"))
        lines.append(f"{index}. {step.get('title')}｜{mark}")
        lines.append(f"   {step.get('detail')}")
        if step.get("next_action"):
            lines.append(f"   下一步：{step['next_action']}")
    lines += ["", "## 首批 3 条候选预览（未入队、不可直发）"]
    for row in plan.get("preview") or []:
        lines.append(f"{row['index']}. [{row['formula']}] {row['target_hint']}")
        lines.append(f"   问题：{row['their_problem']}")
        lines.append(f"   价值：{row['why_we_help']}｜期望动作：{row['expected_action']}")
        lines.append(f"   写法：{row['draft_angle']}｜风险：{row['risk']}")
    risk = plan.get("risk") or {}
    lines += ["", "## 风险与配额",
              f"- {risk.get('note', '')}",
              f"- 周配额 {risk.get('actions_per_week')}｜单日上限 "
              f"{risk.get('max_per_day')}｜自动扩量 "
              f"{'开' if risk.get('auto_scale') else '关'}",
              f"- 红线：{'、'.join(risk.get('red_lines') or []) or '（facts 未写）'}"]
    lines += ["", "## 下一步", f"- {plan.get('next_required_action')}",
              f"- 命令：{plan.get('next_command')}"]
    if not plan.get("applied"):
        lines += ["", "（未写入：确认无误后加 --apply 建计划；开闸仍需 mkt grow arm）"]
    return "\n".join(lines)
