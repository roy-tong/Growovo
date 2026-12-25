"""MCP tool dispatch handlers extracted from mcp_server.py (R14 modularization)."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def dispatch_tool(srv, name, args):
    """Execute one MCP tool using the host server module's live globals/helpers."""
    DATA = srv.DATA
    BASE = srv.BASE
    REGISTRY = srv.REGISTRY
    transports = srv.transports
    Ledger = srv.Ledger
    resolve_go = srv.resolve_go
    PlanNotApproved = srv.PlanNotApproved
    enforce_approval = srv.enforce_approval
    lint_plan = srv.lint_plan
    _text = srv._text
    _err = srv._err
    _tally = srv._tally
    _agent_escalation_error = srv._agent_escalation_error
    if name == "mkt_memory":
        from core.operations_memory import summarize
        return _text(summarize(
            Ledger(DATA / "ledger.jsonl").all(),
            campaign=args.get("campaign"),
            channel=args.get("channel"),
            minimum_confirmed=args.get("minimum_confirmed", 3),
        ))

    if name == "mkt_scorecard":
        from core import scorecard
        return _text(scorecard.build(DATA, campaign=args.get("campaign"), since=args.get("since")))

    if name == "mkt_optimize":
        from core import optimization, scorecard
        from core.operations_memory import summarize
        card = scorecard.build(DATA, campaign=args.get("campaign"))
        memory = summarize(Ledger(DATA / "ledger.jsonl").all(), campaign=args.get("campaign"),
                           channel=args.get("channel"),
                           minimum_confirmed=args.get("minimum_confirmed", 3))
        return _text(optimization.propose(card, memory=memory))

    if name == "mkt_workflow":
        from core import workflows
        action = str(args.get("action") or "").strip()
        workflow_id = args.get("workflow_id")
        if action == "list":
            return _text([
                {"id": row["workflow"]["id"], "version": row["workflow"].get("version"),
                 "channel": row["workflow"].get("channel"), "action": row["workflow"].get("action"),
                 "approval": row["approval"]}
                for row in workflows.list_workflows(DATA)
            ])
        if action in ("show", "lint"):
            if not workflow_id:
                raise ValueError(f"mkt_workflow {action} requires workflow_id")
            workflow = workflows.find_workflow(DATA, workflow_id)
            errors = workflows.lint(workflow)
            if action == "lint":
                return _text({"workflow_id": workflow_id, "errors": errors,
                              "status": "pass" if not errors else "fail"})
            return _text({"workflow": workflow, "approval": workflows.approval(DATA, workflow),
                          "errors": errors})
        if action == "status":
            return _text({"runs": [
                {"run_id": run.get("run_id"), "workflow_id": run.get("workflow_id"),
                 "status": run.get("status"), "stop_reason": run.get("stop_reason")}
                for run in workflows.list_runs(DATA, workflow_id)
            ]})
        raise ValueError("unknown workflow action")

    if name == "mkt_orchestrate":
        from core import orchestration
        plan = orchestration.orchestrate(args["product"], args["goal"], args["task"],
                                         audience=args.get("audience", ""), channel=args.get("channel", ""),
                                         motion=args.get("motion", ""))
        errors = orchestration.lint_orchestration(plan)
        plan["validation"] = {"ok": not errors, "errors": errors}
        plan["rendered_markdown"] = orchestration.render_markdown(plan)
        return _text(plan)

    if name == "mkt_gtm_design":
        from core import gtm_design
        plan = gtm_design.design(
            args["task"],
            object_id=args.get("object") or None,
            objective_id=args.get("objective") or None,
            constraints=args.get("constraints"),
            proposal=args.get("proposal"),
        )
        problems = gtm_design.lint(plan)
        plan["validation"] = {"ok": not problems, "problems": problems}
        return _text(plan)

    if name == "mkt_capabilities":
        from core import capabilities
        if args.get("lint"):
            errors = capabilities.lint_registry()
            return _text({"ok": not errors, "errors": errors})
        if args.get("role_family"):
            return _text(capabilities.get_role_family(args["role_family"]))
        if args.get("capability_id"):
            return _text(capabilities.get_capability(args["capability_id"]))
        return _text({"capabilities": capabilities.list_capabilities(),
                      "role_families": capabilities.list_role_families()})

    if name == "mkt_templates":
        from core import templates
        if args.get("lint_registry"):
            errors = templates.lint_registry()
            return _text({"ok": not errors, "errors": errors})
        if args.get("fields") is not None:
            if not args.get("template_id") or not args.get("version"):
                raise ValueError("模板实例校验需要 template_id/version/fields")
            errors = templates.lint_instance(args["template_id"], args["version"], args["fields"])
            return _text({"ok": not errors, "errors": errors})
        if args.get("template_id"):
            return _text(templates.get_template(args["template_id"]))
        return _text({"templates": templates.list_templates()})

    if name == "mkt_work_order":
        from core.work import WorkStore
        store = WorkStore(DATA)
        if args["action"] == "next":
            return _text({"next": store.next_actions()})
        if args["action"] == "list":
            return _text({"work_orders": store.list()})
        order = store.get(args["work_order_id"])
        from core.sop import SOPRunStore
        from core.deliverables import DeliverableStore
        from core.handoffs import HandoffStore
        work_order_id = order["work_order_id"]
        return _text({
            "work_order": order,
            "sop_runs": [r for r in SOPRunStore(DATA).list() if r["work_order_id"] == work_order_id],
            "deliverables": [d for d in DeliverableStore(DATA).list() if d["work_order_id"] == work_order_id],
            "handoffs": [h for h in HandoffStore(DATA).list() if h["work_order_id"] == work_order_id],
        })

    if name == "mkt_metric_measure":
        from core import metrics
        metric = metrics.MetricRegistry(DATA).get(args["metric_id"], args.get("version") or None)
        return _text(metrics.measure(metric, args["events"], scope=args.get("scope") or {},
                                     cohort_end=args.get("cohort_end", ""), as_of=args.get("as_of", "")))

    if name == "mkt_status":
        return _text(Ledger(DATA / "ledger.jsonl").summary())

    if name == "mkt_channels":
        out = {}
        for ch, info in REGISTRY.items():
            out[ch] = {
                "status": info["status"], "note": info["note"],
                "actions": sorted(info["actions"]),
                "transport_chains": {
                    a: transports.chain(ch, a) for a in sorted(info["actions"])
                },
                # S-04：链条给出全部候选，execution 给出实际会被选中的那条
                # 及备件顺序（rank 来自本产品实测证据，不是家族默认偏好）。
                "execution": {
                    a: transports.selection(ch, a) for a in sorted(info["actions"])
                },
            }
        return _text(out)

    if name == "mkt_plan_lint":
        plan = json.loads(Path(args["plan_path"]).read_text(encoding="utf-8"))
        errs = lint_plan(plan)
        return _text({"ok": not errs, "errors": errs})

    if name == "mkt_search":
        ch = args["channel"]
        if ch == "x":
            from channels.x.adapter import run as x_run
            code = x_run("search", [args["query"]], go=True)  # search 只读，--go 仅表执行
            logs = sorted((BASE / "channels" / "x" / "vendor" / "logs").glob("reply-candidates-*.txt"),
                          key=lambda p: p.stat().st_mtime)
            if logs:
                lines = logs[-1].read_text(encoding="utf-8").splitlines()[:50]
                return _text({"done": code == 0, "file": str(logs[-1]), "lines": lines})
            return _text({"done": code == 0, "note": "结果落在 vendor logs/（reply-candidates-*.txt）"})
        if ch == "reddit":
            from channels import reddit
            rows = reddit.search(args["query"], limit=args.get("limit", 10),
                                 out=DATA / "mcp-reddit-search.json")
            return _text({"count": len(rows), "out": str(DATA / "mcp-reddit-search.json")})
        if ch == "linkedin":
            from channels import linkedin
            rows = linkedin.search(args["query"], limit=args.get("limit", 10),
                                   out=DATA / "mcp-linkedin-search.json")
            return _text({"count": len(rows), "out": str(DATA / "mcp-linkedin-search.json")})
        if ch == "hn":
            from channels import hn
            rows = hn.search(args["query"], limit=args.get("limit", 10),
                             out=DATA / "mcp-hn-search.json")
            return _text({"count": len(rows), "rows": rows})
        if ch == "github":
            from channels import github
            rows = github.search(args["query"], limit=args.get("limit", 10),
                                 out=DATA / "mcp-github-search.json")
            return _text({"count": len(rows), "rows": rows})
        if ch == "douyin":
            from channels import douyin
            data = douyin.search(args["query"], limit=args.get("limit", 10),
                                 out=DATA / "mcp-douyin-search.json")
            return _text({"out": str(DATA / "mcp-douyin-search.json"), "data": data})

    if name == "mkt_ledger_query":
        led = Ledger(DATA / "ledger.jsonl")
        recs = led.results(channel=args.get("channel"), campaign=args.get("campaign"),
                           action=args.get("action"), target=args.get("target"))
        recs = [r for r in recs if not args.get("result") or r.get("result") == args.get("result")]
        limit = args.get("limit", 50)
        return _text({"count": len(recs), "records": recs[:limit]})

    if name == "mkt_campaign":
        from core import campaign as camp
        cid = args["campaign"]
        report = camp.collect(DATA, Ledger(DATA / "ledger.jsonl"), cid)
        report["next"] = camp.next_step(DATA, Ledger(DATA / "ledger.jsonl"), cid)
        return _text(report)

    if name == "mkt_agent_adoption":
        from core import agent_adoption
        try:
            suite = json.loads(Path(args["suite"]).read_text(encoding="utf-8"))
            if (suite.get("authorization") or {}).get("external_writes_allowed") is True:
                return _err("允许外部写的 Agent Adoption suite 只能在具名操作者的本地 CLI 中运行")
            result = agent_adoption.run(suite, args["workdir"], args["out"])
            return _text(result)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return _err("Agent Adoption 运行失败：%s" % str(exc)[:300])

    if name == "mkt_growth":
        import contextlib
        import io
        from types import SimpleNamespace
        from core import growth_cli
        if args["action"] in {"capability-upsert", "github-webhook-serve", "operator-serve"}:
            return _err("该动作只能在具名操作者的本地 CLI 中执行；MCP 不得自行登记能力或启动长驻服务")
        raw_action = str(args["action"] or "")
        payload_args = dict(args)
        if raw_action.startswith("memory-") and raw_action[7:] in {"sync", "record", "tasks", "summary", "export-feedback"}:
            payload_args["memory_action"] = raw_action[7:]
            raw_action = "memory"
        elif raw_action.startswith("scenario-") and raw_action[9:] in {"list", "show", "recommend", "evaluate"}:
            payload_args["scenario_action"] = raw_action[9:]
            raw_action = "scenario"
        namespace = SimpleNamespace(**dict(payload_args, growth_action=raw_action))
        if raw_action == "report":
            namespace.format = "json"
        if args.get("action_id"):
            namespace.action = args["action_id"]
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = growth_cli.handle(namespace, DATA)
        if code != 0:
            return _err("growth command failed; see server stderr for details")
        try:
            return _text(json.loads(buffer.getvalue()))
        except json.JSONDecodeError:
            return _err("growth command returned invalid JSON")

    if name == "mkt_run_queue":
        from core.queue_runner import QueueRunError, run_queue
        escalation = _agent_escalation_error(args)
        if escalation:
            return _err(escalation)
        try:
            execution_go = resolve_go(args.get("go"), args.get("dry_run", False), preview=args.get("preview", False))
        except ValueError as exc:
            return _err(str(exc))
        try:
            results = run_queue(args["queue_path"], data_dir=DATA,
                                go=execution_go,
                                routine=bool(args.get("routine")), account=args.get("account"))
        except QueueRunError as exc:
            return _err(f"队列拒跑: {exc}")
        tally = {}
        for r in results:
            tally[r.get("result", "?")] = tally.get(r.get("result", "?"), 0) + 1
        return _text({
            "queue": args["queue_path"],
            "dry_run": not execution_go,
            "summary": tally,
            "records": [{"id": r.get("ref") or r.get("target"),
                         "target": r.get("target"), "result": r.get("result")}
                        for r in results],
        })

    if name == "mkt_action":
        from core import action_gateway
        from core.action_runner import ActionError
        escalation = _agent_escalation_error(args)
        if escalation:
            return _err(escalation)
        try:
            intent_go = resolve_go(args.get("go"), args.get("dry_run", False), preview=args.get("preview", False))
        except ValueError as exc:
            return _err(str(exc))
        try:
            rec = action_gateway.execute(
                channel=args["channel"], action=args["action"], data_dir=DATA,
                campaign=args.get("campaign", ""),
                go=intent_go,
                target=args.get("target"), text=args.get("text"),
                title=args.get("title"), url=args.get("url"),
                subreddit=args.get("subreddit"), number=args.get("number"),
                extra=args.get("extra"), routine=bool(args.get("routine")),
                account=args.get("account", ""),
                transport=args.get("transport") or "",
                legacy_cdp=bool(args.get("legacy_cdp", False)))
        except ActionError as exc:
            return _err(f"动作拒跑: {exc}")
        if rec.get("result") == "account_busy":
            return _err(f"账号忙: {rec.get('account')} / {rec.get('route')} "
                        f"正在执行其他写入，稍后重试。")
        return _text(rec)

    if name == "mkt_inbox":
        ch = args["channel"]
        if ch == "hn":
            from channels import hn
            return _text({"rows": hn.inbox()})
        if ch == "github":
            if not args.get("repo"):
                return _err("github inbox 需要 repo")
            from channels import github
            return _text({"rows": github.inbox(args["repo"])})
        if ch == "email":
            from channels import email_cdp
            rows = email_cdp.scan()
            return _text({"rows": rows if isinstance(rows, list) else [],
                          "note": "结果同时打印在服务端"})
        if ch == "x":
            from channels.x.adapter import run as x_run
            code = x_run("inbox", [], go=True)
            return _text({"done": code == 0, "note": "vendor 扫描结果见服务端日志"})

    if name == "mkt_audit":
        import contextlib
        import io
        from channels import github
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            github.audit(args["repo"])
        return _text({"repo": args["repo"], "markdown": buf.getvalue()})

    if name == "mkt_retro_scan":
        from core import logscan
        data = logscan.scan_memory(args["path"], max_files=args.get("max_files", 20000))
        return _text({"inventory": data["inventory"], "claims": len(data["claims"])})

    if name == "mkt_retro_analyze":
        from core import logscan, retro
        data = logscan.scan_memory(args["path"], max_files=args.get("max_files", 20000))
        facts = args.get("facts")
        rows = retro.rates_from_facts(facts) if facts else []
        analysis = {"channels": rows or [],
                    "waste": retro.waste(rows) if rows else [],
                    "conflicts": retro.conflicts(retro.consolidate(data["claims"]),
                                                 only_channels=list(facts) if facts else None),
                    "timeline": retro.timeline(data["claims"])}
        pool = retro.evidence_pool(data["claims"])
        return _text({"analysis": analysis,
                      "evidence": [{"channel": r["name"],
                                    "lines": [i["sentence"][:140] for i in r["items"][:3]]}
                                   for r in pool[:6]]})

    if name == "mkt_goals":
        from core import goals
        try:
            return _text(goals.list_goals(args["facts"]))
        except goals.GoalError as e:
            return _err(str(e))

    if name == "mkt_channel_venues":
        from core import channels
        rows = channels.VENUES
        if args.get("platform"):
            rows = [r for r in rows if r["platform"] == args["platform"]]
        return _text(rows)

    if name == "mkt_channel_plan":
        from core import channels, goals
        try:
            gp = goals.build_plan(
                args["facts"], args["goal"],
                platforms=args.get("platforms"),
                secondary_goal_id=args.get("secondary"))
            return _text(channels.plan(args["facts"], gp))
        except (goals.GoalError, ValueError) as e:
            return _err(str(e))

    if name == "mkt_deals":
        from core import conversion
        d = conversion.Deals(DATA / "deals.jsonl")
        rows = d.all()
        if args.get("stage"):
            rows = [r for r in rows if r["stage"] == args["stage"]]
        return _text({"deals": rows, "funnel": d.funnel()})

    if name == "mkt_deal_next":
        from core import conversion
        d = conversion.Deals(DATA / "deals.jsonl")
        on = args.get("on") or conversion._today()
        rows = []
        for row in d.all():
            if row["stage"] in ("lost", "repeat"):
                continue
            days = (conversion.date.fromisoformat(on)
                    - conversion.date.fromisoformat(row["updated"])).days
            nxt = conversion.next_action(row["stage"], days)
            if nxt["action"] == "等":
                continue
            item = dict(row)
            item["next"] = nxt
            rows.append(item)
        return _text({"date": on, "due": rows})

    if name == "mkt_sprint_plan":
        from core import goals, sprint
        try:
            gp = goals.build_plan(
                args["facts"], args["goal"],
                platforms=args.get("platforms"),
                target=args.get("target"),
                secondary_goal_id=args.get("secondary"))
            plan = sprint.build(
                gp, days=args.get("days", 3), start=args.get("start"),
                hours_per_day=args.get("hours_per_day", 8.0),
                launch_hour=args.get("launch_hour", "21:00"))
            return _text(plan)
        except (goals.GoalError, sprint.SprintError) as e:
            return _err(str(e))

    if name == "mkt_goal_plan":
        from core import goals
        try:
            return _text(goals.build_plan(
                args["facts"], args["goal"],
                platforms=args.get("platforms"),
                target=args.get("target"),
                window_days=args.get("window_days"),
                secondary_goal_id=args.get("secondary"),
                secondary_target=args.get("secondary_target")))
        except goals.GoalError as e:
            return _err(str(e))

    if name == "mkt_strategy":
        from core import gtm, strategy, retro
        payload = gtm.diagnose(args["facts"])
        analysis = None
        if args.get("retro_facts"):
            rows = retro.rates_from_facts(args["retro_facts"])
            analysis = {"channels": rows, "waste": retro.waste(rows)}
        st = strategy.build(args["facts"]["product"], focus=payload["focus"],
                            analysis=analysis)
        if args.get("compose") or "context" in args or "proposal" in args:
            from core import strategy_intelligence
            context = dict(st["strategy_context"], facts=args["facts"])
            context.update(args.get("context") or {})
            return _text(strategy_intelligence.select_strategy(
                context, with_examples=False, data=DATA, proposal=args.get("proposal"))["portfolio"])
        return _text({"strategy": st, "rendered": strategy.render(st)})

    if name == "mkt_platform_strategy":
        from core import platform_strategy
        if args.get("summary"):
            return _text({"coverage": platform_strategy.coverage(),
                          "rendered": platform_strategy.render_summary()})
        pid = args.get("platform") or ""
        try:
            return _text({"card": platform_strategy.card(pid),
                          "rendered": platform_strategy.render_card(pid)})
        except ValueError as e:
            return _err(str(e))

    if name == "mkt_cadence":
        from core import gtm, strategy, cadence
        payload = gtm.diagnose(args["facts"])
        st = strategy.build(args["facts"]["product"], focus=payload["focus"], analysis=None)
        plan = cadence.build(st, start=args["start"],
                             actions_per_week=args.get("actions_per_week", 20))
        return _text({"plan": plan, "rendered": cadence.render(plan)})

    if name == "mkt_result":
        from core import result
        from core.followups import Followups
        from core.task_outcome import read_records
        r = result.collect(ledger_entries=Ledger(DATA / "ledger.jsonl").all(),
                           followups=Followups(DATA / "followups.jsonl"),
                           criteria=args.get("criteria") or [],
                           task_outcome_records=read_records(DATA))
        return _text({"result": r, "rendered": result.render(r)})

    if name == "mkt_revise":
        from core import result, revise
        from core.followups import Followups
        from core.task_outcome import read_records
        r = args.get("result") or result.collect(
            ledger_entries=Ledger(DATA / "ledger.jsonl").all(),
            followups=Followups(DATA / "followups.jsonl"),
            task_outcome_records=read_records(DATA))
        diff = revise.propose(r, args.get("params") or {})
        return _text({"diff": diff, "rendered": revise.render(diff)})

    if name == "mkt_followup_due":
        from core.followups import Followups, describe
        fu = Followups(DATA / "followups.jsonl")
        on = args.get("on")
        return _text({"date": on, "due": [describe(r) for r in fu.due(on)],
                      "overdue": [describe(r) for r in fu.overdue(on)],
                      "stats": fu.stats(on)})

    if name == "mkt_progress":
        from core import progress
        from core.followups import Followups
        fu = Followups(DATA / "followups.jsonl")
        if args.get("scope", "weekly") == "daily":
            d = progress.daily(fu, on=args.get("on"))
            return _text({"daily": d, "rendered": progress.render_daily(d)})
        w = progress.weekly(fu, on=args.get("on"))
        return _text({"weekly": w, "rendered": progress.render_weekly(w)})

    if name == "mkt_grow":
        from core import platform_caps
        action = args.get("action")
        if action == "platforms":
            return _text({"platforms": platform_caps.matrix(),
                          "auto": platform_caps.auto_channels()})
        run_id = str(args.get("id") or "").strip()
        if not run_id:
            return _text({"error": "需要 id（闭环 id）"})
        from core.grow_v2 import GrowRunV2
        run_path = DATA / "grow" / f"{run_id}.json"
        if not run_path.is_file():
            return _text({"error": f"没有这个闭环：{run_id}（先 CLI mkt grow launch）"})
        run = GrowRunV2(run_path)
        if action == "briefs":
            return _text({"briefs": run.briefs()})
        if action == "status":
            return _text(run.status(DATA, on=args.get("on") or None))
        if action == "daily":
            card = run.daily(DATA, on=args.get("on") or None)
            return _text({"card": card, "rendered": GrowRunV2.render_daily(card)})
        if action == "report":
            return _text({"rendered": run.report(
                DATA, week=args.get("week"), on=args.get("on") or None)})
        if action == "formulas":
            from core import grow_content
            return _text({"rendered": grow_content.render_formulas(),
                          "formulas": grow_content.formulas_for()})
        if action == "produce":
            return _text(run.produce(DATA, on=args.get("on") or None,
                                     max_items=min(10, max(0, int(args.get("limit", 3))))))
        if action == "prospects":
            queries = args.get("query") or []
            return _text(run.prospects(DATA, queries, limit=int(args.get("limit") or 20),
                                       top=int(args.get("top") or 8)))
        if action == "metrics":
            return _text(run.metrics(DATA, days=int(args.get("days") or 7),
                                     limit=int(args.get("limit") or 20)))
        if action == "learn":
            return _text(run.learn(DATA, on=args.get("on") or None))
        if action == "targets":
            queries = args.get("query") or []
            if not queries:
                return _text({"error": "targets 需要 query 数组"})
            return _text(run.targets(DATA, queries, limit=int(args.get("limit") or 10)))
        if action == "review":
            return _text(run.review(DATA, days=int(args.get("days") or 7),
                                    on=args.get("on") or None))
        if action == "stage":
            items = args.get("items") or []
            if not isinstance(items, list) or not items:
                return _text({"error": "stage 需要 items 数组"})
            return _text(run.stage(DATA, items,
                                   scheduled_for=args.get("date") or None,
                                   by=args.get("by") or "agent"))
        return _text({"error": f"未知 action：{action}"})

    if name == "mkt_content":
        from core import content_ops
        action = args.get("action")
        if action == "rules":
            return _text({"rules": content_ops.CHANNELS[args["channel"]],
                          "rendered": content_ops.render_rules(args["channel"])})
        if action == "brief":
            b = content_ops.brief(args["channel"], args.get("topic", ""),
                                  audience=args.get("audience", ""),
                                  product=args.get("product", ""),
                                  evidence=args.get("evidence", ""),
                                  cta=args.get("cta", "B"), title=args.get("title", ""))
            return _text({"brief": b, "rendered": content_ops.render_brief(b)})
        if action == "review":
            from core import editorial_review
            result = (editorial_review.validate(args["channel"], args.get("text", ""), args["record"])
                      if "record" in args else editorial_review.packet(args["channel"], args.get("text", ""), args.get("title", "")))
            return _text(result)
        if action == "audit":
            res = content_ops.audit_text(args["channel"], args.get("text", ""),
                                         title=args.get("title", ""))
            return _text({"audit": res, "rendered": content_ops.render_audit(res)})
        if action == "plan":
            p = content_ops.plan(start=args.get("start", "2026-11-07"),
                                 days=int(args.get("days", 14)),
                                 channels=tuple(args.get("channels") or ("xiaohongshu", "wechat", "blog")))
            return _text({"plan": p, "rendered": content_ops.render_plan(p)})
        return _text({"error": "unknown action"})

    if name == "mkt_voice":
        from core import voice
        d = voice.draft(args["platform"], hook=args.get("hook", ""), what=args.get("what", ""),
                        ask=args.get("ask", ""))
        return _text({"profile": voice.profile(args["platform"]), "drafts": d["drafts"],
                      "rendered": voice.render(args["platform"])})

    if name == "mkt_plain_language":
        from core import expression
        res = expression.check(args.get("text", ""))
        return _text({"ok": res["ok"], "count": res["count"],
                      "findings": res["findings"], "rule": res["rule"], "hint": res["hint"]})

    if name == "mkt_voice_lint":
        from core import voice
        problems = voice.lint(args["platform"], args.get("text", ""))
        return _text({"ok": not problems, "problems": problems})

    if name == "mkt_experience":
        from core import experience
        if hasattr(experience, "eligible"):
            rows = experience.eligible(args["platform"])
        else:
            rows = experience.graded(args["platform"])["rule"]
        return _text({"eligible": rows, "freshness": experience.freshness(args["platform"]),
                      "rendered": experience.render(args["platform"])})

    if name == "mkt_signal_interpretation":
        from core import signal_interpretation
        return _text(signal_interpretation.interpret_many(args["candidates"]))

    if name == "mkt_opportunity":
        from core import opportunity
        return _text(opportunity.discover(args["facts"], args["signals"]))

    if name == "mkt_value_artifact":
        from core import value_artifact
        if args["action"] == "lint":
            errors = value_artifact.lint(args["artifact"])
            return _text({"ok": not errors, "errors": errors})
        return _text({"rendered": value_artifact.render(args["artifact"])})

    if name == "mkt_journey":
        from core import journey
        return _text(journey.diagnose(
            args["events"], campaign=args["campaign"],
            subject=args.get("subject") or None, time_window=args["time_window"],
            identity_map=args.get("identity_map")))

    if name == "mkt_playbooks":
        from core import playbooks
        return _text(playbooks.list_playbooks())

    if name == "mkt_tactics":
        from core import tactics as reg
        action = str(args.get("action") or "list")
        if action == "usage":
            from core import strategy_portfolio
            return _text(strategy_portfolio.usage(DATA))
        if action == "portfolio":
            from core import strategy_intelligence
            decision = strategy_intelligence.select_strategy(
                args.get("context") or {}, outcomes=args.get("outcomes"), proposal=args.get("proposal"),
                data=DATA, with_examples=False)
            return _text(decision["portfolio"])
        if action == "list":
            return _text(reg.suggest(
                channel=str(args.get("channel") or ""),
                mechanism=str(args.get("mechanism") or ""),
                risk_max=str(args.get("risk_max") or "gray"),
                status=str(args.get("status") or ""),
                include_stale=bool(args.get("include_stale"))))
        if action == "show":
            spec = reg.spec(str(args.get("id") or ""))
            if spec is None:
                return _err(f"未知战术: {args.get('id')}")
            return _text(spec)
        if action == "recommend":
            facts = args.get("facts")
            if not isinstance(facts, dict):
                return _err("recommend 需要 facts（产品事实包对象）")
            return _text(reg.recommend(
                facts, str(args.get("goal_id") or ""), strategy_context=args.get("context"),
                data=DATA, proposal=args.get("proposal"), phase=str(args.get("phase") or "cold_start"),
                risk_max=str(args.get("risk_max") or "white"),
                include_stale=bool(args.get("include_stale"))))
        if action == "forbidden":
            return _text(reg.FORBIDDEN)
        if action == "stale":
            return _text(reg.stale(str(args.get("on") or "") or None))
        return _err(f"未知 action: {action}（list/show/recommend/forbidden/stale）")

    return _err(f"未知工具: {name}")


