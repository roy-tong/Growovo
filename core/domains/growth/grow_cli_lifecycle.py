"""Grow lifecycle/execution commands, extracted from grow_cli."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def handle(args, *, act, path, _open, GrowErrors):
    from core.grow import GrowRun
    from core.domains.growth import grow_cli
    DATA = grow_cli.DATA
    _execution_go = grow_cli._execution_go
    _emit = grow_cli._emit

    if act == "start" and not getattr(args, "id", ""):
        # G-05 九步向导：不带 run id 的 mkt grow start；只建计划，不 Arming。
        from core import grow_runbook as rb
        channels = [c.strip() for c in (args.channels or "email").split(",")
                    if c.strip()]
        actions = [a.strip() for a in
                   (getattr(args, "wizard_action", "") or "message").split(",")
                   if a.strip()]
        plan = rb.build_start_plan(
            DATA, facts_path=args.facts, goal_id=args.goal,
            run_id=getattr(args, "run_id", "") or "",
            target=args.target, channels=channels, actions=actions,
            actions_per_week=int(args.actions_per_week or 7),
            account=getattr(args, "account", "") or "",
            handle=args.handle or "",
            audience=getattr(args, "audience", "") or "us-west",
            owner=args.owner or "", started=args.on or "",
            schedule=getattr(args, "schedule", "foreground") or "foreground",
            delivery=getattr(args, "delivery", "local") or "local",
            email_owner=getattr(args, "email_owner", "") or "",
            email_authorized=bool(getattr(args, "authorize_email", False)),
            source_systems=getattr(args, "source_system", []) or [])
        if getattr(args, "apply", False):
            try:
                result = rb.apply_start_plan(plan, DATA)
            except rb.RunbookError as exc:
                print(f"计划未创建（{exc.code}）：{exc}")
                return 2
            if getattr(args, "json", False):
                print(json.dumps(result, ensure_ascii=False, indent=1))
                return 0
            print(rb.render_start_plan(result))
            print(f"\n已建计划：{result['run_path']}｜status={result['status']}"
                  "｜go=False")
            print(f"下一步：mkt grow arm {result['run_id']}（必须由人显式执行）")
            return 0
        if getattr(args, "json", False):
            print(json.dumps(plan, ensure_ascii=False, indent=1))
            return 0
        print(rb.render_start_plan(plan))
        return 0

    if act == "start":
        channels = [c.strip() for c in
                    (args.channels or "x,email").split(",") if c.strip()]
        try:
            data = GrowRun.start(path, args.id, args.facts, args.goal, channels,
                                 target=args.target, window_days=args.window,
                                 started=args.on or None,
                                 actions_per_week=args.actions_per_week or 20,
                                 go=_execution_go(args), data_dir=DATA, owner=args.owner or "")
        except GrowErrors as exc:
            print(f"不能开始：{exc}")
            payload = getattr(exc, "payload", None)
            if payload:
                from core import procurement
                print(procurement.render(payload))
            return 2
        goal = data["goal"]
        print(f"闭环已建：{data['id']}（{data['started']} 起，渠道 {'、'.join(data['channels'])}）")
        print(f"  目标：{goal.get('target_text') or goal.get('metric')}"
              f"（基线 {goal.get('baseline')}）")
        print(f"  实跑开关 go={data['go']}（默认 live；仍需 mkt grow arm {data['id']} 开闸）")
        print(f"  暂存队列放 data/queues/{data['id']}-<名字>.json（campaign 用 {data['id']} 开头），"
              f"cron 每小时跑：mkt grow tick {data['id']}")
        print(f"  读数：每天一次 mkt x stats --handle <账号>（首周人工对数后加 --record）")
        return 0

    if act == "launch":
        from core.grow_v2 import GrowRunV2
        channels = [c.strip() for c in (args.channels or "x,email").split(",") if c.strip()]
        actions = [a.strip() for a in (getattr(args, "actions", "") or "").split(",") if a.strip()]
        probe = None
        if "x" in channels and not getattr(args, "skip_probe", False):
            def probe(spec):
                from core.session_gate import CDP_UNAVAILABLE, LOGGED_OUT, check_login
                login = check_login("x")
                if login.get("status") == LOGGED_OUT:
                    raise RuntimeError("X 浏览器登录态缺失：请在调试 Chrome 里登录 X 后重试（引擎只检测登录态，不管理账号）")
                if login.get("status") == CDP_UNAVAILABLE:
                    raise RuntimeError("调试 Chrome 未就绪：先运行 ./launch.command（X 读数依赖浏览器登录态）")
                from channels.x import read_stats
                readers = spec.get("measurement", {}).get("readers") or []
                handle = next((str(r.get("handle") or "") for r in readers
                               if r.get("metric") == "x_followers"), "")
                if not handle:
                    raise RuntimeError("启动预检需要 --handle <X账号>（或加 --skip-probe 只建计划）")
                stats = read_stats.read(handle, DATA / "shots" / "x-stats",
                                        log=lambda *a, **k: None, data_dir=DATA)
                return {"followers": stats.get("followers"),
                        "impressions": stats.get("impressions_yesterday")}
        try:
            result = GrowRunV2.launch(
                path, run_id=args.id, facts_path=args.facts, goal_id=args.goal,
                channels=channels, target=args.target, window_days=args.window,
                actions_per_week=args.actions_per_week, started=args.on or None,
                owner=args.owner or "", account=getattr(args, "account", "") or "",
                handle=getattr(args, "handle", "") or "",
                audience=getattr(args, "audience", "us-west") or "us-west",
                actions=actions or None, data_dir=DATA,
                probe=probe, skip_probe=getattr(args, "skip_probe", False))
        except GrowErrors as exc:
            print(f"不能启动：{exc}")
            payload = getattr(exc, "payload", None)
            if payload:
                from core import procurement
                print(procurement.render(payload))
            return 2
        run = result["run"]
        strategy = run.get("strategy") or {}
        auto = strategy.get("autonomous_channels") or []
        assisted = strategy.get("assisted_channels") or []
        print(f"闭环已启动：{run['id']}（{run['started']} 起，计划渠道 "
              f"{'、'.join(run['channels'])}；自主执行 {'、'.join(auto) or '无'}；"
              f"人工辅助 {'、'.join(assisted) or '无'}）")
        for line in result["summary"]:
            print(f"  {line}")
        for warn in result.get("warnings") or []:
            print(f"  ⚠ {warn}")
        print(f"  策略指纹 {run['strategy']['fingerprint']}｜"
              f"下一步：mkt grow arm {run['id']}")
        return 0

    if act in ("agent", "produce"):
        from core.grow_agent import AgentError
        from core.grow_lock import BusyRun
        try:
            run, raw = _open()
            if raw.get("schema") != "growovo.grow-run/2":
                raise V2Error("自动供给需要 v2 闭环")
            if act == "agent":
                result = run.configure_agent(enabled=not args.disable)
            else:
                result = run.produce(DATA, on=args.on or None, max_items=args.max_items)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            # 内容供给是“产出驱动”的命令：有拒绝且一条都没补进队列时，不能
            # 用 exit 0 让 cron/脚本误以为今天已经供上货。agent 开关命令不受影响。
            if act == "produce" and not result.get("added") and result.get("rejected"):
                return 1
            return 0
        except (V2Error, AgentError, BusyRun, FileNotFoundError) as exc:
            print(f"自动供给未完成：{exc}")
            payload = getattr(exc, "payload", None)
            if payload:
                from core import procurement
                print(procurement.render(payload))
            return 2

    if act == "briefs":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("briefs 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        briefs = run.briefs()
        if not briefs:
            print("（本闭环没有内容需求单）")
            return 0
        for brief in briefs:
            print(f"{brief['id']}（{brief['channel']}/{brief['action']}）："
                  f"每周 {brief.get('count_per_week')} 条"
                  f"｜公式 {brief.get('formula')}")
            print(f"  受众 {brief.get('audience')}｜上限 {brief.get('max_len')} 字符"
                  f"｜门 {'、'.join(brief.get('gates') or [])}")
        print(f"\n完整需求单：{DATA / 'grow' / args.id / 'briefs.md'}")
        return 0

    if act == "stage":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("stage 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        from core.grow_v2 import GrowRunV2
        try:
            items = GrowRunV2.load_drafts(args.from_file)
            result = run.stage(DATA, items, scheduled_for=args.date or None,
                               channel=args.channel or None,
                               action=args.queue_action or None,
                               window=args.window or "",
                               by=args.by or "agent",
                               resolve_target_text=bool(args.resolve_target),
                               strict=bool(args.strict))
        except GrowErrors as exc:
            print(f"不能暂存：{exc}")
            return 2
        supply = result.get("supply") or {}
        print(f"已暂存 {result['added']} 条 → {result['path']}"
              f"（队列共 {result['total']} 条）")
        print(f"  供给：已暂存 {supply.get('staged', 0)} 条"
              + (f"｜未来 {supply.get('horizon_days')} 天缺 {supply['gap']}"
                 if supply.get("gap") else "｜未来 3 天充足"))
        quality = result.get("quality") or {}
        if quality.get("average") is not None:
            print(f"  内容结构分：均值 {quality['average']}｜低于 55 的 {quality['low']} 条")
            if quality["low"]:
                print("  低分内容照发也可能有效，但先按 mkt grow formulas 重写更稳")
        return 0

    if act == "arm":
        from core import grow_runbook as rb
        path = DATA / "grow" / f"{args.id}.json"
        if not path.is_file():
            print(f"没有这个闭环：{path}")
            return 2
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not (args.by or "").strip():
            print("AUTH_REQUIRED：arm 必须带 --by <operator> 署名；"
                  "开闸是人的决定，Agent 不能自签")
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            from core.grow import GrowRun
            try:
                GrowRun(path).arm()
            except Exception as exc:  # noqa: BLE001 旧版兼容路径
                print(f"不能开闸：{exc}")
                return 2
            print(f"{args.id}（旧版闭环）已开闸；v1 不记录署名，建议迁移到 "
                  "mkt grow launch")
            return 0
        try:
            data = rb.arm_run(DATA, path, by=args.by)
        except rb.RunbookError as exc:
            print(f"不能开闸（{exc.code}）：{exc}")
            return 2
        except GrowErrors as exc:
            print(f"不能开闸：{exc}")
            return 2
        print(f"{args.id} 实跑已开闸（{data.get('armed_by')}）。"
              "急停随时可用：mkt pause --on '原因'（暂停闸优先于一切写操作）")
        observed = data.get("observed_account") or {}
        if observed:
            if observed.get("status") == "observed":
                print(f"  当前浏览器账号：{observed.get('handle') or '(no handle)'}"
                      f"（id={observed.get('user_id')}，{observed.get('channel')}）"
                      "；每次动作会重新探测并写入账本")
            else:
                print(f"  ⚠ 当前浏览器账号未能读取（{observed.get('reason') or 'unknown'}）；"
                      "真实动作会被 CDP 身份门禁挡住")
        return 0

    if act == "pause":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        try:
            data = run.pause(reason=args.reason or "", by=args.by or "")
        except GrowErrors as exc:
            print(f"不能暂停：{exc}")
            return 2
        print(f"{args.id} 已暂停：status={data.get('status')}"
              "｜下一轮 tick 不再选中任何条目；恢复用 mkt grow resume")
        return 0

    if act == "incident":
        from core import grow_runbook as rb
        path = DATA / "grow" / f"{args.id}.json"
        if not path.exists():
            print(f"没有这个闭环：{path}")
            return 2
        probe = None
        if getattr(args, "probe_login", False):
            from core import session_gate
            probe = session_gate.check_login
        report = rb.list_incidents(DATA, path, on=args.on or None,
                                   login_probe=probe)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=1))
        else:
            print(rb.render_incidents(report))
        return 0

    if act == "resume":
        from core import grow_runbook as rb
        path = DATA / "grow" / f"{args.id}.json"
        if not path.is_file():
            print(f"没有这个闭环：{path}")
            return 2
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("schema") != "growovo.grow-run/2":
            try:
                from core.grow import GrowRun
                data = GrowRun(path).resume(note=args.note or "",
                                            by=args.by or "")
            except Exception as exc:  # noqa: BLE001 旧版兼容路径
                print(f"不能恢复：{exc}")
                return 2
            print(f"{args.id} 已恢复（旧版闭环）：status={data.get('status')}")
            return 0
        try:
            result = rb.resume_run(
                DATA, path, by=args.by or "", note=args.note or "",
                after_reconciliation=getattr(args, "after_reconciliation", "")
                or "")
        except rb.RunbookError as exc:
            print(f"不能恢复（{exc.code}）：{exc}")
            return 2
        except GrowErrors as exc:
            print(f"不能恢复：{exc}")
            return 2
        if not result.get("resumed"):
            print(f"{args.id} 当前不需要恢复（status={result.get('status')}）")
            return 0
        print(f"{args.id} 已恢复：status={result['status']}"
              + (f"｜事件 {args.after_reconciliation} 已核对"
                 if getattr(args, "after_reconciliation", "") else "")
              + "（暂停闸与执行门照旧生效）")
        return 0

    if act == "tick":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") == "growovo.grow-run/2":
            summary = run.tick(DATA, on=args.on or None,
                               deliver=getattr(args, "deliver", False))
            if summary.get("skipped"):
                print(f"tick（{summary.get('on') or '今天'}）：跳过（{summary['skipped']}）")
                return 0
            readings = summary.get("readings") or {}
            supply = summary.get("supply") or {}
            published = sum(int(r.get("published") or 0) for r in summary.get("ran") or [])
            print(f"tick（{summary.get('on')}）：状态 {summary.get('status')}"
                  f"｜发布 {published} 条｜读数 粉丝 "
                  f"{readings.get('followers') if readings.get('followers') is not None else '取不到'}"
                  f" / 曝光 {readings.get('impressions') if readings.get('impressions') is not None else '取不到'}"
                  f"｜供给 已暂存 {supply.get('staged', 0)} 条"
                  + (f"（缺 {supply['gap']}）" if supply.get("gap") else ""))
            for r in summary.get("ran") or []:
                line = f"  {Path(r['queue']).name}：{r.get('records', 0)} 条"
                if r.get("error"):
                    line += f"｜⚠ {r['error']}"
                elif r.get("note"):
                    line += f"｜{r['note']}"
                print(line)
            weekly = summary.get("weekly")
            if weekly:
                print(f"  周结果单：第 {weekly.get('week')} 周 "
                      f"（{weekly.get('week_start')}~{weekly.get('week_end')}）"
                      f"发布 {weekly['published']['total']}")
            if summary.get("status") == "needs_attention":
                print("  有队列需要人工处理（needs_attention 不自动重试）。"
                      f"处理完恢复：mkt grow resume {args.id} "
                      "--by \"$USER\" --note '处理了什么'")
                return 3
            return 0
        summary = run.tick(DATA, on=args.on or None)
        if summary.get("skipped"):
            print(f"tick（{summary.get('on') or '今天'}）：跳过（{summary['skipped']}）")
            return 0
        print(f"tick（{summary.get('on')}）：跑了 {len(summary.get('ran') or [])} 个队列"
              f"｜状态 {summary.get('status')}")
        for r in summary.get("ran") or []:
            line = f"  {Path(r['queue']).name}：{r['records']} 条"
            if r.get("error"):
                line += f"｜⚠ {r['error']}"
            elif r.get("note"):
                line += f"｜{r['note']}"
            print(line)
        card = summary.get("card")
        if card:
            print(f"  周结果卡：第 {card['week']} 周（{card['start']}~{card['end']}）"
                  f"发布 {card['published']}｜日均曝光 {card['avg_daily_impressions']}"
                  f"｜新增粉丝 {card['new_followers']}（取不到=该日无读数）")
        if summary.get("status") == "needs_attention":
            print("  有队列需要人工处理（needs_attention 不自动重试）。"
                  f"查完最后一轮结果后恢复：mkt grow resume {args.id} "
                  "--by \"$USER\" --note '处理了什么'")
            return 3
        return 0

    if act == "daily":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("daily 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        card = run.daily(DATA, on=args.on or None)
        from core.grow_v2 import GrowRunV2
        print(GrowRunV2.render_daily(card))
        return 0

    if act == "decide":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("decide 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        try:
            result = run.decide(action=args.decision or "", note=args.note or "",
                                by=args.by or "", on=args.on or None,
                                dry_run=bool(getattr(args, "dry_run", False)),
                                data_dir=DATA)
        except GrowErrors as exc:
            print(f"不能记录决定：{exc}")
            return 2
        decision = result["decision"]
        if getattr(args, "json", False):
            print(json.dumps(result, ensure_ascii=False, indent=1))
            return 0
        print(f"已记录决定：{decision['action']}（{decision['on']}）")
        if decision.get("note"):
            print(f"  说明：{decision['note']}")
        proposal = result.get("proposal") or {}
        assessment = proposal.get("assessment") or {}
        if assessment:
            print(f"  口径：{assessment.get('wording') or assessment.get('analysis_mode')}")
        for line in proposal.get("rationale") or []:
            print(f"  理由：{line}")
        for change in decision.get("changes") or []:
            print(f"  调整：{change.get('detail') or change}")
        for item in decision.get("held") or []:
            change = item.get("change") or {}
            print(f"  待人审：{change.get('param')} → {change.get('to')}"
                  f"｜{item.get('detail') or ''}")
            if item.get("change_sha256"):
                print(f"    批准：mkt grow change approve {args.id} "
                      f"--change {item['change_sha256']} --by <谁> --apply")
        if decision.get("status") == "needs_review":
            print("  当前仍按旧策略运行：未批准前不改参数，也不停跑。")
        if getattr(args, "dry_run", False):
            print("  （dry-run：只出提案，未落盘）")
        return 0

    if act == "formulas":
        from core import grow_content
        print(grow_content.render_formulas())
        return 0

    return None
