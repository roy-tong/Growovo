from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from core import action_resolution, growth_assets, growth_engagement, growth_execution, growth_experiments, growth_intake, growth_learning, growth_metrics, growth_opportunities, growth_service
from core import experiment_export
from core import growth_lifecycle
from core import growth_feedback
from core import growth_period_report
from core import execution_capabilities, github_app, github_events, growth_runtime
from core import gmail_api, gmail_events, growth_worker, live_acceptance
from core import growth_cycle, risk_policy, growth_host
from core import growth_cycle_resolution
from core import growth_efficiency
from core.growth_goals import compile_goal
from core import output_strategy


def register(parser):
    sub = parser.add_subparsers(dest="growth_action", required=True)
    content = sub.add_parser("content-review", help="核对外部成稿并生成本地渠道备料")
    content.add_argument("--file", required=True)
    content.add_argument("--digest", required=True)
    content.add_argument("--platform", required=True)
    content.add_argument("--out", default="")
    content.add_argument("--service-id", required=True)
    request = sub.add_parser("content-request", help="生成 Folovo 成稿请求")
    request.add_argument("service_id")
    request.add_argument("--brief", required=True)
    request.add_argument("--platform", required=True)
    request.add_argument("--audience", required=True)
    for name in ("compile", "start"):
        item = sub.add_parser(name)
        item.add_argument("--file", required=True)
        item.add_argument("--out", default="")
        item.add_argument("--json", action="store_true")
    item = sub.add_parser("output-guide", help="逐项引导补齐执行策略输入")
    item.add_argument("--file", required=True)
    item.add_argument("--set", dest="set_field", default="")
    item.add_argument("--value", default="")
    item.add_argument("--interactive", action="store_true")
    item = sub.add_parser("output-plan", help="编译目标、波次、对象、正文和备料计划")
    item.add_argument("--file", required=True)
    item.add_argument("--out", default="")
    item.add_argument("--format", choices=("json", "md"), default="json")
    item = sub.add_parser("output-lint", help="校验执行策略和物化供给")
    item.add_argument("--file", required=True)
    item.add_argument("--require-ready", action="store_true")
    item = sub.add_parser("quality-allocate", help="按内容质量和真实结果分配探索与放量配额")
    item.add_argument("--file", required=True)
    item.add_argument("--events", default="", help="可选结果事件 JSON，按 campaign_id 补充分配证据")
    item.add_argument("--complete", action="store_true", help="声明结果事件观察完整")
    item = sub.add_parser("quality-funnel", help="投影动作到首用、接受结果和第二任务")
    item.add_argument("--file", required=True)
    item.add_argument("--complete", action="store_true", help="声明当前事件观察完整，零事件才可计为 observed_zero")
    item = sub.add_parser("strategy-census", help="盘点策略语料、证据资格与使用边界")
    for action in ("strategy-select", "strategy-adjust"):
        item = sub.add_parser(action, help="根据业务目标、实际读数与全部策略候选形成分阶段组合")
        item.add_argument("--file", required=True)
        if action == "strategy-adjust":
            item.add_argument("--outcomes", required=True)
        source = item.add_mutually_exclusive_group()
        source.add_argument("--planner-adapter", help="本地具名宿主配置")
        source.add_argument("--proposal", help="交互宿主返回的策略提案 JSON")
        item.add_argument("--save", action="store_true", help="按 portfolio_id 保存选择和读数")
        item.add_argument("--request-only", action="store_true", help="仅输出供宿主决策的请求")
    item = sub.add_parser("preparation-status", help="只读查看备料任务和波次供给缺口")
    item.add_argument("--file", required=True)
    item.add_argument("--wave", default="")
    for name in ("status", "next", "attempts"):
        item = sub.add_parser(name)
        item.add_argument("service_id")
        item.add_argument("--json", action="store_true")
    sub.add_parser("recover")
    item = sub.add_parser("capabilities")
    item.add_argument("--account", default="default")
    item.add_argument("--platform", default="")
    item = sub.add_parser("capability-upsert")
    item.add_argument("--file", required=True)
    item.add_argument("--by", required=True)
    item = sub.add_parser("github-sync")
    item.add_argument("service_id")
    item.add_argument("--repo", required=True)
    item = sub.add_parser("github-webhook-serve")
    item.add_argument("service_id")
    item.add_argument("--host", default="127.0.0.1")
    item.add_argument("--port", type=int, default=8765)
    item = sub.add_parser("gmail-sync")
    item.add_argument("service_id")
    item.add_argument("--account", default="default")
    item = sub.add_parser("gmail-watch-renew")
    item.add_argument("service_id")
    item.add_argument("--topic", required=True)
    item.add_argument("--account", default="default")
    item = sub.add_parser("gmail-pubsub-pull")
    item.add_argument("service_id")
    item.add_argument("--subscription", required=True)
    item.add_argument("--account", default="default")
    item = sub.add_parser("operator-serve")
    item.add_argument("service_id")
    item.add_argument("--wave", default="")
    item.add_argument("--repo", default="")
    item.add_argument("--gmail-sync", action="store_true")
    item.add_argument("--watch-topic", default="")
    item.add_argument("--pubsub-subscription", default="")
    item.add_argument("--account", default="default")
    item.add_argument("--interval-seconds", type=int, default=300)
    item.add_argument("--once", action="store_true")
    item.add_argument("--max-cycles", type=int, default=None)
    item.add_argument("--webhook-port", type=int, default=0)
    item.add_argument("--host-adapter", default="")
    item.add_argument("--execute-accepted-by", default="")
    item = sub.add_parser("worker-status")
    item.add_argument("service_id")
    item.add_argument("--account", default="default")
    item = sub.add_parser("worker-history")
    item.add_argument("service_id")
    item.add_argument("--account", default="default")
    item.add_argument("--limit", type=int, default=100)
    item = sub.add_parser("live-preflight")
    item.add_argument("--repo", default="")
    item.add_argument("--gmail", action="store_true")
    item.add_argument("--x", action="store_true")
    item.add_argument("--x-action", choices=["publish", "reply"], default="publish")
    item = sub.add_parser("reconcile")
    item.add_argument("service_id")
    item.add_argument("--action", required=True)
    item.add_argument("--by", required=True)
    item.add_argument("--text", required=True)
    item.add_argument("--target", required=True)
    item.add_argument("--thread-id", default="")
    item.add_argument("--channels", default="{}")
    item = sub.add_parser("transition")
    item.add_argument("service_id")
    item.add_argument("--action", required=True)
    item.add_argument("--status", required=True,
                      choices=["pending", "in_progress", "waiting_manual", "waiting_verification",
                               "completed", "blocked"])
    item.add_argument("--by", required=True)
    item.add_argument("--note", default="")
    item.add_argument("--minutes", type=int, default=0)
    item.add_argument("--evidence", default="")
    item.add_argument("--completion-kind", choices=["verified", "attested_manual"], default="",
                      help="渠道动作标记 completed 时的完成类型；verified 需同时给 --receipt")
    item.add_argument("--receipt", default="", help="verified 回执 JSON：action_id/channel/sent_at/idempotency_key/readback")
    item.add_argument("--reason", default="", help="attested_manual 的人工完成原因")
    item.add_argument("--json", action="store_true")
    item = sub.add_parser("evaluate")
    item.add_argument("service_id")
    item.add_argument("--metrics", required=True)
    item.add_argument("--by", required=True)
    item.add_argument("--json", action="store_true")
    item = sub.add_parser("efficiency", help="各渠道人工/成本投入、观察互动与已核验激活效率")
    item.add_argument("service_id")
    item.add_argument("--file", required=True, help="growovo.channel-investment/1 JSON")
    item = sub.add_parser("resolve")
    item.add_argument("service_id")
    item.add_argument("--action", required=True)
    item.add_argument("--channels", default="{}", help="渠道可用性 JSON")
    item.add_argument("--json", action="store_true")
    item = sub.add_parser("opportunity-import")
    item.add_argument("service_id")
    item.add_argument("--file", required=True)
    item = sub.add_parser("feedback-export", help="具名产品反馈分类与原会话逐字引用；只写新文件")
    item.add_argument("service_id")
    item.add_argument("--file", required=True, help="feedback review JSON array")
    item.add_argument("--by", required=True, help="named product-feedback reviewer")
    item.add_argument("--out", required=True, help="new feedback JSON")
    item = sub.add_parser("inbox-import")
    item.add_argument("service_id")
    item.add_argument("--file", required=True)
    item = sub.add_parser("inbox-draft")
    item.add_argument("service_id")
    item.add_argument("--conversation", required=True)
    item.add_argument("--text", required=True)
    item.add_argument("--by", required=True)
    item = sub.add_parser("inbox-terminal")
    item.add_argument("service_id")
    item.add_argument("--conversation", required=True)
    item.add_argument("--status", required=True,
                      choices=["committed", "dismissed", "needs_reconciliation"])
    item.add_argument("--by", required=True)
    item.add_argument("--reason", default="")
    item.add_argument("--receipt-ref", default="")
    item = sub.add_parser("inbox-status")
    item.add_argument("service_id")
    item.add_argument("--now", default="")
    item.add_argument("--stale-minutes", type=int, default=60)
    item = sub.add_parser("asset-create")
    item.add_argument("service_id")
    item.add_argument("--file", required=True)
    item = sub.add_parser("asset-repurpose")
    item.add_argument("service_id")
    item.add_argument("--asset", required=True)
    item.add_argument("--channels", required=True)
    item = sub.add_parser("run")
    item.add_argument("service_id")
    item.add_argument("--action", required=True)
    item.add_argument("--by", required=True)
    item.add_argument("--account", default="default")
    item.add_argument("--text", default="")
    item.add_argument("--target", default="")
    item.add_argument("--channels", default="{}")
    item.add_argument("--metrics", default="")
    item.add_argument("--asset", default="")
    item = sub.add_parser("experiment-create")
    item.add_argument("service_id")
    item.add_argument("--file", required=True)
    item = sub.add_parser("experiment-observe")
    item.add_argument("service_id")
    item.add_argument("--experiment", required=True)
    item.add_argument("--file", required=True)
    item = sub.add_parser("experiment-diagnose")
    item.add_argument("service_id")
    item.add_argument("--experiment", required=True)
    item.add_argument("--secondary-targets", default="{}")
    item = sub.add_parser("experiment-export")
    item.add_argument("service_id")
    item.add_argument("--experiment", required=True)
    item.add_argument("--design", required=True)
    item.add_argument("--out", required=True)
    item = sub.add_parser("lifecycle")
    item.add_argument("service_id")
    item.add_argument("--identity-map", default="")
    item.add_argument("--now", default="")
    item.add_argument("--stale-minutes", type=int, default=60)
    item = sub.add_parser("report", help="周期性执行、当前业务观察与待用户决定事项")
    item.add_argument("service_id")
    item.add_argument("--start", required=True)
    item.add_argument("--end", required=True)
    item.add_argument("--identity-map", default="")
    item.add_argument("--format", choices=("json", "md"), default="json")
    item = sub.add_parser("plan")
    item.add_argument("service_id")
    item.add_argument("--minutes", type=int, default=0)
    item.add_argument("--channels", default="{}")
    item = sub.add_parser("advise")
    item.add_argument("service_id")
    item = sub.add_parser("brief")
    item.add_argument("service_id")
    item = sub.add_parser("benchmark")
    item.add_argument("--manual", required=True)
    item.add_argument("--assisted", required=True)
    item = sub.add_parser("intake")
    item.add_argument("--repo", required=True)
    item.add_argument("--slug", default="")
    item.add_argument("--read-metrics", action="store_true")
    item.add_argument("--execution-intent", default="live_with_manual_fallback",
                      choices=["preview", "live", "live_with_manual_fallback"])
    item.add_argument("--minutes", type=int, default=120)
    item.add_argument("--out", required=True)
    item = sub.add_parser("observe-live")
    item.add_argument("service_id")
    item.add_argument("--phase", required=True, choices=["baseline", "final"])
    item.add_argument("--repos", required=True)
    item.add_argument("--handle", required=True)
    item.add_argument("--by", required=True)
    item = sub.add_parser("delegate", help="一句话建立长期增长业务委托")
    item.add_argument("--objective", default="")
    item.add_argument("--from-brief", default="",
                      help="从 mkt brief 产出的 handoff.json 建立委托")
    item.add_argument("--repo", default=".")
    item.add_argument("--slug", default="")
    item.add_argument("--channel", action="append", default=[])
    item.add_argument("--minutes", type=int, default=120)
    item.add_argument("--mode", choices=["immediate", "target", "ongoing"], default="ongoing")
    item.add_argument("--success", action="append", default=[])
    item.add_argument("--authorization-ref", default="")
    item.add_argument("--budget-ref", default="")
    item.add_argument("--reporting", default="weekly")
    item.add_argument("--by", required=True)
    item.add_argument("--json", action="store_true")
    item = sub.add_parser("advance", help="推进当前最值得做的业务工作")
    item.add_argument("service_id")
    item.add_argument("--by", required=True)
    item.add_argument("--host-adapter", default="")
    item.add_argument("--execute-accepted-by", default="")
    item.add_argument("--json", action="store_true")
    item = sub.add_parser("business", help="查看业务成果、专业判断和下一步")
    item.add_argument("service_id")
    item.add_argument("--json", action="store_true")

    item = sub.add_parser("authorize", help="风险分层常驻授权")
    asub = item.add_subparsers(dest="authorize_action", required=True)
    a = asub.add_parser("grant")
    a.add_argument("service_id")
    a.add_argument("--class", dest="action_class", required=True, choices=list(risk_policy.CLASSES))
    a.add_argument("--by", required=True)
    a.add_argument("--quota", type=int, default=None)
    a.add_argument("--days", type=int, default=None)
    a.add_argument("--scope", default="{}")
    a = asub.add_parser("revoke")
    a.add_argument("service_id")
    a.add_argument("--grant", required=True)
    a.add_argument("--by", required=True)
    a = asub.add_parser("list")
    a.add_argument("service_id")

    item = sub.add_parser("policy", help="解释某类动作为什么允许或拒绝")
    psub = item.add_subparsers(dest="policy_action", required=True)
    a = psub.add_parser("explain")
    a.add_argument("service_id")
    a.add_argument("--class", dest="action_class", required=True, choices=list(risk_policy.CLASSES))
    a.add_argument("--scope", default="{}")

    item = sub.add_parser("cycle", help="Observe → Decide → Act → Observe 循环")
    csub = item.add_subparsers(dest="cycle_action", required=True)
    a = csub.add_parser("request")
    a.add_argument("service_id")
    a.add_argument("--trigger", default="manual")
    a.add_argument("--question", default="")
    a.add_argument("--deadline-hours", type=int, default=24)
    a.add_argument("--observations", default="")
    a.add_argument("--actor", default="operator")
    a.add_argument("--cycle-id", default="")
    a = csub.add_parser("propose")
    a.add_argument("service_id")
    a.add_argument("--cycle", required=True)
    a.add_argument("--file", required=True)
    a = csub.add_parser("wake")
    a.add_argument("service_id")
    a.add_argument("--cycle", required=True)
    a.add_argument("--adapter", required=True)
    a = csub.add_parser("status")
    a.add_argument("service_id")
    a.add_argument("--cycle", required=True)
    a = csub.add_parser("resolution", help="project a cycle problem into ovo.problem-resolution/1; read-only")
    a.add_argument("service_id")
    a.add_argument("--cycle", required=True)
    a = csub.add_parser("execute")
    a.add_argument("service_id")
    a.add_argument("--cycle", required=True)
    a.add_argument("--by", required=True)
    a = csub.add_parser("list")
    a.add_argument("service_id")
    a.add_argument("--limit", type=int, default=50)

    from core.domains.growth import relationship_memory, service_scenarios
    relationship_memory.register_cli(sub)
    service_scenarios.register_cli(sub)


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _emit(payload, out=""):
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if out:
        path = Path(out)
        with path.open("x", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(text)


def handle(args, data_dir):
    defaults = {
        "out": "", "evidence": "", "channels": "{}", "text": "", "target": "",
        "metrics": "", "asset": "", "secondary_targets": "{}", "now": "",
        "stale_minutes": 60, "minutes": 0, "note": "", "identity_map": "",
        "read_metrics": False, "execution_intent": "live_with_manual_fallback",
        "repo": "", "host": "127.0.0.1", "port": 8765, "x": False, "x_action": "publish",
        "account": "default", "platform": "", "topic": "", "subscription": "",
        "watch_topic": "", "pubsub_subscription": "", "interval_seconds": 300,
        "once": False, "max_cycles": None, "webhook_port": 0, "gmail_sync": False, "thread_id": "", "wave": "",
        "format": "json", "start": "", "end": "", "set_field": "", "value": "",
        "interactive": False, "require_ready": False,
    }
    for name, value in defaults.items():
        if not hasattr(args, name):
            setattr(args, name, value)
    try:
        if args.growth_action == "content-review":
            if not all(getattr(args, name, "") for name in ("file", "digest", "platform", "service_id")):
                raise ValueError("content-review 需要 file、digest、platform 和 service_id")
            _emit(growth_assets.review_content_artifact(
                _read(args.file), args.digest, args.platform, getattr(args, "service_id", "")), args.out)
        elif args.growth_action == "content-request":
            if not all(getattr(args, name, "") for name in ("service_id", "brief", "platform", "audience")):
                raise ValueError("content-request 需要 service_id、brief、platform 和 audience")
            _emit(growth_assets.content_request(
                data_dir, args.service_id, args.brief, args.platform, args.audience))
        elif args.growth_action == "delegate":
            from core import growth_mandate
            objective, repo_path = args.objective, args.repo
            channels, mode, success = args.channel or None, args.mode, args.success
            authorization_ref = args.authorization_ref
            if args.from_brief:
                payload = json.loads(Path(args.from_brief).read_text(encoding="utf-8"))
                if payload.get("schema") != "growovo.brief-handoff/1":
                    raise ValueError("--from-brief 需要 growovo.brief-handoff/1")
                product = payload.get("product") or {}
                repo_path = str(product.get("repo_path") or "")
                if not repo_path:
                    raise ValueError("handoff 缺少 repo_path；先运行 mkt brief --repo ... --save-profile")
                objective = str(payload.get("objective") or "")
                channels = list(payload.get("channels") or channels or [])
                mode = str(payload.get("mode") or mode)
                success = list(payload.get("success_criteria") or success or [])
                authorization_ref = str((payload.get("authorization") or {}).get("ref")
                                        or authorization_ref)
            if not objective.strip():
                raise ValueError("delegate 需要 --objective 或 --from-brief")
            payload = growth_mandate.delegate(
                data_dir, objective=objective, repo_path=repo_path,
                slug=args.slug, channels=channels,
                human_minutes=args.minutes, mode=mode,
                success_criteria=success,
                authorization_ref=authorization_ref,
                budget_ref=args.budget_ref,
                reporting={"cadence": args.reporting}, by=args.by)
            if args.json:
                _emit(payload)
            else:
                print(growth_mandate.render(payload), end="")
        elif args.growth_action == "advance":
            from core import growth_mandate
            payload = growth_mandate.advance(
                data_dir, args.service_id, by=args.by,
                host_adapter=args.host_adapter or None,
                execute_accepted_by=args.execute_accepted_by or "")
            _emit(payload) if args.json else print(growth_mandate.render(payload), end="")
        elif args.growth_action == "business":
            from core import growth_mandate
            payload = growth_mandate.status(data_dir, args.service_id)
            _emit(payload) if args.json else print(growth_mandate.render(payload), end="")
        elif args.growth_action == "compile":
            _emit(compile_goal(_read(args.file)), args.out)
        elif args.growth_action == "output-guide":
            from core.storage import atomic_write_text
            draft_path = Path(args.file)
            draft = _read(draft_path)
            if args.set_field:
                if not args.value:
                    raise ValueError("--set 需要同时提供 --value JSON")
                draft = output_strategy.apply_answer(
                    draft, args.set_field, json.loads(args.value))
                atomic_write_text(draft_path, json.dumps(draft, ensure_ascii=False, indent=2) + "\n")
            if args.interactive:
                while True:
                    guided = output_strategy.guide(draft)
                    if guided["ready"]:
                        break
                    question = guided["next_question"]
                    print(question["question"], file=sys.stderr)
                    print(question["why"], file=sys.stderr)
                    print("示例：" + json.dumps(question["example"], ensure_ascii=False), file=sys.stderr)
                    raw = input("请输入 JSON 答案（留空使用建议默认值）：").strip()
                    value = question["suggested_default"] if not raw else json.loads(raw)
                    draft = output_strategy.apply_answer(draft, question["field"], value)
                    atomic_write_text(draft_path, json.dumps(draft, ensure_ascii=False, indent=2) + "\n")
            _emit(output_strategy.guide(draft))
        elif args.growth_action == "output-plan":
            plan = output_strategy.compile_strategy(_read(args.file))
            if args.format == "md":
                text = output_strategy.render_strategy(plan)
                if args.out:
                    with Path(args.out).open("x", encoding="utf-8") as handle:
                        handle.write(text)
                print(text, end="")
            else:
                _emit(plan, args.out)
        elif args.growth_action == "output-lint":
            payload = _read(args.file)
            plan = payload if payload.get("schema") == output_strategy.SCHEMA else output_strategy.compile_strategy(payload)
            errors = output_strategy.lint_strategy(plan, require_ready=args.require_ready)
            _emit({"ok": not errors, "errors": errors, "readiness": plan.get("readiness")})
            if errors:
                return 2
        elif args.growth_action == "quality-allocate":
            from core import growth_quality
            payload = _read(args.file)
            if args.events:
                payload = growth_quality.attach_funnel_evidence(
                    payload, _read(args.events), complete_observation=args.complete)
            _emit(growth_quality.allocate(payload))
        elif args.growth_action == "quality-funnel":
            from core import growth_quality
            _emit(growth_quality.project_funnel(_read(args.file), complete_observation=args.complete))
        elif args.growth_action == "strategy-census":
            from core import strategy_intelligence, strategy_portfolio
            _emit(dict(strategy_intelligence.census(), usage=strategy_portfolio.usage(data_dir)))
        elif args.growth_action in ("strategy-select", "strategy-adjust"):
            from core import strategy_intelligence
            if args.request_only and (args.save or args.planner_adapter or args.proposal):
                raise ValueError("--request-only cannot apply a proposal")
            from core import strategy_portfolio
            adapter = args.planner_adapter
            if not (args.proposal or args.request_only or adapter):
                adapter = strategy_portfolio.configured_adapter(data_dir)
            options = dict(data=data_dir, adapter=adapter, persist=args.save,
                           proposal=_read(args.proposal) if args.proposal else None)
            context = _read(args.file)
            observations = _read(args.outcomes) if args.growth_action == "strategy-adjust" else None
            if adapter:
                def verify_inputs():
                    if _read(args.file) != context or (observations is not None and _read(args.outcomes) != observations):
                        raise ValueError("strategy inputs changed while planning; request a new decision")
                options["verify_inputs"] = verify_inputs
            if args.growth_action == "strategy-adjust":
                decision = strategy_intelligence.recommend(context, observations, **options)
            else:
                decision = strategy_intelligence.select_strategy(context, **options)
            _emit(decision["portfolio"]["request"] if args.request_only else decision)
        elif args.growth_action == "preparation-status":
            from core import preparation_runtime
            _emit(preparation_runtime.status(data_dir, _read(args.file), args.wave))
        elif args.growth_action == "start":
            _emit(growth_service.start(data_dir, _read(args.file)), args.out)
        elif args.growth_action == "status":
            _emit(growth_service.load(data_dir, args.service_id))
        elif args.growth_action == "attempts":
            _emit({"service_id": args.service_id,
                   "attempts": growth_runtime.attempts(data_dir, args.service_id)})
        elif args.growth_action == "recover":
            _emit(growth_runtime.recover_expired(data_dir))
        elif args.growth_action == "capabilities":
            _emit({"capabilities": execution_capabilities.view(
                data_dir, account=args.account or None, platform=args.platform or None)})
        elif args.growth_action == "capability-upsert":
            _emit(execution_capabilities.upsert(data_dir, _read(args.file), by=args.by))
        elif args.growth_action == "github-sync":
            rows = github_app.GitHubAppClient.from_env().sync_community_interactions(args.repo)
            result = growth_engagement.import_interactions(data_dir, args.service_id, rows)
            result["replayed"] = github_events.replay(data_dir, args.service_id)["processed"]
            _emit(result)
        elif args.growth_action == "github-webhook-serve":
            secret = os.environ.get("MKT_GITHUB_WEBHOOK_SECRET") or ""
            if not secret:
                raise ValueError("github-webhook-serve 需要 MKT_GITHUB_WEBHOOK_SECRET")
            github_events.replay(data_dir, args.service_id)
            github_events.serve(data_dir, args.service_id, secret, host=args.host, port=args.port)
        elif args.growth_action == "gmail-sync":
            _emit(gmail_events.sync(data_dir, args.service_id, account=args.account))
        elif args.growth_action == "gmail-watch-renew":
            _emit(gmail_events.renew_watch(
                data_dir, args.service_id, gmail_api.GmailClient.from_env(),
                args.topic, account=args.account))
        elif args.growth_action == "gmail-pubsub-pull":
            _emit(gmail_events.pull_notifications(
                data_dir, args.service_id, gmail_api.GmailClient.from_env(),
                args.subscription, account=args.account))
        elif args.growth_action == "operator-serve":
            result = growth_worker.serve(
                data_dir, args.service_id, github_repo=args.repo or None,
                gmail_sync=args.gmail_sync, watch_topic=args.watch_topic or None,
                pubsub_subscription=args.pubsub_subscription or None,
                account=args.account, interval_seconds=args.interval_seconds,
                once=args.once, webhook_port=args.webhook_port, max_cycles=args.max_cycles,
                wave_id=args.wave or None, on_cycle=_emit,
                host_adapter=args.host_adapter or None,
                execute_accepted_by=args.execute_accepted_by or None)
        elif args.growth_action == "worker-status":
            _emit(growth_worker.status(data_dir, args.service_id, account=args.account))
        elif args.growth_action == "worker-history":
            rows = growth_worker.history(
                data_dir, args.service_id, account=args.account, limit=args.limit)
            _emit({"service_id": args.service_id, "count": len(rows), "cycles": rows})
        elif args.growth_action == "live-preflight":
            if not args.repo and not args.gmail and not args.x:
                raise ValueError("live-preflight 需要 --repo、--gmail 或 --x")
            _emit(live_acceptance.preflight(
                repo=args.repo or None, gmail=args.gmail,
                x=args.x, x_action=args.x_action, data_dir=data_dir))
        elif args.growth_action == "reconcile":
            _emit(growth_execution.reconcile(
                data_dir, args.service_id, args.action, by=args.by,
                payload={"target": args.target, "text": args.text, "thread_id": args.thread_id,
                         "channels": json.loads(args.channels)}))
        elif args.growth_action == "next":
            candidates = [growth_engagement.next_action(data_dir, args.service_id),
                          growth_opportunities.next_action(data_dir, args.service_id),
                          growth_service.next_action(data_dir, args.service_id)]
            candidates = [row for row in candidates if row]
            row = max(candidates, key=lambda item: item["priority"]) if candidates else None
            _emit(row or {"status": "no_ready_action"})
        elif args.growth_action == "transition":
            evidence = json.loads(args.evidence) if args.evidence else None
            completion = None
            if args.completion_kind:
                completion = {"kind": args.completion_kind}
                if args.receipt:
                    completion["receipt"] = json.loads(args.receipt)
                if args.reason:
                    completion["reason"] = args.reason
            _emit(growth_service.record_action(
                data_dir, args.service_id, args.action, args.status,
                by=args.by, note=args.note, minutes=args.minutes, evidence=evidence,
                completion=completion))
        elif args.growth_action == "evaluate":
            _emit(growth_service.evaluate(
                data_dir, args.service_id, _read(args.metrics), by=args.by))
        elif args.growth_action == "efficiency":
            _emit(growth_efficiency.build(data_dir, args.service_id, _read(args.file)))
        elif args.growth_action == "resolve":
            service = growth_service.load(data_dir, args.service_id)
            action = next((row for row in service["actions"] if row["id"] == args.action), None)
            if action is None:
                raise ValueError(f"服务 {args.service_id} 没有动作 {args.action}")
            _emit(action_resolution.resolve(action, {"channels": json.loads(args.channels)}))
        elif args.growth_action == "opportunity-import":
            _emit(growth_opportunities.import_opportunities(
                data_dir, args.service_id, _read(args.file)))
        elif args.growth_action == "feedback-export":
            document = growth_feedback.build(
                data_dir, args.service_id, _read(args.file), reviewed_by=args.by)
            out = growth_feedback.write_new(document, args.out)
            _emit({"status": "exported", "schema": document["schema"],
                   "feedback": len(document["feedback"]), "path": str(out),
                   "source_state_mutated": False, "external_actions": 0})
        elif args.growth_action == "inbox-import":
            _emit(growth_engagement.import_interactions(
                data_dir, args.service_id, _read(args.file)))
        elif args.growth_action == "inbox-draft":
            _emit(growth_engagement.draft(
                data_dir, args.service_id, args.conversation, args.text, by=args.by))
        elif args.growth_action == "inbox-terminal":
            _emit(growth_engagement.record_terminal(
                data_dir, args.service_id, args.conversation, args.status,
                by=args.by, reason=args.reason, receipt_ref=args.receipt_ref))
        elif args.growth_action == "inbox-status":
            _emit(growth_engagement.status(
                data_dir, args.service_id, now=args.now or None,
                stale_minutes=args.stale_minutes))
        elif args.growth_action == "asset-create":
            _emit(growth_assets.create(data_dir, args.service_id, _read(args.file)))
        elif args.growth_action == "asset-repurpose":
            channels = [row.strip() for row in args.channels.split(",") if row.strip()]
            _emit(growth_assets.repurpose(
                data_dir, args.service_id, args.asset, channels))
        elif args.growth_action == "run":
            payload = {"text": args.text, "target": args.target,
                       "channels": json.loads(args.channels), "account": args.account}
            if args.metrics:
                payload["metrics"] = _read(args.metrics)
            if args.asset:
                payload["asset"] = _read(args.asset)
            _emit(growth_execution.run(
                data_dir, args.service_id, args.action, by=args.by, payload=payload))
        elif args.growth_action == "experiment-create":
            _emit(growth_experiments.create(data_dir, args.service_id, _read(args.file)))
        elif args.growth_action == "experiment-observe":
            _emit(growth_experiments.observe(
                data_dir, args.service_id, args.experiment, _read(args.file)))
        elif args.growth_action == "experiment-diagnose":
            _emit(growth_experiments.diagnose(
                data_dir, args.service_id, args.experiment,
                secondary_targets=json.loads(args.secondary_targets)))
        elif args.growth_action == "experiment-export":
            document = experiment_export.from_growth_experiment(
                data_dir, args.service_id, args.experiment, _read(args.design),
                experiment_export.product_version())
            out = experiment_export.write_new(document, args.out)
            _emit({"status": "exported", "schema": document["schema"],
                   "experiment_id": document["experiment_id"],
                   "observations": len(document["observations"]),
                   "outcome": document["outcome"]["status"], "path": str(out)})
        elif args.growth_action == "lifecycle":
            identity_map = _read(args.identity_map) if args.identity_map else {}
            _emit(growth_lifecycle.project(
                data_dir, args.service_id, now=args.now or None,
                stale_minutes=args.stale_minutes, identity_map=identity_map))
        elif args.growth_action == "report":
            report = growth_period_report.build(
                data_dir, args.service_id, start=args.start, end=args.end,
                identity_map=_read(args.identity_map) if args.identity_map else {})
            if args.format == "md":
                print(growth_period_report.render(report), end="")
            else:
                _emit(report)
        elif args.growth_action == "plan":
            _emit(growth_learning.allocate(
                data_dir, args.service_id, human_minutes=args.minutes,
                channels=json.loads(args.channels)))
        elif args.growth_action == "advise":
            _emit(growth_learning.advise(data_dir, args.service_id))
        elif args.growth_action == "brief":
            _emit(growth_learning.brief(data_dir, args.service_id))
        elif args.growth_action == "benchmark":
            _emit(growth_learning.compare_baseline(
                _read(args.manual), _read(args.assisted)))
        elif args.growth_action == "intake":
            report = growth_intake.inspect_repository(args.repo, slug=args.slug)
            if args.read_metrics:
                report["metrics"] = growth_intake.fetch_repo_metadata(args.slug)
            contract = growth_intake.build_goal(
                report, execution_intent=args.execution_intent,
                human_minutes=args.minutes)
            output = Path(args.out)
            with output.open("x", encoding="utf-8") as handle:
                handle.write(json.dumps(contract, ensure_ascii=False, indent=2) + "\n")
            _emit({"report": report, "goal": contract, "goal_path": str(output)})
        elif args.growth_action == "observe-live":
            repos = [row.strip() for row in args.repos.split(",") if row.strip()]
            _emit(growth_metrics.observe_live(
                data_dir, args.service_id, args.phase, repos, args.handle, by=args.by))
        elif args.growth_action == "authorize":
            if args.authorize_action == "grant":
                _emit(risk_policy.grant(
                    data_dir, args.service_id, action_class=args.action_class,
                    granted_by=args.by, scope=json.loads(args.scope),
                    quota=args.quota, days=args.days))
            elif args.authorize_action == "revoke":
                _emit(risk_policy.revoke(data_dir, args.service_id, args.grant, by=args.by))
            elif args.authorize_action == "list":
                _emit({"service_id": args.service_id,
                       "grants": risk_policy.list_grants(data_dir, args.service_id)})
            else:
                raise ValueError("未知 authorize 动作")
        elif args.growth_action == "policy":
            _emit(risk_policy.explain(
                data_dir, args.service_id, action_class=args.action_class,
                scope=json.loads(args.scope)))
        elif args.growth_action == "cycle":
            if args.cycle_action == "request":
                observations = _read(args.observations) if args.observations else None
                _emit(growth_cycle.request(
                    data_dir, args.service_id, trigger=args.trigger,
                    observations=observations, question=args.question,
                    deadline_hours=args.deadline_hours, actor=args.actor,
                    cycle_id=args.cycle_id or None))
            elif args.cycle_action == "propose":
                _emit(growth_cycle.propose(
                    data_dir, args.service_id, args.cycle, _read(args.file)))
            elif args.cycle_action == "wake":
                _emit(growth_host.wake(
                    data_dir, args.service_id, args.cycle, args.adapter))
            elif args.cycle_action == "status":
                _emit(growth_cycle.status(data_dir, args.service_id, args.cycle))
            elif args.cycle_action == "resolution":
                cycle = growth_cycle.status(data_dir, args.service_id, args.cycle)
                _emit(growth_cycle_resolution.from_cycle(cycle))
            elif args.cycle_action == "execute":
                _emit(growth_cycle.execute(
                    data_dir, args.service_id, args.cycle, by=args.by))
            elif args.cycle_action == "list":
                _emit({"service_id": args.service_id,
                       "cycles": growth_cycle.list_cycles(
                           data_dir, args.service_id, limit=args.limit)})
            else:
                raise ValueError("未知 cycle 动作")
        elif args.growth_action == "memory":
            from core.domains.growth import relationship_memory
            out_path = args.out if getattr(args, "memory_action", "") == "export-feedback" else ""
            _emit(relationship_memory.handle_cli(args, data_dir), out_path)
        elif args.growth_action == "scenario":
            from core.domains.growth import service_scenarios
            _emit(service_scenarios.handle_cli(args, data_dir))
        else:
            raise ValueError(f"未知 growth 动作 {args.growth_action}")
        return 0
    except (ValueError, OSError, RuntimeError, TimeoutError) as exc:
        print(f"growth error: {exc}", file=sys.stderr)
        return 2
