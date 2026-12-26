#!/usr/bin/env python3
"""mkt —— Growovo 执行内核统一入口（架构文档 §1）。

用法:
  mkt <channel> <action> [参数] [--go] [--campaign <id>] [--only <target>] [--adhoc]

统一语义：**写操作默认 live，显式 --dry-run 或 --preview 预演**；实跑须绑定已人审 plan，或显式 --routine
且工作区 routine policy 覆盖该账号/渠道/动作。无 plan 管辖的临时发送仍可显式
**--adhoc** 放行（账本记 adhoc=true；MCP 不开放该通道，也不开放授权管理）。
  mkt status                账本聚合（channel/campaign/result）
  mkt check                 CDP 会话与各渠道登录态检查
  mkt demo                  零网络零账号演示（lint→人审→成功投递→三道拦截→账本/日结果卡）
  mkt work-demo             GTM Work OS 全闭环演示（不执行队列）
  mkt orchestrate …         按产品/目标/任务选最小岗位与表达方式
  mkt policy …              日常营销常驻授权（不开放付款等高风险动作）
  mkt capability …          18 能力域 / 40 岗位族注册表
  mkt template …            32 个交付物模板与实例校验
  mkt context/objective/work …  不可变上下文、目标与 WorkOrder
  mkt sop/deliverable/handoff …  SOP、交付验收与跨岗位交接
  mkt metric …              版本化 KPI 字典与确定性测量
  mkt work-action …         accepted 交付物→既有 plan/queue（不发送）
  mkt doctor [--selftest]   环境体检（--selftest 连跑全部离线单测）
  mkt experiment …          实验引擎：预注册→观察→人判（机器不判因果）
  mkt workflow …            可复用工作流：learn/approve/replay/runs/reconcile（版本化 + 指纹 + 运行日志）
  mkt scorecard             运营记分卡：回执与业务结果的描述性口径
  mkt gtm diagnose --facts … GTM 诊断：产品事实包→平台优先级+冷启动+放量判据（证据标签强制）
  mkt gtm design "…"      GTM 设计：对象×目标×机制×渠道 + 结果契约（只设计，不执行）
  mkt gtm handoff <json>  设计 → 候选岗位编排 + 目标契约映射（可选 --product）
  mkt optimize              优化建议（需人工决定，不自动改预算或重放）
  mkt brief "帮我营销推广 ovo"  一句话→研究/触达/互动/多波次计划（不发送、不审批）
  mkt schedule …            持久化排期：add/list/tick/status/resume
  mkt outcome …             效果归因：事件/计数台账 + 漏斗（口径非因果）
  mkt grow events|layers|journey|qualify|goal-exit
                            三层结果（G-03）：授权产品事件导入/三层汇总/个人进度/人工改资格
                            （导入与改资格默认只预演，--apply 才落盘；其余只读）
  mkt grow goal-exit …      目标退出与个体旅程（G-NEXT-2）：契约/评估/停止记录
                            （写入默认预演，--apply 才落盘；退出不提供解除）
  mkt grow signal …         信号证据包（G-NEXT-3）：登记/撤销/视图（写入默认预演）
  mkt grow preview …        变更预演（G-NEXT-3）：快照/检查/清单（只读，不批准不执行）
  mkt grow experiment …     受控实验（G-04）：设计/批准/启动/观察/分析（写入默认 dry-run）
  mkt grow change …         策略改动（G-04）：清单/人审批准/回滚（升权改动未批准不生效）
  mkt grow start …          九步启动向导（G-05）：体检→清单→身份→目标→3 条预览→风险→
                           显式 arm→调度模式→日报；不自动 arm，写入要 --apply
  mkt grow status --explain|incident --list|resume --after-reconciliation|pause
                            统一监控与恢复（G-05）：C-01 状态解释/唯一事件 ID 告警/
                            indeterminate 裁决后恢复/一键暂停

示例:
  python3 mkt.py email message --queue data/queues/er-wave7.json --dry-run  # 显式预览
  python3 mkt.py email message --queue data/queues/er-wave7.json            # 默认 live
  python3 mkt.py x publish --campaign day3 --dry-run                       # 显式预览
  python3 mkt.py reddit search --query "agent observability"
  python3 mkt.py linkedin message --url <profile> --note-file note.txt
"""
import argparse
import json
import os
import sys
from pathlib import Path

from core.execution_intent import add_execution_arguments, resolve_go

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

DATA = BASE / "data"


def _execution_go(args):
    return resolve_go(getattr(args, "go", None), getattr(args, "dry_run", False))


def _ledger():
    from core.ledger import Ledger
    return Ledger(DATA / "ledger.jsonl")


def _write_lease(route, account=""):
    from core import action_gateway
    return action_gateway.lease(DATA, account=str(account or "default"), route=route)


def _load_facts(path, what="产品事实包"):
    """读 facts JSON；文件缺失/格式错给可行动的报错，而不是裸 traceback。"""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SystemExit(f"找不到{what}文件：{p}\n"
                         "样例：data/verovo-finops/facts.json"
                         "（product/icp/baseline/goals/value_events/constraints/owned_assets）")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise SystemExit(f"{what}文件不是有效 JSON：{p}（第 {e.lineno} 行: {e.msg}）")


def _throttle():
    from core.throttle import Throttle
    return Throttle(DATA / "state")


def _report_md(d):
    lines = [f"# 运营报告（近 {d.get('window_hours')}h）", "",
             f"- 全局暂停：{'ON' if d.get('paused') else 'OFF'}",
             f"- 账本记录：{d.get('total_records', 0)}",
             f"- 抑制名单：{d.get('suppress_list_size', 0)} 条", ""]
    rows = d.get("by_channel_result") or []
    if rows:
        lines += ["| 渠道 | 结果 | 条数 |", "|---|---|---|"]
        lines += [f"| {r['channel']} | {r['result']} | {r['count']} |" for r in rows]
        lines.append("")
    attention = d.get("needs_attention") or []
    if attention:
        lines += ["## 需要关注", ""]
        lines += [f"- `{a['ts']}` {a['channel']} → {a['target']}：{a['result']}（{a['detail']}）"
                  for a in attention]
        lines.append("")
    lines.append(f"> {d.get('note', '')}")
    return "\n".join(lines)


def _status_md(d):
    rows = d.get("breakdown") or []
    lines = [f"账本合计 {d.get('total', 0)} 条", ""]
    if rows:
        lines += ["| 渠道 | campaign | 结果 | 条数 |", "|---|---|---|---|"]
        lines += [f"| {r['channel']} | {r['campaign']} | {r['result']} | {r['count']} |"
                  for r in rows]
    else:
        lines.append("（还没有账本记录——先 `mkt demo` 或跑一次队列）")
    return "\n".join(lines)


def cmd_status(args):
    d = _ledger().summary()
    if getattr(args, "format", "json") == "md":
        print(_status_md(d))
    else:
        print(json.dumps(d, ensure_ascii=False, indent=1))


def cmd_check(args):
    """CDP 会话检查（不碰任何写操作）。"""
    from core import cdp
    try:
        browser, page = cdp.connect()
    except Exception as exc:
        print(f"[ERROR] 无法连接 {cdp.CDP_URL}: {exc}")
        print("先跑 ./launch.command 启动带调试端口的 Chrome。")
        return 2
    try:
        from core.session_gate import LOGGED_IN, LOGGED_OUT, check_login
        names = {"x": "X", "gmail": "Gmail", "reddit": "Reddit",
                 "linkedin": "LinkedIn", "hn": "HN", "zhihu": "知乎"}
        results = []
        for key in names:
            state = check_login(key, connect=lambda: (browser, page))
            status = state.get("status")
            label = "OK" if status == LOGGED_IN else ("未登录" if status == LOGGED_OUT else "检查失败")
            results.append((names[key], label))
        print("CDP 会话正常。登录态: " + "；".join(f"{n}={s}" for n, s in results))
        return 0
    finally:
        cdp.release_page(page)


def cmd_pause(args):
    from core.safety import is_paused, pause_file, set_pause
    if args.off:
        set_pause(DATA, False)
        print("已恢复（全局暂停解除）。")
    elif args.on:
        inline = args.on if isinstance(args.on, str) else ""
        set_pause(DATA, True, reason=args.reason or inline or "")
        print(f"已暂停一切写操作（{pause_file(DATA)}）。恢复: mkt pause --off")
    else:
        p = is_paused(DATA)
        print(f"全局暂停: {'ON — ' + pause_file(DATA).read_text(encoding='utf-8').strip() if p else 'OFF'}")


def cmd_report(args):
    from core.safety import report
    from core.followups import Followups
    d = report(DATA, _ledger(), hours=args.hours)
    fu = Followups(DATA / "followups.jsonl")
    d["followups"] = fu.stats()
    if getattr(args, "format", "json") == "md":
        print(_report_md(d))
    else:
        print(json.dumps(d, ensure_ascii=False, indent=1))


def cmd_contacts(args):
    from core.contacts import Contacts
    c = Contacts(DATA / "contacts.jsonl")
    if args.action == "add":
        try:
            rec = c.add(**json.loads(args.json))
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            print(f"不能加入线索库：{exc}")
            if "unexpected keyword" in str(exc):
                print("platform 不是顶层字段：平台账号要放进 platforms 映射，"
                      "例如 {\"platforms\":{\"x\":\"alice\",\"email\":\"alice@example.com\"}}")
            print("字段示例：--json '{\"name\":\"Alice\",\"platforms\":{\"x\":\"alice\"}}'")
            return 2
        print(json.dumps(rec, ensure_ascii=False, indent=1))
    elif args.action == "find":
        rows = c.find(platform=args.platform, value=args.value, org=args.org,
                      text=args.text, include_dnc=args.all)
        print(f"{len(rows)} 条")
        for r in rows[:50]:
            st = r.get("state", {})
            print(f"  {r['id']}  {r.get('name', '')}  {r.get('org', '')}  "
                  f"tier{r.get('tier', '?')}  dnc={st.get('dnc', False)}  "
                  f"{json.dumps(r.get('platforms', {}), ensure_ascii=False)}")
    elif args.action == "dnc":
        try:
            c.mark(args.contact_id, dnc=True)
        except ValueError as exc:
            print(f"不能标记 DNC：{exc}")
            return 2
        print(f"{args.contact_id} 已标记 DNC")
    elif args.action == "mark":
        try:
            updates = json.loads(args.json)
            rec = c.mark(args.contact_id, **updates)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            print(f"不能更新线索：{exc}")
            return 2
        print(json.dumps(rec, ensure_ascii=False, indent=1))
    elif args.action == "import":
        print(json.dumps(c.import_legacy(args.file), ensure_ascii=False))
    return 0



def cmd_followup(args):
    from core.followups import Followups, describe
    fu = Followups(DATA / "followups.jsonl")
    act = args.action
    if act == "add":
        rec = fu.add(args.platform, args.target, source=args.source,
                     note=args.note, on=args.on or None, channel=args.channel,
                     campaign=getattr(args, "campaign", ""))
        print(describe(rec))
        print(f"  下次跟进：{rec['next_due']}")
    elif act == "due":
        rows = fu.due(args.on or None)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return 0
        if not rows:
            print("今天没有该跟的人。")
            return 0
        print(f"今天该跟 {len(rows)} 个：")
        for r in rows:
            print("  " + describe(r))
    elif act == "list":
        rows = fu.all()
        if args.stage:
            rows = [r for r in rows if r["stage"] == args.stage]
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return 0
        print(f"{len(rows)} 个对象")
        for r in rows:
            print("  " + describe(r))
    elif act == "touch":
        rec = fu.touch(args.id, args.result, note=args.note,
                       channel=args.channel, on=args.on or None,
                       campaign=getattr(args, "campaign", ""))
        print(describe(rec))
        if rec.get("next_due"):
            print(f"  下次跟进：{rec['next_due']}")
        else:
            print(f"  已关闭：{rec.get('closed_reason', '')}")
    elif act == "stats":
        st = fu.stats(args.on or None)
        if args.json:
            print(json.dumps(st, ensure_ascii=False, indent=1))
            return 0
        print(f"对象 {st['total']}｜进行中 {st['open']}｜今天到期 {st['due']}｜逾期 {st['overdue']}")
        print(f"有实质回应 {st['substantive']}｜45 天后仍在对话 {st['conversations_after_45d']}")
        for row in fu.platform_breakdown():
            print(f"  {row['platform']:<10} 共 {row['total']:>2}｜进行中 {row['open']:>2}｜实质 {row['substantive']}")
    elif act == "close":
        rec = fu.close(args.id, args.reason)
        print(f"{rec['id']} 已关闭：{rec['closed_reason']}")
    return 0


def cmd_intent(args):
    from core.intent import IntentCampaign
    act = args.action
    path = DATA / "intent" / f"{args.id}.json"
    if act == "start":
        subs = [x.strip() for x in (args.subs or "").split(",") if x.strip()]
        data = IntentCampaign.start(path, args.id, platform=args.platform or "reddit",
                                    subs=subs, started=args.on or None, owner=args.owner or "",
                                    weeks=getattr(args, "weeks", 4),
                                    weekly_target=getattr(args, "weekly_target", None))
        print(f"战术已建：{data['id']}（{data['started']} → {data['ends']}）")
        print(f"  {data['platform']}｜目标 sub：{', '.join(data['subs']) or '（未填）'}")
        return 0
    c = IntentCampaign(path)
    if act == "log":
        d = c.log(sent=args.sent or 0, deleted=args.deleted or 0,
                  replied=args.replied or 0, moved=args.moved or 0,
                  note=args.note or "", on=args.on or None)
        s = c.summary(args.on or None)
        print(f"已记录（{args.id}）：累计 {s['sent']} 条触达，回应率 {s['response_rate']:.0%}")
        return 0
    if act == "show":
        s = c.summary(args.on or None)
        print(f"{args.id}｜第 {s['week']} 周·{s['phase']}：{s['todo']}")
        print(f"  触达 {s['sent']}｜被删 {s['deleted']}（{s['deleted_rate']:.0%}）"
              f"｜回应 {s['replied']}（{s['response_rate']:.0%}）｜转私信 {s['moved']}")
        if s["weeks_behind_quota"]:
            print(f"  ⚠ 第 {'、'.join(map(str, s['weeks_behind_quota']))} 周未达每周 20 条配额")
        return 0
    if act == "verdict":
        v = c.verdict(args.on or None)
        print(f"判定：{v['verdict']}")
        print(f"  {v['reason']}")
        print(f"  数据：触达 {v['sent']}｜被删率 {v['deleted_rate']:.0%}"
              f"｜回应率 {v['response_rate']:.0%}｜转私信 {v['moved']}")
        return 0
    return 0



def cmd_reply_growth(args):
    from core import reply_growth
    act = args.action
    if act == "lint":
        errors = reply_growth.lint_registry()
        if errors:
            for error in errors:
                print(error)
            return 2
        registry = reply_growth.load_registry()
        count = sum(len(row["reply_patterns"]) for row in registry["platforms"].values())
        print("注册表自检通过：%d 个平台、%d 种回复结构" % (len(registry["platforms"]), count))
        return 0
    if act == "platforms":
        registry = reply_growth.load_registry()
        rows = [{"id": name, "name": spec["name"], "execution": spec["execution"],
                 "target_strategies": len(spec["target_strategies"]),
                 "reply_patterns": len(spec["reply_patterns"]),
                 "evidence_date": registry["evidence_date"],
                 "review_after": registry["review_after"]}
                for name, spec in sorted(registry["platforms"].items())]
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            for row in rows:
                print("- %(name)s（%(id)s）：%(target_strategies)d 种选帖策略、"
                      "%(reply_patterns)d 种回复结构｜%(execution)s" % row)
            print("只生成候选与检查，不直接发送；实际写仍走各平台既有授权路径。")
        return 0
    if act == "show":
        spec = reply_growth.platform_spec(args.platform)
        if args.json:
            print(json.dumps(spec, ensure_ascii=False, indent=1))
            return 0
        print("%s（%s）｜%s" % (spec["name"], spec["id"], spec["execution"]))
        print("  %s" % spec["automation_note"])
        print("  选帖：")
        for row in spec["target_strategies"]:
            print("  - %s：%s" % (row["name"], row["action"]))
        print("  回复：")
        for row in spec["reply_patterns"]:
            print("  - %s：%s" % (row["name"], row["structure"]))
        print("  主页：%s" % spec["profile_required_note"])
        print("  指标：%s" % "、".join(spec["metrics"]))
        print("  停止：%s" % "；".join(spec["stop_conditions"]))
        for ref in spec["source_refs"]:
            print("  来源[%s]：%s（%s）" % (ref["kind"], ref["url"], ref["note"]))
        return 0

    path = Path(args.file)
    if not path.is_file():
        print("找不到输入文件：%s" % path)
        return 2
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("输入文件必须是 JSON 对象")
    functions = {
        "target": reply_growth.assess_target,
        "draft": reply_growth.review_draft,
        "profile": reply_growth.audit_profile,
        "measure": reply_growth.measure_funnel,
        "review": reply_growth.review_case,
    }
    result = functions[act](payload)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0
    if act == "measure":
        print("分层读数（不代表因果归因）：")
        for name, value in result["counts"].items():
            print("  %s=%s" % (name, "未采集" if value is None else value))
        for name, value in result["rates"].items():
            print("  %s=%s" % (name, "未采集/分母为 0" if value is None else value))
        return 0
    print("状态：%s" % result["status"])
    if act == "review":
        for layer in ("target", "draft", "profile"):
            print("  %s：%s" % (layer, result[layer]["status"]))
    for field in ("missing_inputs", "errors", "warnings"):
        for value in result.get(field) or []:
            print("  %s：%s" % (field, value))
    if result.get("next_action"):
        print("下一步：%s" % result["next_action"])
    print("结构检查不等于语义通过、平台许可或增长证明；send_authorized=false。")
    return 0



def cmd_tactic(args):
    from core import tactics as reg
    from core.tactic_run import TacticRun, TacticRuleError, check_candidate
    from core.gates import GateError
    from core.queue import lint_queue
    act = args.action
    path = DATA / "tactics" / f"{args.id}.json" if getattr(args, "id", "") else None

    if act == "list":
        rows = reg.suggest(channel=args.channel or "", mechanism=args.mechanism or "",
                           risk_max=args.risk_max, status=args.status or "",
                           include_stale=getattr(args, "include_stale", False))
        if not rows:
            print("没有符合条件的战术（放宽 --risk-max 或加 --include-stale 再试）")
            return 0
        for t in rows:
            mech = reg.MECHANISMS[t["mechanism"]]["name"]
            print(f"- {t['id']}：{t['name']}（{t['channel']}｜{mech}｜{t['risk']}｜{t['status']}）")
            print(f"  {t['idea']}")
        print(f"\n共 {len(rows)} 条。看参数：mkt tactic show <id>；开跑：mkt tactic start <run> --tactic <id>")
        return 0

    if act == "show":
        spec = reg.spec(args.id)
        if spec is None:
            print(f"没有这个战术：{args.id}（先 mkt tactic list）")
            return 2
        mech = reg.MECHANISMS[spec["mechanism"]]
        print(f"{spec['name']}（{spec['id']}）")
        print(f"  渠道 {spec['channel']}｜机制 {mech['name']}｜风险 {spec['risk']}｜状态 {spec['status']}")
        print(f"  做法：{spec['idea']}")
        for i, s in enumerate(spec["steps"], 1):
            print(f"    {i}. {s}")
        if spec.get("quota"):
            print(f"  配额：{json.dumps(spec['quota'], ensure_ascii=False)}")
        if spec.get("formulas"):
            print(f"  内容公式：{'、'.join(spec['formulas'])}")
        if spec.get("verdict_metrics"):
            print(f"  判定指标：{'、'.join(spec['verdict_metrics'])}")
        for e in spec["evidence"]:
            print(f"  证据：{e}")
        print(f"  注意：{spec['caution']}")
        print(f"  证据日期 {spec['evidence_date']}｜{spec['revalidate_days']} 天内须复核"
              "（机会随采用人数衰减，到期先复核再用）")
        return 0

    if act == "start":
        data = TacticRun.start(path, args.id, args.tactic, owner=args.owner or "",
                               started=args.on or None, weeks=args.weeks,
                               target_list=getattr(args, "target_list", "") or "")
        print(f"战术执行已建：{data['id']}（{data['tactic']['name']}，"
              f"{data['started']} → {data['ends']}）")
        if data.get("target_list"):
            print(f"  关联目标清单：{data['target_list']}（mkt target summary 看信任节点进度）")
        print("  第 1 周是准备周：建目标清单、过账号门槛，先记录不行动")
        return 0

    if act == "draft":
        run = TacticRun(path)
        run.add_draft(args.target, args.text, formula=args.formula or "",
                      post_age_min=args.post_age, hour=args.hour, on=args.on or None)
        data = run.load()
        pending = sum(1 for e in data.get("drafts") or []
                      for it in e.get("items") or [] if not it.get("queued"))
        print(f"候选已入（{args.id}）：待导出 {pending} 条"
              + (f"｜纪律提醒 {len(data['violations'])} 条（mkt tactic show-run 查看）"
                 if data["violations"] else ""))
        return 0

    if act == "check":
        spec = reg.spec(args.tactic)
        if spec is None:
            print(f"没有这个战术：{args.tactic}")
            return 2
        try:
            warns = check_candidate(spec, target=args.target, body=args.text,
                                    formula=args.formula or "", post_age_min=args.post_age)
        except (GateError, TacticRuleError, ValueError) as exc:
            print(f"拒绝：{exc}")
            return 2
        print("通过：可以加入候选（mkt tactic draft）")
        for w in warns:
            print(f"  提醒：{w}")
        return 0

    if act == "log":
        run = TacticRun(path)
        metrics = None
        if getattr(args, "metrics", ""):
            try:
                metrics = json.loads(args.metrics)
            except json.JSONDecodeError as exc:
                print(f"--metrics 不是合法 JSON：{exc}")
                return 2
        run.log(sent=args.sent or 0, deleted=args.deleted or 0, replied=args.replied or 0,
                moved=args.moved or 0, note=args.note or "", on=args.on or None,
                metrics=metrics)
        s = run.summary(args.on or None)
        print(f"已记录（{args.id}）：累计 {s['sent']} 条，回应率 {s['response_rate']:.0%}"
              f"｜第 {s['week']} 周·{s['phase']}")
        return 0

    if act == "show-run":
        run = TacticRun(path)
        s = run.summary(args.on or None)
        print(f"{args.id}（{s['tactic']}）｜第 {s['week']} 周·{s['phase']}：{s['todo']}")
        print(f"  触达 {s['sent']}｜被删 {s['deleted']}（{s['deleted_rate']:.0%}）"
              f"｜回应 {s['replied']}（{s['response_rate']:.0%}）｜转一对一 {s['moved']}")
        print(f"  待导出候选 {s['drafts_pending']} 条｜纪律提醒 {s['violations']} 条")
        if s.get("targets"):
            t = s["targets"]
            print(f"  目标清单 {t['list']}：KOC 甜区 {t['koc_window']}/{t['total']}"
                  f"｜近 7 天互动 {t['engaged_last_7d']}｜累计再传播 {t['amplified_total']}")
        if s.get("last_metrics"):
            m = ", ".join(f"{k}={v}" for k, v in s["last_metrics"].items() if k != "on")
            print(f"  周指标：{m}")
        if s.get("ledger_sync"):
            print(f"  账本核对：committed {s['ledger_sync']['committed_total']} 条"
                  f"（campaign {s['ledger_sync']['campaign']}）")
        if s["violations"]:
            for v in run.load()["violations"][-3:]:
                print(f"  ⚠ [{v['on']}] {v['detail'][:80]}")
        return 0

    if act == "verdict":
        v = TacticRun(path).verdict(args.on or None)
        print(f"判定：{v['verdict']}")
        print(f"  {v['reason']}")
        print(f"  数据：触达 {v['sent']}｜被删率 {v['deleted_rate']:.0%}"
              f"｜回应率 {v['response_rate']:.0%}｜转一对一 {v['moved']}｜纪律提醒 {v['violations']}")
        return 0

    if act == "export":
        run = TacticRun(path)
        try:
            queue = run.as_queue_items(args.campaign or "")
        except TacticRuleError as exc:
            print(f"不能导出：{exc}")
            return 2
        errs = lint_queue(queue)
        if errs:
            print("队列未通过编辑期检查，不落盘：")
            for e in errs:
                print(f"  - {e}")
            return 2
        out = DATA / "queues" / f"{queue['campaign']}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(queue, ensure_ascii=False, indent=1) + "\n",
                       encoding="utf-8")
        print(f"队列已写：{out}（{len(queue['items'])} 条，已过编辑期检查）")
        print("  发送走既有路径：人审与 dry-run 之后再实跑（mkt queue run 先看 dry-run）")
        return 0

    if act == "sync":
        try:
            summary = TacticRun(path).sync_from_ledger(DATA)
        except TacticRuleError as exc:
            print(f"不能核对：{exc}")
            return 2
        print(f"账本核对：campaign {summary['campaign']} 共 committed {summary['committed_total']} 条")
        for d, n in sorted(summary["by_date"].items()):
            print(f"  {d}：{n}")
        return 0

    if act == "stale":
        rows = reg.stale(args.on or None)
        if not rows:
            print("没有到期战术：全部在复核期内")
            return 0
        for r in rows:
            print(f"- {r['id']}（{r['name']}）：证据 {r['evidence_date']}，"
                  f"已 {r['days_since']} 天未复核（配 {r['revalidate_days']} 天）")
        print("到期战术先复核证据再继续用：机会随采用人数衰减，老参数可能已失效")
        return 0

    if act == "forbidden":
        for f in reg.FORBIDDEN:
            print(f"- {f['name']}：{f['why']}")
            print(f"  证据：{f['evidence']}")
        return 0

    if act == "recommend":
        facts_file = Path(args.facts)
        if not facts_file.is_file():
            print(f"找不到产品事实包：{facts_file}")
            return 2
        facts = json.loads(facts_file.read_text(encoding="utf-8"))
        from core import strategy_portfolio
        adapter = args.planner_adapter
        if not (args.proposal or args.request_only or adapter):
            adapter = strategy_portfolio.configured_adapter(DATA)
        context = json.loads(Path(args.context).read_text()) if args.context else {}
        proposal = json.loads(Path(args.proposal).read_text()) if args.proposal else None
        rec = reg.recommend(facts, args.goal or "", phase=args.phase, data=DATA, adapter=adapter,
                            strategy_context=context, proposal=proposal,
                            risk_max=args.risk_max, max_picks=args.top,
                            include_stale=args.include_stale)
        if args.request_only or args.json:
            print(json.dumps(rec["portfolio"]["request"] if args.request_only else rec, ensure_ascii=False, indent=2))
            return 0
        if rec["selection_mode"] == "host_decision":
            plan = rec["portfolio"]["plan"]
            print(f"宿主决定：{plan['decision']}，{plan['reason']}")
            for phase in plan["phases"]:
                print(f"{phase['start_when']} / {phase['scope']}：{'、'.join(phase['choices'])}；观察 {phase['observe']}")
            print(f"重审条件：{plan['revisit_when']}")
            return 0
        print("以下是可复现的检索基线。用 --request-only 交给当前宿主组合，或传 --planner-adapter。")
        print(f"战术组合（目标族 {rec['family']}｜阶段 {rec['phase']}｜风险上限 {rec['risk_max']}）：")
        for i, p in enumerate(rec["picks"], 1):
            print(f"{i}. {p['name']}（{p['id']}｜{p['mechanism_name']}｜{p['channel']}｜{p['risk']}）")
            print(f"   {p['idea']}")
            print(f"   入选理由：{'；'.join(p['why'])}")
        for n in rec["notes"]:
            print(f"  注：{n}")
        print("看全文与执行参数：mkt tactic show <id>；开跑：mkt tactic start <run> --tactic <id>")
        return 0

    if act == "lint":
        errs = reg.lint()
        if errs:
            for e in errs:
                print(e)
            return 2
        print(f"注册表自检通过：{len(reg.TACTICS)} 条战术、{len(reg.MECHANISMS)} 个机制族、"
              f"{len(reg.FORBIDDEN)} 条已证伪做法")
        return 0
    return 0




def cmd_watch(args):
    from core.watch import (KIND_TACTICS, WatchError, WatchList,
                            local_file_fetcher)
    act = args.action
    path = DATA / "watch" / f"{args.id}.json" if getattr(args, "id", "") else None

    def _local_kwargs():
        """显式本地模式：只给 file:// 用一个只读本地文件的抓取器。"""
        if not getattr(args, "allow_local_file", False):
            return {}
        return {"allow_local_file": True, "file_fetcher": local_file_fetcher}

    if act == "start":
        try:
            WatchList.start(path, args.id, owner=args.owner or "")
        except WatchError as exc:
            print(f"不能创建监控：{exc}")
            return 2
        print(f"监控清单已建：{args.id}")
        print("  加监控项：mkt watch add <id> --url <对手页面> --kind price|status|changelog"
              " --competitor <名称>（加时即抓基线快照）")
        print("  cron 定期跑：mkt watch check <id>（变化自动产出事件并联动承接战术）")
        return 0

    if act == "add":
        try:
            entry = WatchList(path).add(args.url, args.kind, args.competitor,
                                        note=args.note or "",
                                        **_local_kwargs())
        except WatchError as exc:
            print(f"不能加入：{exc}")
            return 2
        print(f"已监控 {entry['competitor']} 的 {entry['kind']} 页"
              f"（基线快照 {entry['baseline_len']} 字符）")
        fetch = entry.get("last_fetch") or {}
        if fetch.get("mode") == "pinned" and fetch.get("pinned_ip"):
            print(f"  抓取：已校验 {len(fetch.get('resolved_ips') or [])} 个地址，"
                  f"连接固定到 {fetch['pinned_ip']}")
        if entry.get("last_final_url") and entry["last_final_url"] != entry["url"]:
            print(f"  实际抓取地址（重定向后）：{entry['last_final_url']}")
        print("  变化时只记 page_content_changed；人工核实后才谈涨价/故障："
              f"{'、'.join(KIND_TACTICS[entry['kind']])}")
        return 0

    if act == "remove":
        try:
            WatchList(path).remove(args.url)
        except WatchError as exc:
            print(f"不能移除：{exc}")
            return 2
        print(f"已移除：{args.url}")
        return 0

    if act == "check":
        result = WatchList(path).check(**_local_kwargs())
        print(f"检查 {result['checked']} 项：{len(result['events'])} 个变化"
              + (f"｜抓取失败 {result['failed']} 项（不改基线）"
                 if result["failed"] else ""))
        for e in result["events"]:
            print(f"  ⚡ [{e['kind']}] {e['competitor']}（{e['on']}）："
                  f"{e['diff'] or '内容已变化'}")
            print(f"     事件：{e['event_type']}｜{e['verification']}"
                  "（人工核实前不宣称涨价/故障）")
            print(f"     候选承接：{'、'.join(e['tactics'])}（mkt tactic show 看打法）")
            print(f"     核实：mkt watch confirm {args.id} {e['id']} "
                  "--claim price_change|status_incident|rejected --by <谁> --note <依据>")
        if not result["events"]:
            print("  无实质变化；下次 cron 再查")
        return 0

    if act == "events":
        rows = WatchList(path).events(limit=args.n or 20)
        if not rows:
            print("还没有变化事件")
            return 0
        for e in rows:
            state = e.get("verification", "needs_review")
            claim = e.get("claim") or "content_changed"
            print(f"- [{e['on']}] {e['competitor']} {e['kind']}"
                  f"｜{state}/{claim}：{e['diff'] or '变化'}"
                  f" → {'、'.join(e['tactics'])}")
        return 0

    if act == "confirm":
        try:
            record = WatchList(path).confirm_event(
                args.event_id, claim=args.claim, by=args.by or "",
                note=args.note or "")
        except WatchError as exc:
            print(f"不能记录人工核实：{exc}")
            return 2
        print(f"已记录人工核实：{record['event_id']} → {record['claim']}"
              f"（by {record['by']}）；原事件与快照不改")
        return 0

    if act == "summary":
        s = WatchList(path).summary()
        print(f"监控清单 {s['list']}：{s['entries']} 项（{s['by_kind']}），"
              f"已变化 {s['changed']} 项，累计事件 {s['events_total']} 条")
        return 0
    return 0




def cmd_target(args):
    from core.targeting import TargetList, TargetingError, score_candidate
    act = args.action
    path = DATA / "targets" / f"{args.id}.json" if getattr(args, "id", "") else None

    if act == "start":
        try:
            data = TargetList.start(path, args.id, niche=args.niche or "",
                                    owner=args.owner or "")
        except TargetingError as exc:
            print(f"不能创建清单：{exc}")
            return 2
        print(f"目标清单已建：{data['id']}"
              + (f"（{data['niche']}）" if data["niche"] else ""))
        print("  加入候选：mkt target add <id> --platform x --handle <账号> --followers <数>"
              " [--engagement-rate 0.032] [--sponsored-recent 0] [--niche-match]")
        print("  先打谁由信任价格决定（KOC 甜区=1 千-5 万粉、商单少于 3、互动率高于同档基准）")
        return 0

    if act == "score":
        try:
            s = score_candidate({
                "followers": args.followers,
                "engagement_rate": float(args.engagement_rate) if args.engagement_rate else None,
                "sponsored_recent": args.sponsored_recent if args.sponsored_recent is not None else None,
                "niche_match": args.niche_match or None,   # 不传=未知（1.0），不是不匹配
            })
        except TargetingError as exc:
            print(f"不能评分：{exc}")
            return 2
        print(f"信任价格评分：{s['score']} 分（档位 {s['tier']}）")
        for r in s["reasons"]:
            print(f"  - {r}")
        return 0

    if act == "add":
        tl = TargetList(path)
        try:
            t = tl.add(args.platform, args.handle, args.followers,
                       engagement_rate=float(args.engagement_rate) if args.engagement_rate else None,
                       sponsored_recent=args.sponsored_recent if args.sponsored_recent is not None else None,
                       niche_match=args.niche_match or None,
                       note=args.note or "", on=args.on or None)
        except TargetingError as exc:
            print(f"不能加入：{exc}")
            return 2
        print(f"已入清单 {args.id}：{t['key']}（{t['score']} 分·{t['tier']}）")
        for r in t["reasons"][:2]:
            print(f"  - {r}")
        return 0

    if act == "list":
        data = TargetList(path).load()
        rows = sorted(data["targets"], key=lambda t: (-t["score"], t["key"]))
        for t in rows:
            mark = "★" if t.get("in_koc_window") else " "
            print(f"{mark} {t['score']:>3} {t['key']:<28} {t['stage']:<11} 粉丝 {t['followers']:,}")
        print(f"\n共 {len(rows)} 个（★=KOC 甜区）；下一步接触：mkt target next {args.id}")
        return 0

    if act == "next":
        rows = TargetList(path).next_batch(args.n or 5)
        if not rows:
            print("没有待接触的候选（全部已接触或清单为空）")
            return 0
        for i, t in enumerate(rows, 1):
            print(f"{i}. {t['key']}（{t['score']} 分·{t['tier']}）：{t['reasons'][0] if t['reasons'] else ''}")
        print("接触原则：先给价值（引用其观点并署名/用其内容做案例），共创而非投放")
        return 0

    if act == "advance":
        tl = TargetList(path)
        try:
            t = tl.advance(args.handle, args.stage, note=args.note or "", on=args.on or None)
        except TargetingError as exc:
            print(f"不能推进：{exc}")
            return 2
        print(f"{t['key']} → {t['stage']}（阶段只进不退；engaged/amplified 会进战术判定）")
        return 0

    if act == "summary":
        print(TargetList(path).render_summary(args.on or None))
        return 0
    return 0




def cmd_grow_reply(args):
    from core.domains.growth import grow_cli

    grow_cli.configure(DATA, _execution_go, _emit)
    return grow_cli.cmd_grow_reply(args)

def cmd_grow_goal_exit(args):
    from core.domains.growth import grow_cli

    grow_cli.configure(DATA, _execution_go, _emit)
    return grow_cli.cmd_grow_goal_exit(args)

def cmd_grow_signal(args):
    from core.domains.growth import grow_cli

    grow_cli.configure(DATA, _execution_go, _emit)
    return grow_cli.cmd_grow_signal(args)

def cmd_grow_preview(args):
    from core.domains.growth import grow_cli

    grow_cli.configure(DATA, _execution_go, _emit)
    return grow_cli.cmd_grow_preview(args)

def cmd_grow_handoff(args):
    from core.domains.growth import grow_cli

    grow_cli.configure(DATA, _execution_go, _emit)
    return grow_cli.cmd_grow_handoff(args)

def cmd_grow_serve(args):
    from core.domains.growth import grow_cli

    grow_cli.configure(DATA, _execution_go, _emit)
    return grow_cli.cmd_grow_serve(args)

def cmd_grow(args):
    from core.domains.growth import grow_cli

    grow_cli.configure(DATA, _execution_go, _emit)
    return grow_cli.cmd_grow(args)



def cmd_retro(args):
    from core.domains.campaigns import retro_cli

    return retro_cli.cmd_retro(args, data_dir=DATA, base_dir=BASE,
                               load_facts=_load_facts)

def _git_first_recorded(claims):
    """用 git 历史给没有日期的记录定一个可追溯的「首次记录日」。

    这不是来源发布日期，是这条经验第一次进入经验库的日期；只在采集核验里
    当 observed_at 用，并在 ingest.date_basis 里写明。
    """
    import subprocess
    target = "docs/playbooks/经验库/experience.jsonl"
    out = {}
    for claim in claims:
        if not claim:
            continue
        try:
            proc = subprocess.run(
                ["git", "log", "--format=%ad", "--date=short", f"-S{claim}", "--", target],
                cwd=BASE, capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            continue
        dates = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        if dates:
            out[claim] = dates[-1]
    return out


def cmd_exp(args):
    from core import experience
    if args.action == "assess":
        row = json.loads(Path(args.file).read_text(encoding="utf-8"))
        payload = experience.assess_eligibility(row, purpose=args.purpose, on=args.on or None)
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0 if payload["eligible"] else 2
    if args.action == "adopt":
        rows = experience.load()
        dates = None
        if getattr(args, "date_from_git", False):
            def _sup(row):
                try:
                    return int(row.get("support") or 0)
                except (TypeError, ValueError):
                    return 0
            pending = [r.get("claim") for r in rows
                       if (_sup(r) >= args.min_support
                           and len(r.get("sources") or []) >= args.min_support
                           and not (r.get("collected_at") or r.get("published")
                                    or r.get("observed_at")))]
            dates = _git_first_recorded(pending)
        new, report = experience.adopt_rows(rows, min_support=args.min_support,
                                            on=args.on or None, dates=dates,
                                            revisit_leads=getattr(args, "revisit_leads", False))
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=1))
        else:
            print(f"共 {report['total']} 条：已有类型 {report['already_typed']}，"
                  f"补成多源实践 {report['multi_source']}，标为单源线索 {report['lead']}")
            for pid, n in sorted(report["platforms"].items()):
                print(f"  {pid}: +{n}")
            if not args.apply:
                print("\ndry-run：没有写盘；加 --apply 写回 experience.jsonl")
        if args.apply:
            path = experience.save_rows(new)
            print(f"已写回 {path}：{report['multi_source']} 条多源实践，"
                  f"{report['lead']} 条单源线索")
        return 0
    if args.action == "usable":
        rows = experience.eligible(args.platform, purpose="craft")[:args.limit]
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        elif not rows:
            print("没有通过内容工艺口径的经验；先跑 mkt exp adopt --apply")
        else:
            for r in rows:
                kind = experience.normalize_knowledge_type(r.get("knowledge_type"))
                print(f"- [{kind}] {r['claim']}")
                if r.get("action"):
                    print(f"  → {r['action']}")
        return 0
    if args.action == "show":
        print(experience.render(args.platform))
    elif args.action == "coverage":
        fresh = experience.freshness()
        for pid, n in experience.coverage().items():
            q = [x for x in experience.stale() if x["platform"] == pid]
            newest = q[0]["newest_days"] if q else None
            age = f"最新 {newest} 天前" if newest is not None else "无发布时间"
            print(f"  {pid:<18} {n:>3} 条   {age}")
        by_type = {}
        for row in experience.load():
            kind = experience.normalize_knowledge_type(row.get("knowledge_type"))
            by_type[kind or "unknown"] = by_type.get(kind or "unknown", 0) + 1
        print("\n证据轨道：" + "，".join(f"{k} {v}" for k, v in
              sorted(by_type.items(), key=lambda x: -x[1])))
        print(f"窗口 {fresh['window_days']} 天：{fresh['fresh_claims']}/{fresh['claims']} 条在窗口内"
              f"，{'达标' if fresh['meets_window'] else '不达标（需要重采）'}")
    elif args.action == "stale":
        plan = experience.maintenance_plan()
        print(f"维护窗口 {plan['window_days']} 天，每平台目标 {plan['target_per_platform']} 条，"
              f"建议每 {plan['refresh_cadence_days']} 天重采一次")
        print(f"命令：{plan['command']}\n")
        for x in plan["platforms_needing_refresh"]:
            print(f"  待刷新 {x['name']:<10} {x['claims']:>3} 条  {x['why']}")
        if not plan["platforms_needing_refresh"]:
            print("  全部在窗口内。")
    return 0


def cmd_voice(args):
    from core import voice
    if args.action == "show":
        print(voice.render(args.platform))
    elif args.action == "draft":
        d = voice.draft(args.platform, hook=args.hook or "", what=args.what or "",
                        ask=args.ask or "")
        print(f"# {args.platform} 的开头 · {d['tone']}")
        print()
        for i, x in enumerate(d["drafts"], 1):
            print(f"{i}. {x['opener']}")
        print()
        print(f"长度：{d['length']}｜别这么写：" + "；".join(d["taboos"]))
    elif args.action == "lint":
        text = args.text or getattr(args, "body", "") or ""
        if args.file:
            text = Path(args.file).read_text(encoding="utf-8")
        if not text.strip():
            print("需要正文：用 --text 或位置参数传要检查的文字；空文本不能当作通过",
                  file=sys.stderr)
            return 2
        problems = voice.lint(args.platform, text)
        if not problems:
            print("这条可以用。")
            return 0
        print(f"{len(problems)} 个问题：")
        for p in problems:
            print(f"  - {p}")
        return 2
    elif args.action == "plain":
        from core import expression
        text = args.text or getattr(args, "body", "") or ""
        if args.file:
            text = Path(args.file).read_text(encoding="utf-8")
        if not text.strip():
            print("需要正文：用 --text 或位置参数传要检查的文字；空文本不能当作通过",
                  file=sys.stderr)
            return 2
        if args.fix:
            fixed, _hits = expression.fix(text)
            print(fixed)
            return 0
        res = expression.check(text)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            print(expression.render(res))
        return 0 if res["ok"] else 2
    return 0


def cmd_content(args):
    from core.domains.campaigns import content_cli

    return content_cli.cmd_content(args)

def cmd_result(args):
    from core.domains.campaigns import outcome_cli

    return outcome_cli.cmd_result(args, data_dir=DATA, ledger=_ledger)


def cmd_opportunity(args):
    from core.domains.campaigns import outcome_cli

    return outcome_cli.cmd_opportunity(args, load_facts=_load_facts)


def cmd_signal_interpretation(args):
    from core.domains.campaigns import outcome_cli

    return outcome_cli.cmd_signal_interpretation(args)


def cmd_value_chain(args):
    from core.domains.campaigns import outcome_cli

    return outcome_cli.cmd_value_chain(args)


def cmd_artifact(args):
    from core.domains.campaigns import outcome_cli

    return outcome_cli.cmd_artifact(args)



def _business_command(fn):
    """Consistent CLI failure semantics for the business work OS."""
    def wrapped(args):
        try:
            return fn(args) or 0
        except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
            from core import error_semantics
            payload = getattr(exc, "payload", None)
            if isinstance(payload, dict):
                print(json.dumps(payload, ensure_ascii=False, indent=1))
            elif os.environ.get("GROWOVO_ERROR_JSON") == "1":
                print(json.dumps(error_semantics.describe(exc), ensure_ascii=False, indent=1))
            else:
                print("业务操作被拒绝：" + "\n".join(
                    error_semantics.human_lines(error_semantics.describe(exc))), file=sys.stderr)
            return 2
    return wrapped


def _load_structured(path):
    text = Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]


def _emit(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0


@_business_command
def cmd_policy(args):
    from core import execution_policy
    if args.action == "enable":
        actions = [x.strip() for x in args.actions.split(",") if x.strip()] or None
        if actions is None:
            actions = ["email:message"]
            print("提示：未指定 --actions，默认只授权 email:message；其他动作请显式列出。",
                  file=sys.stderr)
        accounts = [x.strip() for x in args.accounts.split(",") if x.strip()] or None
        days = None if args.days == 0 else args.days
        if days is None:
            print("警告：--days 0 表示常驻授权不过期；仅在你有明确理由时使用。", file=sys.stderr)
        try:
            policy = execution_policy.authorize(DATA, by=args.by, actions=actions,
                                                accounts=accounts, days=days,
                                                identities=args.identity or None,
                                                require_identity=args.require_identity,
                                                observe_identity=args.observe_account)
        except ValueError as exc:
            print(f"授权失败：{exc}", file=sys.stderr)
            return 2
        return _emit(policy)
    if args.action == "disable":
        return _emit(execution_policy.revoke(DATA, by=args.by))
    if args.action == "list-actions":
        return _emit({"routine_actions": execution_policy.list_routine_actions()})
    if args.action == "migrate-identity":
        from core import account_identity
        try:
            result = account_identity.migrate_identity(
                DATA, by=args.by, identities=args.identity or [],
                apply=bool(getattr(args, "apply", False)))
        except ValueError as exc:
            print(f"迁移失败：{exc}", file=sys.stderr)
            return 2
        return _emit(result)
    if args.action == "identity":
        from core import account_identity
        return _emit(account_identity.identity_status(DATA))
    if args.action == "check":
        allowed = execution_policy.allows(DATA, args.channel, args.action_name,
                                          account=args.account,
                                          platform_user_id=args.platform_user_id or None)
        _emit({"allowed": allowed, "channel": args.channel, "action": args.action_name,
               "account": args.account})
        return 0 if allowed else 2
    policy = execution_policy.get_policy(DATA)
    if isinstance(policy, dict):
        warnings = []
        if not policy.get("expires_at"):
            warnings.append("该常驻授权没有有效期；建议用 --days 重新启用，或显式接受长期授权")
        broad = sorted(set(policy.get("allow_actions") or []) - {"email:message"})
        if broad:
            warnings.append("该常驻授权包含非默认动作：" + "、".join(broad)
                            + "；请确认仍是当前需要的最小范围")
        if warnings:
            policy = dict(policy, warning=warnings[0], warnings=warnings)
    return _emit(policy)


@_business_command
def cmd_cycle(args):
    """夜间互动循环：通知优先 → 实时选路 → 额度/间隔 → 逐条写。

    本命令逐条经过 action_runner，并显式选择 browser-attach 传输；不走通用
    CDP 身份或 plan/routine 预检，授权由 data/policies/owner-attested-*.json
    的 owner_attested_session 独立承担。run 默认 live，--dry-run 才预览；暂停、
    DNC、页面身份、日预算、回读、账本、任务结果和统一操作日志全部保留。
    """
    import datetime as _dt
    from core import engagement_cycle as cycle

    def _when():
        text = str(getattr(args, "now", "") or "").strip()
        if not text:
            return cycle._now()
        got = _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if got.tzinfo is None:
            got = got.replace(tzinfo=_dt.datetime.now().astimezone().tzinfo)
        return got

    def _queue_path():
        return Path(str(getattr(args, "queue", "") or "")
                    or (DATA / "state" / "engagement-queue.json"))

    def _log(message):
        print(message, file=sys.stderr)

    if args.action == "smoke":
        got = cycle.smoke()
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "policy":
        # 只读：这一波按哪份文件、哪些键还是代码缺省、哪里自相矛盾。
        from core import policy_source
        if getattr(args, "lint", False):
            from core import policy_lint
            got = policy_lint.lint(DATA)
            _emit(got)
            return 0 if got.get("status") in ("PASS", "PASS_WITH_GAP") else 2
        if getattr(args, "usage", False):
            from core import policy_lint
            _emit(policy_lint.usage(DATA))
            return 0
        got = policy_source.display(DATA)
        _emit(got)
        return 0 if got.get("status") in ("ok", "missing") else 2

    if args.action == "feasibility":
        from core import cycle_feasibility
        try:
            receipt, path = cycle_feasibility.evaluate(DATA, args.file)
        except (ValueError, OSError, RuntimeError) as exc:
            _emit({"ok": False, "reason": str(exc)})
            return 2
        _emit({"ok": receipt["feasible"], "receipt": str(path), **receipt})
        return 0 if receipt["feasible"] else 3

    if args.action == "quota":
        return _emit(cycle.quota_snapshot(DATA, now=_when()))

    if args.action == "notifications":
        from core import notification_outbox
        items = notification_outbox.pending(DATA)
        _emit({"ok": True, "pending": len(items), "items": items,
               "outbox": str(DATA / "state" / "notification-outbox.jsonl")})
        return 0
    if args.action == "ack-rate-limit":
        try:
            _emit(cycle.acknowledge_rate_limit(DATA, args.night, args.channel,
                                              by=args.by, evidence=args.evidence))
        except (RuntimeError, ValueError) as exc:
            _emit({"ok": False, "reason": str(exc)})
            return 2
        return 0
    if args.action == "progress":
        from core import business_progress
        rows = business_progress.events(
            DATA, job_id=str(getattr(args, "job_id", "") or ""),
            wave_id=str(getattr(args, "wave", "") or ""),
            event_type=str(getattr(args, "event_type", "") or ""),
            limit=int(getattr(args, "limit", 20) or 20))
        if getattr(args, "json", False):
            _emit({"count": len(rows), "events": rows,
                   "path": str(DATA / business_progress.FILENAME)})
        elif not rows:
            print("暂无业务进展记录。")
        else:
            for row in rows:
                print(business_progress.render(
                    row, include_technical=bool(getattr(args, "technical", False))))
                print()
        return 0

    if args.action == "report":
        if getattr(args, "file", ""):
            from core import cycle_scheduler
            got = cycle_scheduler.status(DATA, args.file)
            _emit(got)
            return 0 if got["settlement"]["due"] == got["settlement"]["terminal"] and all(
                row["status"] == "succeeded" for row in got["jobs"]
                if row["kind"] == "wave" and cycle_scheduler._now(row["at"]) <= _when()) else 2
        from core import cycle_report
        got = cycle_report.build_report(
            DATA, night=str(getattr(args, "night", "") or ""),
            scheduled_only=bool(getattr(args, "scheduled_only", False)))
        _emit(got)
        return 0 if got.get("status") == "complete" else 2

    if args.action == "receipts":
        from core import receipt_audit
        got = receipt_audit.audit(
            DATA, night=str(args.night or ""),
            scheduled_only=bool(getattr(args, "scheduled_only", False)),
            live=bool(getattr(args, "live", False)))
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "postmortem":
        from core import cycle_postmortem
        got = cycle_postmortem.build(
            DATA, night=str(getattr(args, "night", "") or ""), now=_when(),
            case_id=str(getattr(args, "case_id", "") or ""),
            operator=str(getattr(args, "by", "") or ""),
            scheduled_only=bool(getattr(args, "scheduled_only", False)))
        saved = cycle_postmortem.write(
            DATA, got, out=str(getattr(args, "out", "") or ""),
            overwrite=bool(getattr(args, "force", False)))
        # 输出始终是 JSON（与其他 cycle 子命令一致）；人类可读摘要走 stderr。
        if not getattr(args, "json", False):
            print(cycle_postmortem.render(got), file=sys.stderr)
            print("已写入 %s" % saved["path"], file=sys.stderr)
        _emit(dict(got, saved=saved))
        return 0 if got.get("status") == "complete" else 2

    if args.action == "observe":
        from core import business_observations
        got = business_observations.import_observation(
            DATA, _load_structured(args.file), night=str(args.night or ""),
            phase=str(args.phase or ""), by=str(args.by or ""), apply=bool(args.apply))
        _emit(got)
        return 0

    if args.action == "readiness":
        from core import cycle_readiness
        got = cycle_readiness.assess(
            DATA, queue_path=getattr(args, "queue", "") or None,
            jobs_file=getattr(args, "file", "") or None,
            job_id=str(getattr(args, "job_id", "") or ""),
            wave=str(getattr(args, "wave", "") or ""), now=_when(),
            # 0 表示"取策略 window.budget_sec"，由 core 统一解析。
            budget_sec=int(getattr(args, "budget_sec", 0) or 0),
            max_actions=int(getattr(args, "max_actions", 0) or 0))
        if getattr(args, "save", False):
            evidence = cycle_readiness.save_report(DATA, got, now=_when())
            got = dict(got, evidence=evidence, sha256=evidence["sha256"],
                       path=evidence["path"], writes=1, read_only=False,
                       execution_read_only=True)
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "launch":
        from core import launch_control
        try:
            got = launch_control.assess(
                DATA, jobs_file=args.file, job_id=str(args.job_id or ""),
                now=_when(), save=bool(args.save))
        except (OSError, ValueError, RuntimeError) as exc:
            _emit({"ok": False, "reason": str(exc), "writes": 0, "sends": 0})
            return 2
        _emit(got)
        return 0 if got["launch"]["state"] in {
            "READY_TO_RUN", "RUNNING", "PARTIAL", "COMPLETED"} else 2

    if args.action in ("baseline-status", "baseline-rotate"):
        from core import run_manifest
        try:
            if args.action == "baseline-status":
                got = run_manifest.source_baseline_status(
                    DATA, night=args.night, source_dir=Path(__file__).resolve().parent)
                _emit(got)
                return 0
            got = run_manifest.rotate_source_baseline(
                DATA, night=args.night, source_dir=Path(__file__).resolve().parent,
                by=args.by, reason=args.reason, expected_current=args.expected_current)
        except (ValueError, OSError) as exc:
            _emit({"ok": False, "reason": str(exc)})
            return 2
        _emit(got)
        return 0

    if args.action in ("jobs-approve", "jobs-preview"):
        from core import scheduled_scope
        if args.action == "jobs-approve" and getattr(args, "file", ""):
            from core import cycle_feasibility
            try:
                cycle_feasibility.require_feasible(DATA, args.file)
            except cycle_feasibility.FeasibilityError as exc:
                _emit({"ok": False, "reason": str(exc),
                       "feasibility": exc.receipt})
                return 3
            except (ValueError, OSError, RuntimeError) as exc:
                _emit({"ok": False,
                       "reason": "feasibility_check_failed: %s" % exc})
                return 2
        try:
            _emit(scheduled_scope.approve(DATA, args.file, by=getattr(args, "by", ""),
                                          preview=args.action == "jobs-preview"))
        except (ValueError, OSError, RuntimeError) as exc:
            _emit({"ok": False, "reason": str(exc)})
            return 2
        return 0

    if args.action == "jobs-serve":
        from core import cycle_scheduler
        go = _execution_go(args)
        if json.loads(Path(args.file).read_text()).get("mode") == "adaptive_window":
            from core import window_dispatch
            try:
                result = window_dispatch.serve(DATA, args.file, go=go, adapter=args.planner_adapter,
                                               once=args.once, poll_sec=args.poll_sec)
            except (ValueError, KeyError, OSError, RuntimeError) as exc:
                result = {"ok": False, "reason": str(exc)}
            _emit(result)
            return 0 if result["ok"] else 2
        if go:
            from core import scheduled_build, scheduled_scope
            try:
                build = scheduled_scope.pinned_build(DATA, args.file)
                if build:
                    exit_code = scheduled_build.tick(DATA, args.file, build, args)
                    if exit_code is not None:
                        return exit_code
            except (ValueError, OSError) as exc:
                _emit({"ok": False, "reason": str(exc), "executed": 0})
                return 2
        got = cycle_scheduler.serve(
            DATA, args.file, go=go, once=bool(args.once), poll_sec=float(args.poll_sec),
            max_jobs=int(args.max_jobs or 1))
        from core import business_progress
        for progress in got.get("business_progress") or []:
            print(business_progress.render(progress), file=sys.stderr)
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action in ("jobs-tick", "jobs-status"):
        from core import cycle_scheduler
        if args.action == "jobs-tick":
            go = _execution_go(args)
            if go:
                from core import scheduled_build, scheduled_scope
                try:
                    build = scheduled_scope.pinned_build(DATA, args.file)
                    if build:
                        exit_code = scheduled_build.tick(DATA, args.file, build, args)
                        if exit_code is not None:
                            return exit_code
                except (ValueError, OSError) as exc:
                    _emit({"ok": False, "reason": str(exc), "executed": 0})
                    return 2
            got = cycle_scheduler.tick(DATA, args.file, now=_when(), go=go,
                                       max_jobs=int(args.max_jobs or 1),
                                       job_id=str(getattr(args, "job_id", "") or ""))
        else:
            got = cycle_scheduler.status(DATA, args.file, now=_when())
        if args.action == "jobs-tick":
            from core import business_progress
            for progress in got.get("business_progress") or []:
                print(business_progress.render(progress), file=sys.stderr)
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "jobs-rebind":
        # 只换构建与源码，内容授权原样；内容有任何变化就拒绝，必须重新审批。
        from core import scheduled_scope
        try:
            got = scheduled_scope.rebind(DATA, args.file, by=str(args.by or ""), now=_when())
        except (ValueError, OSError) as exc:
            _emit({"ok": False, "reason": str(exc), "writes": 0})
            return 2
        _emit(got)
        return 0

    if args.action == "pending-auth":
        from core import browser_write
        return _emit(browser_write.pending_authorization(DATA))

    if args.action == "attach":
        from core.browser_attach import BridgeError, BrowserAttach
        attach = BrowserAttach(getattr(args, "session", "") or cycle.bridge_session(
            cycle.load_policy(DATA)) or "ovo-night-run")
        out = {"ok": False, "session": attach.session, "tabs": [], "identities": {}}
        try:
            out["tabs"] = [{"tabId": t.get("tabId"), "site": t.get("site"),
                            "url": str(t.get("url") or "")[:160],
                            "title": str(t.get("title") or "")[:80]}
                           for t in attach.list_tabs()]
        except BridgeError as exc:
            out.update(error=exc.code, message=str(exc))
            _emit(out)
            return 2
        for site in ("x", "github", "discord"):
            try:
                tab = attach.attach_site(site)
                out["identities"][site] = attach.observe_identity(site, tab)
            except BridgeError as exc:
                out["identities"][site] = {"enforced": False, "error": exc.code,
                                           "message": str(exc)}
        out["ok"] = all(row.get("handle") for row in out["identities"].values())
        _emit(out)
        return 0 if out["ok"] else 2

    if args.action == "inbox":
        rows = cycle.collect_inbox(DATA, lookback_hours=getattr(args, "lookback_hours", 0) or None,
                                   session=getattr(args, "session", "") or "", log=_log)
        got = cycle.merge_inbox(DATA, rows, queue_path=_queue_path())
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "inbox-update":
        got = cycle.update_inbox(DATA, _load_structured(args.file), queue_path=_queue_path(),
                                 by=str(args.by or ""))
        _emit(got)
        return 0 if got.get("ok") and not got.get("rejected") else 2

    if args.action == "inbox-status":
        from core import inbox_tracking
        got = inbox_tracking.status_report(
            DATA, _queue_path(), stale_minutes=int(getattr(args, "stale_minutes", 60) or 60))
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "enqueue":
        got = cycle.enqueue(DATA, _load_structured(args.file), queue_path=_queue_path(),
                            now=_when())
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "plan":
        from core.ledger import Ledger
        from core.throttle import Throttle
        policy = cycle.load_policy(DATA)
        path = _queue_path()
        got = cycle.plan(cycle.load_queue(path), policy,
                         ledger=Ledger(DATA / "ledger.jsonl"), now=_when(),
                         # 0 表示"取策略 window.budget_sec"，由 core 统一解析。
                         budget_sec=int(getattr(args, "budget_sec", 0) or 0),
                         max_actions=int(getattr(args, "max_actions", 0) or 0),
                         campaign=str(getattr(args, "campaign", "") or ""),
                         throttle=Throttle(DATA / "state"), data_dir=DATA,
                         # 计划也要说清用的是哪份策略：不带这份报告时 plan 记为
                         # injected，事后看不出这一版是读文件还是回落缺省。
                         policy_load=cycle.policy_load_report(DATA))
        got["queue_path"] = str(path)
        _emit(got)
        return 0

    if args.action == "run":
        got = cycle.run(DATA, go=_execution_go(args), queue_path=_queue_path(),
                        max_actions=int(getattr(args, "max_actions", 0) or 0),
                        wave_id=str(getattr(args, "wave", "") or ""),
                        # 0 表示"取策略 window.budget_sec"，由 core 统一解析。
                        budget_sec=int(getattr(args, "budget_sec", 0) or 0),
                        session=getattr(args, "session", "") or "",
                        prefetch=getattr(args, "prefetch", None),
                        auto_inbox=getattr(args, "auto_inbox", None), log=_log, now=_when())
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "pace-status":
        from core import aimd_pacing
        ctrl = aimd_pacing.AimdController(
            DATA, channel=str(getattr(args, "channel", "x") or "x"),
            profile=str(getattr(args, "profile", "owner_attested_x_48") or "owner_attested_x_48"),
        )
        _emit(ctrl.status())
        return 0

    if args.action == "pace-run":
        from core import aimd_pacing
        from core import engagement_cycle as cycle
        qpath = Path(str(args.queue))
        raw = json.loads(qpath.read_text(encoding="utf-8"))
        items = raw if isinstance(raw, list) else (raw.get("items") or raw.get("replies") or [])
        cycle._use_session(getattr(args, "session", "") or cycle.bridge_session(cycle.load_policy(DATA)))
        got = aimd_pacing.run_paced_queue(
            DATA, items,
            channel=str(getattr(args, "channel", "x") or "x"),
            profile=str(getattr(args, "profile", "owner_attested_x_48") or "owner_attested_x_48"),
            account=str(getattr(args, "account", "") or ""),
            go=_execution_go(args),
            max_items=int(getattr(args, "max_items", 480) or 480),
            log=_log,
        )
        _emit(got)
        return 0 if not str(got.get("halt_reason") or "").startswith(("hard_stop", "consecutive_errors")) else 2

    raise ValueError("未知 cycle 动作：%s" % args.action)


@_business_command
def cmd_supply(args):
    """候选储备：挖掘候选目标与写作角度、看储备深度、挑候选、标状态、登记 KOC。

    只读写本地储备文件，不写队列、不发送。正文仍由每波前的准备任务写；
    储备里只放目标、证据和分数，避免 12 小时过期把成稿浪费掉。
    """
    from core import supply_mine, supply_pool
    from core.ledger import Ledger

    def _profile():
        from core import grow_fit
        path = DATA / "family-facts.json"
        if not path.is_file():
            return None
        return grow_fit.product_profile(json.loads(path.read_text(encoding="utf-8")))

    def _policy():
        # 与 cycle.run 走同一个读取器：以前这里裸 json.loads、那边静默回落默认，
        # 同一个文件两套失败模式——手工命令当场崩，定时任务带着默认节奏跑完。
        from core import engagement_cycle as cycle
        return cycle.load_policy(DATA)

    def _ledger():
        path = Path(str(getattr(args, "ledger", "") or "") or (DATA / "ledger.jsonl"))
        return Ledger(path)

    def _session(policy):
        from core import engagement_cycle as cycle
        return (str(getattr(args, "session", "") or "")
                or cycle.bridge_session(policy) or "")

    def _queries():
        """--query 覆盖；不填就返回 None，让挖掘器按供给策略取默认搜索词。"""
        got = [q for q in (getattr(args, "query", None) or []) if str(q).strip()]
        return got or None

    if args.action == "stats":
        from core import engagement_cycle as cycle
        policy = _policy()
        caps = {key: row["effective_per_night"]
                for key, row in cycle.budget_rows(policy, used={"night": {}}).items()
                if row.get("effective_per_night") is not None}
        got = supply_pool.stats(DATA, policy, nights=int(args.nights or 3), per_night=caps)
        _emit(got)
        return 0

    if args.action == "readiness":
        from core import engagement_cycle as cycle
        from core import supply_readiness
        now = cycle._now()
        if str(getattr(args, "now", "") or ""):
            import datetime as _dt
            now = _dt.datetime.fromisoformat(str(args.now).replace("Z", "+00:00"))
        got = supply_readiness.assess(DATA, cycle.load_policy(DATA), now=now,
                                      waves=int(getattr(args, "waves", 3) or 3))
        _emit(got)
        return 0

    if args.action == "koc-audit":
        from core import koc_qualification
        _emit(koc_qualification.report(DATA))
        return 0

    if args.action == "koc-recompute":
        from core import koc_qualification
        got = koc_qualification.recompute(DATA, apply=bool(args.apply), by=str(args.by or ""))
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "koc-qualify":
        from core import koc_qualification
        got = koc_qualification.qualify(
            DATA, args.handle, status=args.status, by=str(args.by or ""),
            evidence=args.evidence or [], account_type=args.account_type,
            contact_handle=str(args.contact_handle or ""), note=str(args.note or ""))
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "pick":
        rows = supply_pool.pick(
            DATA, args.channel, args.action_name, int(args.n or 5),
            min_score=int(args.min_score or 0),
            exclude=[x for x in str(args.exclude or "").split(",") if x.strip()])
        _emit({"ok": True, "count": len(rows), "items": rows})
        return 0

    if args.action == "mark":
        _emit(supply_pool.mark(DATA, args.key, args.status, why=str(args.why or "")))
        return 0

    if args.action == "wave":
        from core.ledger import Ledger
        got = supply_pool.wave_plan(
            DATA, _policy(), wave=int(getattr(args, "wave_no", 1) or 1),
            out_path=Path(args.out) if getattr(args, "out", "") else None,
            ledger=Ledger(DATA / "ledger.jsonl"))
        _emit(got)
        return 0

    if args.action == "koc":
        registry = supply_pool.koc_load(DATA)
        accounts = registry.get("accounts") or {}
        rows = sorted(accounts.values(),
                      key=lambda row: (-int(row.get("score") or 0),
                                       -int(row.get("hits") or 0)))
        limit = int(getattr(args, "limit", 0) or 0)
        _emit({"ok": True, "accounts": len(accounts),
               "koc": supply_pool.koc_stats(DATA),
               "top": rows[:limit] if limit else rows})
        return 0

    if args.action == "import-watchlist":
        got = supply_pool.import_watchlist(DATA, args.path)
        _emit(got)
        return 0 if got.get("ok") else 2

    if args.action == "mine":
        profile, ledger = _profile(), _ledger()
        # 搜索词来自供给策略（data/policies/supply-strategy.json），不在命令里写死：
        # 换产品领域时改事实包或指定另一个 preset，挖掘器本身不用动。
        from core import supply_strategy
        strat = supply_strategy.resolve(DATA, str(getattr(args, "strategy", "") or "")
                                        or None)
        if args.channel == "content":
            got = supply_mine.mine_content(DATA, policy=_policy(),
                                           profile=profile, ledger=ledger)
        elif args.channel == "github":
            got = supply_mine.mine_github(
                DATA, queries=_queries(), strat=strat,
                per_query=int(args.per_query or 20), gap=float(args.gap or 3.0),
                days=int(args.days or 14), profile=profile, ledger=ledger)
        elif args.channel == "x":
            policy = _policy()
            got = supply_mine.mine_x(
                DATA, queries=_queries(), strat=strat,
                limit=int(args.limit or 12), session=_session(policy),
                gap=float(args.gap or 2.0), profile=profile, ledger=ledger)
        else:
            raise ValueError("未知挖掘渠道：%s（可选 github/x/content）" % args.channel)
        _emit(got)
        if got.get("skipped"):
            # 按策略跳过不是失败，也不是业务拒绝：退出码 4 单列，脚本据此区分
            # "等一会儿再来" 与 "这里出错了"。
            return 4
        return 0 if got.get("ok") else 2

    if args.action == "filter":
        from core import target_filter
        raw = json.loads(Path(str(args.file)).read_text(encoding="utf-8"))
        items = raw if isinstance(raw, list) else (raw.get("items") or raw.get("candidates") or raw.get("replies") or [])
        pol_path = Path(str(args.policy)) if getattr(args, "policy", "") else None
        policy = target_filter.load(DATA, path=pol_path)
        if policy is None:
            raise SystemExit("未找到精准过滤策略文件（默认 data/policies/target-filter.json，或传 --policy）")
        res = target_filter.filter_items(items, policy)
        if getattr(args, "out", ""):
            clean_kept = [{k: v for k, v in r.items() if k != "_filter"} for r in res["kept"]]
            out_path = Path(str(args.out))
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps({"items": clean_kept}, ensure_ascii=False, indent=2), encoding="utf-8")
            res["written_to"] = str(out_path)
        _emit(res)
        return 0

    raise ValueError("未知 supply 动作：%s" % args.action)


@_business_command
def cmd_review_ops(args):
    from core import legacy_commands
    return legacy_commands.review_ops(DATA, args)


@_business_command
def cmd_proof(args):
    from core import legacy_commands
    return legacy_commands.proof(DATA, args)


@_business_command
def cmd_runtime(args):
    from core import cli_runtime
    return cli_runtime.cmd_runtime(DATA, args)


@_business_command
def cmd_outreach(args):
    from core import cli_runtime
    return cli_runtime.cmd_outreach(DATA, args, _load_structured)


@_business_command
def cmd_validation(args):
    from core import cli_runtime
    return cli_runtime.cmd_validation(DATA, args)


@_business_command
def cmd_growth(args):
    from core import growth_cli
    return growth_cli.handle(args, DATA)


@_business_command
def cmd_geo(args):
    from core import geo_cli
    return geo_cli.handle(args, DATA)


@_business_command
def cmd_seo(args):
    from core import seo_cli
    return seo_cli.handle(args, DATA)


@_business_command
def cmd_orchestrate(args):
    from core import orchestration, work
    product = work.facts_document_from_file(args.product, name=getattr(args, "product_name", ""))
    plan = orchestration.orchestrate(product, args.goal, args.task,
                                     audience=args.audience, channel=args.channel,
                                     motion=args.motion)
    errors = orchestration.lint_orchestration(plan)
    warnings = work.evidence_warnings(product)
    plan["validation"] = {"ok": not errors, "errors": errors,
                          "warnings": warnings,
                          "evidence_status": "insufficient_evidence" if warnings else "unchanged"}
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(plan, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        plan["saved_to"] = str(out)
    if args.format == "md":
        print(orchestration.render_markdown(plan))
    else:
        _emit(plan)
    return 0 if not errors else 2


@_business_command
def cmd_capability(args):
    from core import capabilities
    if args.action == "lint":
        errors = capabilities.lint_registry()
        from core import sop
        coverage = sop.SOPRegistry(DATA).coverage()
        _emit({"ok": not errors, "errors": errors, "coverage": coverage,
               "coverage_summary": _coverage_summary(coverage)})
        return 0 if not errors else 2
    if args.action == "show":
        if bool(args.role_family) == bool(args.capability):
            raise ValueError("show 需要且只能指定 --role-family 或 --capability")
        payload = capabilities.get_role_family(args.role_family) if args.role_family else capabilities.get_capability(args.capability)
    else:
        roles = capabilities.list_role_families()
        if args.capability:
            roles = [r for r in roles if r["capability_id"] == args.capability]
        payload = {"capabilities": capabilities.list_capabilities(), "role_families": roles,
                   "counts": {"capabilities": len(capabilities.list_capabilities()),
                              "role_families": len(roles)}}
    return _emit(payload)


@_business_command
def cmd_template(args):
    from core import templates
    if args.action == "list":
        return _emit({"templates": templates.list_templates()})
    if args.action == "show":
        return _emit(templates.get_template(args.template_id))
    if args.file:
        spec = _load_structured(args.file)
        errors = templates.lint_instance(spec["template_id"], spec.get("version") or spec.get("template_version"), spec.get("fields") or {})
    else:
        errors = templates.lint_registry()
    _emit({"ok": not errors, "errors": errors})
    return 0 if not errors else 2


@_business_command
def cmd_context(args):
    from core.work import ContextStore, context_snapshot_from_file
    store = ContextStore(DATA)
    if args.action == "import":
        return _emit(store.import_snapshot(context_snapshot_from_file(args.file), by=args.by))
    if args.action == "show":
        return _emit(store.get(args.context_id, args.version or None))
    return _emit({"contexts": store.list()})


@_business_command
def cmd_facts(args):
    from core.work import evidence_warnings, facts_document_from_file
    document = facts_document_from_file(args.file, name=args.name)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    return _emit({"status": "migrated", "out": str(out), "product": document["product"],
                  "warnings": evidence_warnings(document)})


@_business_command
def cmd_objective(args):
    from core.work import ObjectiveStore
    store = ObjectiveStore(DATA)
    if args.action == "create":
        return _emit(store.create(_load_structured(args.file), by=args.by))
    if args.action == "show":
        return _emit(store.get(args.objective_id, args.version or None))
    return _emit({"objectives": store.list()})


@_business_command
def cmd_work(args):
    from core import work
    from core.sop import SOPRegistry
    store = work.WorkStore(DATA)
    if args.action == "create":
        order = store.create(_load_structured(args.file), by=args.by)
        return _emit({"work_order": order,
                      "lint_errors": work.lint_work_order(order, sop_registry=SOPRegistry(DATA)),
                      "next": f"mkt work ready --id {order['work_order_id']} --by <human>"})
    if args.action == "show":
        return _emit(store.get(args.id))
    if args.action == "lint":
        errors = (work.lint_work_order(_load_structured(args.file), sop_registry=SOPRegistry(DATA))
                  if args.file else store.lint(args.id))
        _emit({"ok": not errors, "errors": errors})
        return 0 if not errors else 2
    if args.action == "ready":
        return _emit(store.ready(args.id, by=args.by))
    if args.action == "transition":
        return _emit(store.transition(args.id, args.to, by=args.by, reason=args.reason))
    if args.action == "update":
        order = store.update(args.id, _load_structured(args.file), by=args.by)
        return _emit({"work_order": order,
                      "lint_errors": work.lint_work_order(order, sop_registry=SOPRegistry(DATA))})
    if args.action == "replace":
        order = store.replace(args.id, _load_structured(args.file), by=args.by)
        return _emit({"work_order": order,
                      "lint_errors": work.lint_work_order(order, sop_registry=SOPRegistry(DATA))})
    if args.action == "next":
        return _emit({"next": store.next_actions()})
    return _emit({"work_orders": store.list()})


def _coverage_summary(coverage):
    """SOP 覆盖率的人读一行：避免把「已运行」误读成「18 域全覆盖」。"""
    total = int(coverage.get("total_capabilities") or 0)
    covered = int(coverage.get("covered") or 0)
    uncovered = coverage.get("uncovered") or []
    line = f"SOP 覆盖：{covered}/{total} 个能力域有可执行 SOP"
    if uncovered:
        line += f"（未覆盖 {len(uncovered)} 个：{('、'.join(uncovered))}）"
    return line


@_business_command
def cmd_sop(args):
    from core import sop
    registry = sop.SOPRegistry(DATA)
    runs = sop.SOPRunStore(DATA)
    if args.action == "list":
        coverage = registry.coverage()
        return _emit({"sops": registry.list(), "coverage": coverage,
                      "coverage_summary": _coverage_summary(coverage)})
    if args.action == "coverage":
        coverage = registry.coverage()
        print(_coverage_summary(coverage))
        print("说明：SOP 覆盖只表示该能力域有可执行 Step Contract，"
              "不表示已在真实业务中运行过。")
        for row in coverage.get("capabilities") or []:
            mark = "有" if row.get("executable") else "无"
            sops = "、".join(row.get("sops") or []) or "-"
            print(f"  {row.get('capability_id')} {row.get('name')}：{mark}（{sops}）")
        return 0
    if args.action == "show":
        return _emit(registry.get(args.sop_id, args.version or None))
    if args.action == "lint":
        errors = sop.lint_sop(_load_structured(args.file))
        _emit({"ok": not errors, "errors": errors})
        return 0 if not errors else 2
    if args.action == "register":
        return _emit(registry.register(_load_structured(args.file), by=args.by))
    if args.action == "start":
        return _emit(runs.start(args.work_order_id, by=args.by))
    if args.action == "run":
        return _emit(runs.get(args.run_id))
    if args.action == "complete":
        if not str(args.dod or "").strip():
            raise sop.SOPError("完成步骤必须提供 DoD 判定文件 --dod；"
                               "缺少时无法判定该步是否达标")
        approval = {"by": args.approval_by, "scope": args.approval_scope} if args.approval_by else None
        return _emit(runs.complete_step(args.run_id, args.step_id,
                                        outputs=_load_structured(args.outputs),
                                        dod_results=_load_structured(args.dod), by=args.by,
                                        approval=approval))
    if args.action == "block":
        return _emit(runs.block_step(args.run_id, args.step_id, reason=args.reason, by=args.by))
    if args.action == "reopen":
        return _emit(runs.reopen_step(args.run_id, args.step_id, reason=args.reason, by=args.by))
    raise ValueError(f"未知 SOP action: {args.action}")


@_business_command
def cmd_deliverable(args):
    from core.deliverables import DeliverableStore
    store = DeliverableStore(DATA)
    if args.action == "create":
        return _emit(store.create(_load_structured(args.file), by=args.by))
    if args.action == "show":
        return _emit(store.get(args.id, args.version or None))
    if args.action == "list":
        return _emit({"deliverables": store.list()})
    if args.action == "submit":
        return _emit(store.submit(args.id, version=args.version or None, by=args.by))
    if args.action == "review":
        return _emit(store.review(args.id, version=args.version or None,
                                  results=_load_structured(args.results), by=args.by))
    if args.action == "revise":
        return _emit(store.revise(args.id, _load_structured(args.fields), by=args.by))
    raise ValueError(f"未知 Deliverable action: {args.action}")


@_business_command
def cmd_handoff(args):
    from core.handoffs import HandoffStore
    store = HandoffStore(DATA)
    if args.action == "create":
        return _emit(store.create(_load_structured(args.file), by=args.by))
    if args.action == "accept":
        return _emit(store.accept(args.id, by=args.by))
    if args.action == "reject":
        return _emit(store.reject(args.id, by=args.by, reason=args.reason,
                                  return_step_id=args.return_step))
    if args.action == "pending":
        return _emit(store.pending(now=args.now or None))
    if args.action == "show":
        return _emit(store.get(args.id))
    return _emit({"handoffs": store.list()})


@_business_command
def cmd_metric(args):
    from core import metrics
    registry = metrics.MetricRegistry(DATA)
    if args.action == "list":
        return _emit({"metrics": registry.list()})
    if args.action == "show":
        return _emit(registry.get(args.metric_id, args.version or None))
    if args.action == "register":
        metric = _load_structured(args.file)
        if getattr(args, "count", False):
            if metric.get("denominator") is not None:
                raise metrics.MetricError(
                    "计数型指标不能声明 denominator：删除分母，或去掉 --count")
            metric["formula"] = "numerator_count"
            metric.pop("denominator", None)
        elif metric.get("denominator") is None:
            raise metrics.MetricError(
                "缺少 denominator：计数型指标需要显式加 --count")
        return _emit(registry.register(metric, by=args.by))
    metric = registry.get(args.metric_id, args.version or None)
    events = _load_structured(args.events)
    scope = {k: v for k, v in {"campaign": args.campaign, "subject": args.subject,
                               "since": args.since, "until": args.until}.items() if v}
    return _emit(metrics.measure(metric, events, scope=scope,
                                 cohort_end=args.cohort_end, as_of=args.as_of))


@_business_command
def cmd_work_action(args):
    import csv
    from core import work_actions
    strategy = _load_structured(args.strategy_file)
    targets = [{"target": row.get("target", ""), "body": row.get("body", ""),
                "subject": row.get("subject", "")}
               for row in csv.DictReader(Path(args.targets).read_text(encoding="utf-8").splitlines())]
    return _emit(work_actions.materialize(
        DATA, work_order_id=args.work_order_id, step_id=args.step_id,
        deliverable_id=args.deliverable_id, deliverable_version=args.deliverable_version or None,
        strategy=strategy, targets=targets, campaign=args.campaign,
        account=args.account, workspace=args.execution_workspace, by=args.by,
        allow_unbound=args.allow_unbound, binding_note=args.binding_note))


def cmd_playbook_model(args):
    from core import playbook_model
    if args.action == "list":
        print(json.dumps({"motions": playbook_model.MOTIONS,
                          "verticals": playbook_model.VERTICALS}, ensure_ascii=False, indent=1))
        return 0
    playbook = playbook_model.compose(args.platform, args.motion, args.vertical)
    if args.json:
        print(json.dumps(playbook, ensure_ascii=False, indent=1))
    else:
        print(playbook_model.render(playbook))
    return 0


def cmd_evaluate(args):
    from core import evaluation
    if args.action == "compare":
        ours = json.loads(Path(args.ours).read_text(encoding="utf-8"))
        alternative = json.loads(Path(args.alternative).read_text(encoding="utf-8"))
        payload = evaluation.compare_runs(ours, alternative)
    elif args.action == "evolution":
        previous = json.loads(Path(args.previous).read_text(encoding="utf-8"))
        current = json.loads(Path(args.current).read_text(encoding="utf-8"))
        payload = evaluation.assess_evolution(previous, current)
    else:
        case = json.loads(Path(args.file).read_text(encoding="utf-8"))
        problems = evaluation.validate_external_case(case)
        payload = {"ok": not problems, "problems": problems,
                   "note": "外部任务契约通过不代表业务效果已验证"}
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0 if payload.get("ok", True) else 2


def cmd_journey(args):
    from core import journey
    path = Path(args.events)
    text = path.read_text(encoding="utf-8")
    try:
        events = json.loads(text)
    except json.JSONDecodeError:
        events = [json.loads(x) for x in text.splitlines() if x.strip()]
    if not args.since or not args.until:
        print("journey 需要 --since 与 --until，禁止用无界历史代替本轮进展", file=sys.stderr)
        return 2
    identity_map = json.loads(Path(args.identity_map).read_text(encoding="utf-8")) if args.identity_map else None
    payload = journey.diagnose(events, campaign=args.campaign,
                               subject=args.subject or None,
                               time_window={"start": args.since, "end": args.until},
                               identity_map=identity_map)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        print(_journey_summary(payload))
    return 0


def cmd_revise(args):
    from core import result, revise
    from core.followups import Followups
    from core.intent import IntentCampaign
    from core.scope import scope_from_args, filter_rows, ScopedFollowups
    scope = scope_from_args(args)
    entries = filter_rows(_ledger().all() if hasattr(_ledger(), "all") else [], scope)
    fu = ScopedFollowups(Followups(DATA / "followups.jsonl"), scope)
    ic = None
    if getattr(args, "intent", ""):
        pth = DATA / "intent" / f"{args.intent}.json"
        if pth.exists():
            ic = IntentCampaign(pth)
    if getattr(args, "result", ""):
        r = json.loads(Path(args.result).read_text(encoding="utf-8"))
    else:
        events = []
        ev = DATA / "outcomes" / "events.jsonl"
        if ev.exists():
            events = [json.loads(x) for x in ev.read_text(encoding="utf-8").splitlines() if x.strip()]
        from core.task_outcome import read_records
        r = result.collect(ledger_entries=entries, followups=fu,
                           intent_summary=ic.summary() if ic else None,
                           outcome_events=filter_rows(events, scope), scope=scope,
                           task_outcome_records=result.scoped_task_outcomes(read_records(DATA), scope))
    params = json.loads(args.params) if getattr(args, "params", "") else {}
    diff = revise.propose(r, params, intent=ic.summary() if ic else None)
    print(revise.render(diff))
    return 0


def cmd_execute(args):
    import csv as _csv
    from core import execute
    try:
        strat = json.loads(Path(args.strategy_file).read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"不能生成：找不到策略文件 {args.strategy_file}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as e:
        print(f"不能生成：策略文件不是有效 JSON（{args.strategy_file}，第 {e.lineno} 行: {e.msg}）。\n"
              f"生成方式：python3 mkt.py strategy build --facts <facts.json> [--selection <selection.json>] --json --out {args.strategy_file}",
              file=sys.stderr)
        return 2
    if str(args.targets).endswith(".json"):
        print(f"不能生成：--targets 是发送对象 CSV（列：target,body[,subject]），不是产品事实包 JSON：{args.targets}", file=sys.stderr)
        return 2
    try:
        rows = list(_csv.DictReader(Path(args.targets).read_text(encoding="utf-8").splitlines()))
    except FileNotFoundError:
        print(f"不能生成：找不到目标清单 {args.targets}", file=sys.stderr)
        return 2
    targets = [{"target": r.get("target", ""), "body": r.get("body", ""),
                "subject": r.get("subject", "")} for r in rows]
    try:
        res = execute.build(strat, targets, campaign=args.campaign, data_dir=DATA,
                            criteria=json.loads(args.criteria) if args.criteria else None,
                            account=getattr(args, "account", None),
                            workspace=getattr(args, "workspace", None))
    except execute.ExecuteError as e:
        print(f"不能生成：{e}", file=sys.stderr)
        return 2
    print(execute.render(res))
    return 0


def _goal_plan_from_selection(path, facts):
    from core import goals
    sel = json.loads(Path(path).read_text(encoding="utf-8"))
    roles = sel.get("platforms") or {}
    ids = [roles.get("primary")]
    if roles.get("launch"):
        ids.append(roles["launch"])
    ids.extend(roles.get("support") or [])
    ids = [i for i in ids if i]
    secondary = next((m for m in (sel.get("metrics") or [])
                      if m.get("role") == "secondary"), None)
    return goals.build_plan(facts, sel["goal_id"], platforms=ids,
                            target=sel.get("target"),
                            window_days=sel.get("window_days"),
                            secondary_goal_id=(secondary or {}).get("id"),
                            secondary_target=(secondary or {}).get("target"))


def cmd_strategy(args):
    from core import gtm, strategy, cadence, retro, logscan
    act = args.action

    if act in ("knowledge", "drift"):
        from core import platform_strategy
        if act == "knowledge":
            from core import knowledge_bridge
            payload = platform_strategy.knowledge()
            # 这次运行到底接上了共享包还是回落到本地，落一条能力使用记录：
            # 只在当次输出里说一次，事后没人能回答「回退过多少次」。
            knowledge_bridge.record_usage(
                Path(DATA) / "state" / "capabilities.jsonl",
                status="ok" if payload.get("source") == "shared" else "fallback",
                fallback=str(payload.get("reason") or ""),
                detail=str(payload.get("pack_version") or ""))
            if getattr(args, "json", False):
                print(json.dumps(payload, ensure_ascii=False, indent=1))
            else:
                source = payload.get("source")
                if source == "shared":
                    print(f"平台口径来源：共享知识包 {payload.get('pack_version')}"
                          f"（{payload.get('digest', '')[:19]}…）")
                else:
                    print(f"平台口径来源：本地策略卡（回落原因：{payload.get('reason', '')}）")
                print(f"边界：{payload.get('boundary', '')}")
            return 0
        rows = platform_strategy.drift()
        if getattr(args, "json", False):
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        elif rows:
            for row in rows:
                where = row.get("field") or row.get("code")
                print(f"{row['platform']} {row['kind']} {where}：本地 {row.get('local')}"
                      f" / 共享 {row.get('shared')}")
            print("\n只报告：本地策略卡不自动跟随共享包，改哪边要人决定。")
        else:
            print("本地策略卡与共享知识包一致，无差异。")
        return 1 if rows else 0

    if act == "lifecycle":
        from core import policy_lifecycle
        payload = policy_lifecycle.report(DATA, days=max(1, int(getattr(args, "days", 14) or 14)))
        if getattr(args, "json", False):
            print(json.dumps(payload, ensure_ascii=False, indent=1))
        else:
            print(policy_lifecycle.render(payload))
        return 0

    if act in ("card", "cards", "validate"):
        from core import platform_strategy
        if act == "card":
            payload = platform_strategy.card(args.platform)
            if getattr(args, "json", False):
                print(json.dumps(payload, ensure_ascii=False, indent=1))
            else:
                print(platform_strategy.render_card(args.platform))
            return 0 if not payload["validator"] else 1
        if act == "cards":
            print(platform_strategy.render_summary())
            return 0
        problems = platform_strategy.validate()
        if getattr(args, "json", False):
            print(json.dumps(problems, ensure_ascii=False, indent=1))
        elif problems:
            for pid, issues in problems.items():
                print(f"{pid}：")
                for issue in issues:
                    print(f"  - {issue}")
        else:
            print(f"策略层校验通过：{len(platform_strategy.STRATEGY)} 个平台")
        return 0 if not problems else 1

    if act == "build":
        facts = _load_facts(args.facts)
        goal_plan = None
        if getattr(args, "selection", ""):
            goal_plan = _goal_plan_from_selection(args.selection, facts)
        payload = gtm.diagnose(facts)
        analysis = None
        if getattr(args, "retro_facts", ""):
            rfacts = json.loads(Path(args.retro_facts).read_text(encoding="utf-8"))
            rows = retro.rates_from_facts(rfacts)
            for r in rows:
                r["sources"] = [f"{args.retro_facts}#{r['channel']}"]
            analysis = {"channels": rows, "waste": retro.waste(rows)}
        s = strategy.build(facts["product"], focus=payload["focus"],
                           analysis=analysis,
                           constraints={"human_minutes_per_week": args.human_minutes,
                                        "actions_per_week": args.actions_per_week},
                           goal_plan=goal_plan)
        from core import strategy_intelligence, strategy_portfolio
        explicit_portfolio = args.compose or args.context or args.planner_adapter or args.proposal
        adapter = args.planner_adapter or (None if args.proposal else strategy_portfolio.configured_adapter(DATA))
        if explicit_portfolio or (adapter and not args.json and not args.out):
            context = dict(s["strategy_context"], facts=facts)
            if args.context:
                context.update(json.loads(Path(args.context).read_text()))
            decision = strategy_intelligence.select_strategy(
                context, data=DATA, adapter=adapter, with_examples=False,
                proposal=json.loads(Path(args.proposal).read_text()) if args.proposal else None)
            if not explicit_portfolio:
                plan = decision["portfolio"]["plan"]
                print(f"当前策略决定：{plan['decision']}。{plan['reason']}")
                for phase in plan["phases"]:
                    print(f"- {phase['start_when']} / {phase['scope']}：{'、'.join(phase['choices'])}。"
                          f"{phase['rationale']}；观察 {phase['observe']}；停止条件 {phase['stop_if']}")
                print(f"备选：{plan['alternative']}。重审条件：{plan['revisit_when']}")
                return 0
            text = json.dumps(decision["portfolio"], ensure_ascii=False, indent=2)
            if args.out:
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text + "\n", encoding="utf-8")
            print(text)
            return 0
        if getattr(args, "json", False):
            payload = json.dumps(s, ensure_ascii=False, indent=1)
            if args.out:
                out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(payload + "\n", encoding="utf-8")
                print(f"策略 JSON 已生成：{out}（供 mkt execute --strategy-file 用）")
            else:
                print(payload)
            return 0
        md = strategy.render(s)
        if args.out:
            out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(md, encoding="utf-8")
            print(f"策略已生成：{out}")
        else:
            print(md)
        return 0

    if act == "cadence":
        facts = _load_facts(args.facts) if args.facts else None
        goal_plan = None
        if getattr(args, "selection", ""):
            if not facts:
                print("用 --selection 时必须同时给 --facts", file=sys.stderr)
                return 2
            goal_plan = _goal_plan_from_selection(args.selection, facts)
            s = strategy.build(facts["product"], focus={}, analysis=None,
                               goal_plan=goal_plan)
        elif facts:
            payload = gtm.diagnose(facts)
            s = strategy.build(facts["product"], focus=payload["focus"], analysis=None)
        else:
            s = {"primary": {"name": args.primary or "GitHub", "residency": 0}}
            s.update({"cold_start": []})
        plan = cadence.build(s, start=args.start,
                             actions_per_week=args.actions_per_week,
                             goal_plan=goal_plan)
        md = cadence.render(plan)
        if args.out:
            out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(md, encoding="utf-8")
            print(f"动作表已生成：{out}")
        else:
            print(md)
        return 0
    return 0


def cmd_progress(args):
    from core import progress
    from core.followups import Followups
    from core.intent import IntentCampaign
    fu = Followups(DATA / "followups.jsonl")
    ic = None
    if getattr(args, "intent", ""):
        p = DATA / "intent" / f"{args.intent}.json"
        if p.exists():
            ic = IntentCampaign(p)
    on = args.on or None
    if args.action == "daily":
        print(progress.render_daily(progress.daily(fu, ic, on)))
    else:
        print(progress.render_weekly(progress.weekly(fu, ic, on)))
    return 0


def cmd_billing(args):
    from core import billing
    pricing = json.loads(args.pricing) if args.pricing else None
    try:
        path = DATA / "pricing-experiments.jsonl"
        if args.summary:
            print(json.dumps(billing.acceptance_summary(path), ensure_ascii=False, indent=1))
            return 0
        if args.experiment_id:
            log = billing.PricingExperimentLog(path)
            if args.record_acceptance:
                rec = log.record(args.experiment_id, args.record_acceptance,
                                 reason=args.reason, actor=args.by)
                print(json.dumps(rec, ensure_ascii=False, indent=1))
            else:
                rec = log.offer(args.experiment_id, actions=args.actions,
                                outcomes=args.outcomes, pricing=pricing,
                                prospect=args.prospect)
                print(json.dumps(rec, ensure_ascii=False, indent=1))
            return 0
        return _billing_run(args, pricing)
    except ValueError as e:
        print(f"报价被拒：{e}", file=sys.stderr)
        return 2


def _billing_run(args, pricing):
    from core import billing
    if args.from_files:
        q = billing.quote_from_files(DATA / "ledger.jsonl", DATA / "outcomes" / "events.jsonl",
                                     pricing)
    else:
        q = billing.quote(args.actions, args.outcomes, pricing)
    if args.json:
        print(json.dumps(q, ensure_ascii=False, indent=1))
    else:
        print(billing.describe(q))
    return 0


def cmd_account(args):
    from core.accounts import AccountRegistry
    registry = AccountRegistry(DATA / "accounts.json")
    act = args.action
    if act == "observe":
        from core import account_identity
        channel = str(args.channel or "x").strip().lower()
        proof = account_identity.observe(
            channel, data_dir=DATA,
            env={**os.environ, "MKT_CDP_IDENTITY": "1"})
        if proof is None:
            print(json.dumps({"status": "unavailable",
                              "channel": channel,
                              "probe": account_identity.last_probe()},
                             ensure_ascii=False, indent=1))
            return 2
        payload = {"status": "observed", "channel": proof.channel,
                   "handle": proof.handle, "user_id": proof.user_id,
                   "observed_at": proof.observed_at,
                   "proof_ref": proof.source_ref}
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0
    if act == "log":
        from core.ledger import Ledger
        from core.operations_log import OPERATIONS_LOG_NAME, OperationsLog
        # 新链路读完整操作日志；旧工作区没有 operations.jsonl 时保留账本回退。
        if (DATA / OPERATIONS_LOG_NAME).is_file():
            rows = OperationsLog(DATA).all()
            source = "operations"
        else:
            rows = Ledger(DATA / "ledger.jsonl").all()
            source = "ledger"
        rows = rows[-max(1, int(args.limit)):]
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return 0
        if not rows:
            print("（无操作记录）")
            return 0
        for rec in rows:
            if source == "operations":
                proof = rec.get("account") or {}
                account = (proof.get("handle") or proof.get("platform_user_id")
                           or proof.get("authorized_account") or "—")
                receipt = rec.get("receipt") or {}
                receipt_ref = receipt.get("id") or receipt.get("url") or "—"
                print(f"{rec.get('finished_at') or rec.get('started_at') or ''}  "
                      f"{rec.get('channel','')}/{rec.get('action','')}  "
                      f"{rec.get('result','')}  account={account}  "
                      f"operation={rec.get('operation_id') or '—'}  "
                      f"campaign={rec.get('campaign') or '—'}  "
                      f"queue_item={rec.get('queue_item_id') or '—'}  "
                      f"receipt={receipt_ref}  target={rec.get('target') or '—'}")
                continue
            ident = rec.get("identity") or {}
            account = (ident.get("handle") or ident.get("observed_platform_identity")
                       or ident.get("authorized_account") or "—")
            print(f"{rec.get('ts','')}  {rec.get('channel','')}/{rec.get('action','')}"
                  f"  {rec.get('result','')}  account={account}"
                  f"  target={rec.get('target','')}")
        return 0
    if act == "add":
        rec = registry.register(
            args.platform, args.handle, args.identity_type, account_id=args.account_id or None,
            owner=args.owner, ownership_evidence=args.ownership_evidence,
            authorization_evidence=args.authorization_evidence,
            multi_account_allowed=args.multi_account_allowed,
            multi_account_evidence=args.multi_account_evidence,
            disclosure=args.disclosure)
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    if act == "list":
        print(json.dumps(registry.all(platform=args.platform, status=args.status),
                         ensure_ascii=False, indent=1))
        return 0
    if act == "check":
        print(json.dumps(registry.operational(args.account_id), ensure_ascii=False, indent=1))
        return 0
    if act == "warm":
        rec = registry.transition(args.account_id, "warming", reason=args.reason or "进入养号阶段")
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    if act == "eligible":
        rec = registry.transition(args.account_id, "eligible", reason=args.reason or "养号复核通过",
                                  evidence=args.evidence, reviewer=args.by)
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    if act == "pause":
        rec = registry.transition(args.account_id, "paused", reason=args.reason)
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    if act == "takeover":
        rec = registry.request_human_takeover(args.account_id, args.reason)
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    if act == "resolve":
        rec = registry.resolve_human_takeover(args.account_id, reviewer=args.by, note=args.note)
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    if act == "audit":
        print(json.dumps(registry.audit(args.account_id or None), ensure_ascii=False, indent=1))
        return 0
    return 2


def cmd_network(args):
    from core.network import ProxyRegistry
    from core.accounts import AccountRegistry
    registry = ProxyRegistry(DATA / "network.json")
    accounts = AccountRegistry(DATA / "accounts.json")
    act = args.action
    if act == "bind":
        rec = registry.bind(args.account_id, args.env_var, platform=args.platform,
                            purpose=args.purpose, account_registry=accounts)
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    if act == "list":
        print(json.dumps(registry.all(), ensure_ascii=False, indent=1))
        return 0
    if act == "unbind":
        rec = registry.unbind(args.account_id, reason=args.reason)
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    if act == "audit":
        print(json.dumps(registry.audit(args.account_id or None), ensure_ascii=False, indent=1))
        return 0
    if act == "export":
        print(json.dumps(registry.export(), ensure_ascii=False, indent=1))
        return 0
    return 2


def cmd_demo(args):
    from core import legacy_commands
    return legacy_commands.demo(BASE, DATA)


def cmd_work_demo(args):
    from core.work_demo import run_work_demo
    return run_work_demo(BASE)


def cmd_doctor(args):
    from core.doctor import run_doctor
    return run_doctor(BASE, DATA, selftest=args.selftest,
                      workspace_source=str((globals().get("_WORKSPACE_INFO") or {}).get("source") or ""))


def _load_plan_arg(args):
    from core.approval import find_plan
    if getattr(args, "file", None):
        path = Path(args.file)
        return json.loads(path.read_text(encoding="utf-8")), path
    pid = getattr(args, "id", None)
    if not pid:
        raise SystemExit("需要 --id <plan_id> 或 --file <plan.json>")
    plan, path = find_plan(DATA, pid)
    if plan is None:
        raise SystemExit(f"找不到计划 {pid!r}（data/plans/）")
    return plan, path


def cmd_plan(args):
    from core import approval
    from core.planlint import lint_plan
    act = args.action

    if act == "new":
        from datetime import date
        if not DATA.is_dir():
            print(json.dumps({"status": "error", "reason_code": "WORKSPACE_NOT_INITIALIZED",
                              "message": f"工作台未初始化：{DATA} 不存在",
                              "hint": f"先运行 `mkt init`（即 {Path(sys.argv[0]).name} "
                                      f"--workspace {DATA} init）初始化工作台，再建计划"},
                             ensure_ascii=False, indent=1))
            return 2
        if not (args.id and args.goal and args.hypothesis and args.beachhead):
            raise SystemExit("plan new 需要 --id --goal --hypothesis --beachhead")
        pid = args.id
        size = args.size or 10
        channel = args.channel or "email"
        wave_action = args.wave_action or "message"
        queue = args.queue or f"data/queues/{pid}-w1.json"
        plan = {
            "plan_id": pid,
            "goal": args.goal,
            "created": date.today().isoformat(),
            "hypothesis": args.hypothesis,
            "icp": {"org": args.org or "待补", "persona": args.persona or "待补",
                    "beachhead": args.beachhead},
            "audience": {"spec": args.audience or f"待补：{args.beachhead} 的聚集地",
                         "target_count": size, "evidence_grade": args.evidence_grade or "C"},
            "waves": [{"wave": 1, "channel": channel, "action": wave_action, "size": size,
                       "content_policy": args.content_policy or "千人千面/禁模板",
                       "queue": queue}],
            "success_criteria": {"metric": args.metric or "reply_rate",
                                 "target": args.target or "≥5%",
                                 "stop": args.stop or "退信率>5% 即停"},
            "review": {"human_approved": False, "approved_at": None},
        }
        errs = lint_plan(plan)
        if errs:
            print("计划未通过校验：")
            for e in errs:
                print(f"  [ERR] {e}")
            return 1
        path = DATA / "plans" / f"{pid}.json"
        if path.exists() and not args.force:
            raise SystemExit(f"{path} 已存在（加 --force 覆盖）")
        approval.save_plan(plan, path)
        print(f"已写入 {path}")
        print("下一步：先生成队列，再审批（审批会绑定队列内容，队列不存在会拒绝）：")
        print(f"  mkt queue build --campaign {Path(queue).stem} --channel {channel} "
              f"--wave-action {wave_action} --template <模板文件> --targets <目标CSV>")
        print(f"  mkt plan approve --id {pid} --by <你的名字>")
        return 0

    if act == "lint":
        plan, path = _load_plan_arg(args)
        errs = lint_plan(plan)
        if errs:
            print(f"{path}: {len(errs)} 处错误")
            for e in errs:
                print(f"  [ERR] {e}")
            return 1
        print(f"{path}: PASS（可审批）")
        return 0

    if act == "show":
        plan, path = _load_plan_arg(args)
        print(json.dumps({"path": str(path), "plan": plan,
                          "approval": approval.status(plan)},
                         ensure_ascii=False, indent=1))
        return 0

    if act == "list":
        rows = approval.list_plans(DATA)
        if not rows:
            print("（无计划）")
            return 0
        for plan, path in rows:
            st = approval.status(plan)
            state = "已批准" if st["valid"] else ("未批准" if not st["human_approved"]
                                                 else f"失败:{st['reason'][:30]}")
            print(f"  {plan.get('plan_id'):24} {state:28} {plan.get('goal', '')[:36]}  {path.name}")
        return 0

    if act in ("approve", "revoke"):
        if not args.id:
            raise SystemExit(f"plan {act} 需要 --id")
        if not args.by:
            raise SystemExit(f"plan {act} 需要 --by <你的名字>（无署名的审批不是审批）")
        if act == "approve":
            try:
                plan, path, event = approval.approve_plan(
                    DATA, args.id, by=args.by, note=args.note or "", days=args.days,
                    account=getattr(args, "account", None), workspace=getattr(args, "workspace", None))
            except approval.ApprovalError as exc:
                print(f"不能批准：{exc}")
                try:
                    pending, _ = _load_plan_arg(args)
                    wave = (pending.get("waves") or [{}])[0]
                    queue_ref = (wave.get("queue") or f"data/queues/{args.id}-w1.json")
                    print("先构建队列，再审批：")
                    print(f"  mkt queue build --campaign {Path(queue_ref).stem} "
                          f"--channel {wave.get('channel') or 'email'} "
                          f"--wave-action {wave.get('action') or 'message'} "
                          f"--template <模板文件> --targets <目标CSV>")
                except Exception:
                    print(f"先构建计划声明的队列，再：mkt plan approve --id {args.id} --by {args.by}")
                return 2
            print(f"已批准 {args.id}（{path}）")
            print(json.dumps(event, ensure_ascii=False, indent=1))
            queue = ((plan.get("waves") or [{}])[0].get("queue")
                     or f"data/queues/{args.id}-w1.json")
            print(f"下一步：mkt review {Path(queue).stem}  或  mkt queue lint {queue}")
            return 0
        plan, event = approval.revoke_plan(DATA, args.id, by=args.by, note=args.note or "")
        print(json.dumps(event, ensure_ascii=False, indent=1))
        return 0

    return 1


def cmd_queue(args):
    from core import error_semantics, queue as queue_mod
    act = args.action
    if act == "lint":
        if not args.path:
            raise error_semantics.SemanticError(
                "NEEDS_USER_INPUT", "queue lint 需要队列文件路径。",
                missing=["队列文件路径（位置参数 path）"],
                impact="没有读取或校验任何队列，未产生外部动作。",
                next_action="传一个队列 JSON 路径后重试；路径不存在时先运行 mkt queue build。",
                example="mkt queue lint data/queues/demo-w1.json")
        q = queue_mod.load_queue(args.path)
        errs = queue_mod.lint_queue(q, path=args.path, max_len=args.max_len)
        if errs:
            print(f"{args.path}: {len(errs)} 处错误")
            for e in errs:
                print(f"  [ERR] {e}")
            return 1
        print(f"{args.path}: PASS（{len(q.get('items') or [])} 条可发）")
        return 0

    if act == "run":
        if not args.path:
            raise error_semantics.SemanticError(
                "NEEDS_USER_INPUT", "queue run 需要队列文件路径。",
                missing=["队列文件路径（位置参数 path）"],
                impact="没有读取或执行任何队列，未发送任何消息。",
                next_action="传一个已通过 lint 的队列路径；默认 live，显式预览请加 --dry-run。",
                example="mkt queue run data/queues/demo-w1.json --go")
        from core.queue_runner import QueueRunError, run_queue
        try:
            results = run_queue(args.path, data_dir=DATA, go=_execution_go(args),
                                allow_unverified=args.allow_unverified,
                                only=args.only, routine=args.routine,
                                resume_batch=getattr(args, "resume_batch", False),
                                transport=getattr(args, "transport", None))
        except QueueRunError as exc:
            raise error_semantics.SemanticError(
                "SAFETY_BLOCKED", f"队列拒跑：{exc}",
                missing=[],
                impact="本批没有继续执行；已发送的记录保持不变，未执行项不会补发。",
                next_action="先按拒绝原因人工核实（未知回执/审计缺口/批次阻塞），"
                            "确认后再用 --resume-batch 重跑同一队列。",
                example=f"mkt queue run {args.path} --go --resume-batch")
        tally = {}
        for r in results:
            tally[r.get("result", "?")] = tally.get(r.get("result", "?"), 0) + 1
        audit_gaps = [r for r in results if r.get("audit_gap")]
        print(json.dumps({"queue": str(Path(args.path).resolve()), "go": _execution_go(args),
                          "results": tally,
                          "audit_gaps": len(audit_gaps)}, ensure_ascii=False, indent=1))
        if tally.get("indeterminate") or audit_gaps:
            # 未知回执/审计缺口都不是成功：给脚本一个可判别的非零状态。
            print("本批存在未知回执或审计缺口：先人工核实，再决定是否 --resume-batch。",
                  file=sys.stderr)
            return 3
        if tally.get("rejected") and not (tally.get("committed") or tally.get("dry-run")):
            # 整队都被闸门拒绝（全局暂停/抑制/配额）：没有发送任何消息，
            # 不能按"跑完了"退出 0。
            print(f"全部 {tally['rejected']} 条被闸门拒绝（全局暂停/抑制/配额），"
                  f"未发送任何消息；检查拒绝原因后再重跑。", file=sys.stderr)
            return 3
        return 0 if not tally.get("failed") else 1

    if act == "build":
        missing = [k for k in ("campaign", "template", "targets") if not getattr(args, k)]
        if missing:
            raise error_semantics.SemanticError(
                "NEEDS_USER_INPUT",
                f"queue build 需要 --campaign --template --targets（缺 {', '.join('--' + m for m in missing)}）。",
                missing=["--" + name for name in missing],
                impact="没有生成任何队列文件，也没有写入 data/queues。",
                next_action="补齐缺失参数后重试；模板与目标 CSV 都要存在。",
                example="mkt queue build --campaign demo-w1 --template templates/outreach.md "
                        "--targets targets.csv")
        out = args.out or str(DATA / "queues" / f"{args.campaign}.json")
        if args.out and not Path(args.out).is_absolute():
            # 相对 --out 按工作台根解析：review/campaign 只从 data/queues 读队列，
            # 写到 cwd 会让"队列已生成"和"review 找不到"同时成立。
            out = str(DATA / args.out)
        q, errs = queue_mod.build_queue(
            template_path=args.template, targets_csv=args.targets,
            campaign=args.campaign, channel=args.channel or "email",
            action=args.wave_action or "message", out_path=out,
            id_prefix=args.id_prefix or "", force=args.force, max_len=args.max_len,
            subject_template=args.subject_template)
        if errs:
            print(f"未生成（{len(errs)} 处需修）：")
            for e in errs:
                print(f"  [ERR] {e}")
            return 1
        resolved = Path(out).resolve()
        print(f"已生成 {resolved}（{len(q['items'])} 条，已过门禁）")
        print(f"路径规则：--out 的相对路径按工作台 data/ 解析，绝对路径原样使用。")
        print(f"下一步：mkt queue lint {resolved}")
        return 0

    return 1


def cmd_campaign(args):
    from core import campaign as camp, error_semantics
    cid = args.campaign
    if not cid:
        raise error_semantics.SemanticError(
            "NEEDS_USER_INPUT", "campaign 需要 campaign id。",
            missing=["campaign id"],
            impact="没有读取或写入任何 campaign 数据。",
            next_action="传一个已存在的 campaign id 后重试；不确定时先运行 mkt campaigns。",
            example="mkt campaign show askovo-p0-w1")
    if args.action == "next":
        n = camp.next_step(DATA, _ledger(), cid)
        if args.json:
            print(json.dumps(n, ensure_ascii=False, indent=1))
        else:
            print(f"{n['title']}\n  {n['command']}\n  理由：{n['why']}")
        return 0
    report = camp.collect(DATA, _ledger(), cid)
    report["next"] = camp.next_step(DATA, _ledger(), cid)
    if args.action == "show":
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0
    fmt = args.format or "md"
    if fmt == "json":
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0
    md = camp.render_markdown(report)
    if args.out:
        out = Path(args.out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md + "\n", encoding="utf-8")
        print(f"已写入 {out}")
        print("路径规则：campaign --out 的相对路径按当前目录解析。")
    else:
        print(md)
    return 0


def cmd_review(args):
    from core import campaign as camp, error_semantics
    if not args.campaign:
        raise error_semantics.SemanticError(
            "NEEDS_USER_INPUT", "review 需要 campaign id。",
            missing=["campaign id"],
            impact="没有生成任何审核预览，也没有写文件。",
            next_action="传一个已存在的 campaign id 后重试；先运行 mkt campaigns 查看可用 id。",
            example="mkt review askovo-p0-w1 --out reports/review.md")
    md = camp.review_markdown(DATA, _ledger(), args.campaign)
    if args.out:
        out = Path(args.out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md + "\n", encoding="utf-8")
        print(f"已写入 {out}")
        print("路径规则：review --out 的相对路径按当前目录解析。")
    else:
        print(md)
    return 0


def cmd_ledger(args):
    led = _ledger()
    act = args.action
    if act == "resolve":
        if not args.ref:
            raise SystemExit("ledger resolve 需要 <ref>（账本里的 ref 字段）")
        rec = led.resolve(args.ref, result=args.result, by=args.by, note=args.note)
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    rows = led.all() if args.all else led.indeterminate()
    print(f"{len(rows)} 条")
    for r in rows:
        print(f"  {r.get('ts')}  {r.get('ref')}  {r.get('channel')}  {r.get('target')}  "
              f"{r.get('result')}  {r.get('detail', '')[:60]}")
    return 0


def cmd_link(args):
    from core import links as links_mod
    if args.action == "create":
        if not (args.campaign and args.channel and args.url):
            raise SystemExit("link create 需要 --campaign --channel --url")
        rec = links_mod.make_link(DATA, url=args.url, campaign=args.campaign,
                                  channel=args.channel, content=args.content or "",
                                  medium=args.medium or "", term=args.term or "")
        print(rec["tagged_url"])
        if args.json:
            print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    rows = links_mod.list_links(DATA, args.campaign or None)
    print(f"{len(rows)} 条")
    for r in rows:
        print(f"  {r.get('campaign')}  {r.get('channel')}  {r.get('tagged_url')}")
    return 0


def cmd_brief(args):
    from core import brief_route
    payload = brief_route.run(
        args.text, data_dir=DATA, out=args.out, now=args.now or None,
        goal=args.goal, shape=args.shape,
        start=args.start, end=args.end, total=args.total,
        originals_per_wave=args.originals_per_wave,
        products=args.products, channels=args.channels,
        catalog=args.catalog, campaign_id=args.id, force=args.force,
        repo=args.repo, profile_path=args.profile, save_profile=args.save_profile,
        intent=(json.loads(Path(args.intent).read_text(encoding="utf-8"))
                if args.intent else None))
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        print(payload["markdown"], end="")
    return 0


def cmd_init(args):
    from core import onboarding
    info = onboarding.init(DATA)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=1))
    else:
        print(onboarding.render_init(info))
    return 0


def cmd_next(args):
    from core.campaign import next_step
    from core.followups import Followups
    n = next_step(DATA, _ledger(), args.campaign or None,
                  followups=Followups(DATA / "followups.jsonl"))
    if args.json:
        print(json.dumps(n, ensure_ascii=False, indent=1))
    else:
        print(f"{n['title']}\n  {n['command']}\n  理由：{n['why']}")
    return 0


def cmd_experiment(args):
    from core import experiment_hypothesis as hyp
    from core import experiments
    if args.action in ("start", "obs", "conclude", "stop", "card-check", "card-show") \
            and not args.id:
        raise SystemExit(f"experiment {args.action} 需要 --id")
    if args.action == "card-new":
        if not args.card:
            raise SystemExit("experiment card-new 需要 --card 假设卡 JSON 文件")
        card = json.loads(Path(args.card).read_text(encoding="utf-8"))
        exp = hyp.create_from_card(DATA, card)
        print(json.dumps({"exp_id": exp["exp_id"], "status": exp["status"],
                          "hypothesis_card": exp["hypothesis_card"],
                          "hypothesis_card_sha256": exp["hypothesis_card_sha256"]},
                         ensure_ascii=False, indent=1))
        return 0
    if args.action == "card-check":
        out = hyp.check_card(DATA, args.id)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0 if out["ok"] else 2
    if args.action == "card-show":
        card = hyp.load_card(DATA, args.id)
        if card is None:
            raise SystemExit(f"experiment {args.id} 没有假设卡")
        doc = hyp.next_change_hint(card, args.result) if args.result else card
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0
    if args.action == "new":
        if not (args.id and args.hypothesis and args.metric and args.rule
                and args.start and args.end):
            raise SystemExit("experiment new 需要 --id --hypothesis --metric --rule --start --end")
        field = args.field or args.metric
        agg = args.agg
        if args.metric_source == "outcomes" and field.endswith("_rate"):
            agg = "latest"  # 比率指标按最后一次观察聚合，count 只数观察条数
        exp = experiments.new_experiment(
            DATA, exp_id=args.id, hypothesis=args.hypothesis, metric=args.metric,
            decision_rule=args.rule, start=args.start, end=args.end,
            variant=args.variant or "", owner=args.owner or "",
            field=field, agg=agg,
            campaign=args.campaign or "", source=args.metric_source or "")
        print(json.dumps(exp, ensure_ascii=False, indent=1))
        return 0
    if args.action == "start":
        print(json.dumps(experiments.start_experiment(DATA, args.id), ensure_ascii=False, indent=1))
        return 0
    if args.action == "obs":
        if args.from_outcomes:
            exp = experiments.observe_from_outcomes(DATA, args.id)
            print(json.dumps({"exp_id": exp["exp_id"], "observations": len(exp["observations"]),
                              "aggregate": experiments.aggregate(exp),
                              "last": exp["observations"][-1]}, ensure_ascii=False, indent=1))
            return 0
        if not args.note:
            raise SystemExit("experiment obs 需要 --note '观察说明'（或用 --from-outcomes 自动聚合）")
        data = json.loads(args.data) if args.data else {}
        exp = experiments.record_observation(
            DATA, args.id, note=args.note, data=data,
            evidence_ref=args.evidence_ref or "", approximated=args.approximated)
        print(json.dumps({"exp_id": exp["exp_id"], "observations": len(exp["observations"]),
                          "aggregate": experiments.aggregate(exp)}, ensure_ascii=False))
        return 0
    if args.action == "list":
        exp_dir = DATA / "experiments"
        rows = sorted(exp_dir.glob("*.json")) if exp_dir.is_dir() else []
        if not rows:
            print("（无实验）")
        for path in rows:
            exp = json.loads(path.read_text(encoding="utf-8"))
            print(f"  {exp['exp_id']}  {exp['status']:8} 观察x{len(exp['observations'])}  "
                  f"{(exp.get('conclusion') or {}).get('result', '—'):12} {exp['hypothesis'][:40]}")
        return 0
    if args.action == "conclude":
        if not (args.result and args.by):
            raise SystemExit("experiment conclude 需要 --result met|not_met|inconclusive --by '判定人'")
        exp = experiments.conclude(DATA, args.id, result=args.result, decided_by=args.by)
        print(json.dumps(exp["conclusion"], ensure_ascii=False, indent=1))
        return 0
    if args.action == "stop":
        print(json.dumps(experiments.stop_experiment(DATA, args.id, reason=args.reason or ""),
                         ensure_ascii=False, indent=1))
        return 0
    return 1


def cmd_outcome(args):
    from core.attribution import OutcomeLedger
    ledger = OutcomeLedger(DATA)
    act = args.action
    if act == "event":
        if not (args.subject and args.type):
            raise SystemExit("outcome event 需要 --subject <主体> --type signal|signup|activation|paid")
        if args.type in ("activation", "paid") and not (args.verify_method and args.verify_ref):
            raise SystemExit(f"outcome event {args.type} 需要 --verify-method 与 --verify-ref"
                             "（价值事件必须带核验状态）")
        verification = None
        if args.verify_method and args.verify_ref:
            verification = {"method": args.verify_method, "ref": args.verify_ref}
        rec = ledger.add_event(subject=args.subject, event_type=args.type,
                               channel=args.channel or "", touch=args.touch or "",
                               source_ref=args.source_ref or "", approximated=args.approximated,
                               verification=verification, campaign=args.campaign or "")
        print(json.dumps(rec, ensure_ascii=False))
        return 0
    if act == "count":
        if not (args.metric and args.value is not None and args.window and args.source_ref):
            raise SystemExit("outcome count 需要 --metric --value N --window --source-ref")
        rec = ledger.add_count(metric=args.metric, value=args.value, window=args.window,
                               source_ref=args.source_ref, approximated=True,
                               campaign=args.campaign or "")
        print(json.dumps(rec, ensure_ascii=False))
        return 0
    if act == "import":
        from core.outcome_io import import_csv
        path = args.csv or args.file
        if not path:
            raise SystemExit("outcome import 需要 --csv <文件.csv>")
        mapping = {}
        for pair in (args.event_map or "").split(","):
            if "=" in pair:
                k, v = pair.split("=", 1)
                mapping[k.strip()] = v.strip()
        res = import_csv(DATA, path, campaign=args.campaign or "",
                         dry_run=args.dry_run, event_map=mapping)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 1 if res["errors"] else 0
    if act == "sync":
        if not args.campaign:
            raise SystemExit("outcome sync 需要 --campaign（把账本聚合成 count 快照）")
        from core.outcome_io import sync_ledger
        res = sync_ledger(DATA, _ledger(), args.campaign, dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    if act == "funnel":
        print(json.dumps(ledger.funnel(args.campaign or None), ensure_ascii=False, indent=1))
        return 0
    if act == "attribution":
        print(json.dumps(ledger.attribution(args.campaign or None), ensure_ascii=False, indent=1))
        return 0
    return 1


def _x_browser_payload(args):
    """解析 browser-attach 的单条正文/目标；不触碰浏览器。"""
    if args.action in ("reply", "quote"):
        target = str(getattr(args, "tweet_url", "") or "").strip()
        text = str(getattr(args, "text", "") or "").strip()
        extra = list(getattr(args, "extra", []) or [])
        if not target and "--tweet-url" in extra:
            idx = extra.index("--tweet-url")
            target = str(extra[idx + 1]).strip() if idx + 1 < len(extra) else ""
        elif not target and extra:
            target = str(extra[0]).strip()
        if not text and "--text" in extra:
            idx = extra.index("--text")
            text = str(extra[idx + 1]).strip() if idx + 1 < len(extra) else ""
        return target, text
    if getattr(args, "thread", False):
        raise SystemExit(
            "browser-attach 不支持线程发布；请显式加 --legacy-cdp 走调试浏览器，或拆成单条。")
    text = str(getattr(args, "text", "") or "").strip()
    if text and not getattr(args, "file", None):
        return "", text
    file_arg = str(getattr(args, "file", "") or "thread.json")
    path = Path(file_arg)
    if not path.is_absolute():
        vendor_path = Path(__file__).resolve().parent / "channels" / "x" / "vendor" / path
        path = vendor_path if vendor_path.exists() else path.resolve()
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SystemExit(f"读取发布文件失败：{path}（{exc}）")
    except json.JSONDecodeError as exc:
        raise SystemExit(f"发布文件不是合法 JSON：{path}（{exc}）")
    tweets = cfg.get("tweets") if isinstance(cfg, dict) else None
    if not isinstance(tweets, list) or not tweets:
        raise SystemExit(f"发布文件缺少 tweets 列表：{path}")
    if len(tweets) != 1:
        raise SystemExit(
            "browser-attach 单次只发一条；多推文线程请显式加 --legacy-cdp，或拆成单条。")
    return "", str(tweets[0]).strip()


def _x_legacy_endpoint(args):
    """legacy CDP：身份探测和 vendor 执行强制使用同一个端点。"""
    endpoint = (str(getattr(args, "cdp_url", "") or "").strip()
                or os.environ.get("MKT_CDP_URL") or os.environ.get("X_CDP_URL")
                or "http://127.0.0.1:9222")
    os.environ["MKT_CDP_URL"] = endpoint
    os.environ["X_CDP_URL"] = endpoint
    os.environ["MKT_CDP_IDENTITY_URL"] = endpoint
    os.environ["MKT_X_LEGACY_CDP"] = "1"
    return endpoint


def cmd_x(args):
    if args.action == "interactions":
        from channels.x import read_notifications
        got = read_notifications.read(DATA / "shots" / "x-interactions",
                                      data_dir=DATA, log=print)
        counts = got.get("counts") or {}
        print("X 互动（UNVERIFIED：通知页下界）")
        print("  新关注：%s｜回复：%s｜点赞：%s" % (
            counts.get("follows", 0), counts.get("replies", 0), counts.get("likes", 0)))
        if got.get("handles", {}).get("replies"):
            print("  回复者：%s" % "、".join("@" + h for h in got["handles"]["replies"][:12]))
        print("  证据：%s" % got.get("saved", ""))
        return 0

    if args.action == "stats":
        from channels.x import read_stats
        stats = read_stats.read(args.handle or "", DATA / "shots" / "x-stats",
                                log=print, data_dir=DATA)
        print(f"读数（UNVERIFIED，首周请人工对数）：@{stats['handle']}")
        print(f"  粉丝：{stats['followers'] if stats['followers'] is not None else '取不到'}"
              f"｜昨日曝光：{stats['impressions_yesterday'] if stats['impressions_yesterday'] is not None else '取不到'}")
        print(f"  证据：{stats['saved']}"
              + (f"｜截图 {len(stats['screenshots'])} 张" if stats["screenshots"] else "（无截图）"))
        if args.record:
            written = read_stats.record(DATA, stats)
            print(f"已落账：{written or '（没有可落的数字）'}（approximated 口径，来源指向快照）")
        else:
            print("默认只读不落账；人工核对数字后加 --record 才写入 outcome 计数")
        return 0

    if args.action == "radar":
        from core import kol_radar, target_filter
        if not getattr(args, "watchlist", "") or not getattr(args, "candidates", ""):
            print("拒绝执行：x radar 需要 --watchlist <json> 与 --candidates <json>")
            return 1
        wl = kol_radar.load_watchlist(Path(str(args.watchlist)))
        raw_c = json.loads(Path(str(args.candidates)).read_text(encoding="utf-8"))
        cands = raw_c if isinstance(raw_c, list) else (raw_c.get("items") or raw_c.get("candidates") or [])
        fp_path = Path(str(args.filter_policy)) if getattr(args, "filter_policy", "") else None
        fpol = target_filter.load(DATA, path=fp_path)
        got = kol_radar.rank_opportunities(cands, wl, filter_policy=fpol, limit=int(getattr(args, "limit", 20) or 20))
        print(json.dumps(got, ensure_ascii=False, indent=2))
        return 0

    # 单条 publish/reply/quote/article 默认走 browser-attach：身份观测与实际执行在同一个
    # WebBridge 受管标签里。调试浏览器 CDP 只保留为显式 legacy 通道。
    if args.action in ("publish", "reply", "quote", "article") and not getattr(args, "legacy_cdp", False):
        from core import action_gateway, operations_log
        from core.action_runner import ActionError
        from core.browser_attach import BridgeError
        from core.browser_write import ActionBlocked, StopChannel
        media_paths = [str(m) for m in (getattr(args, "media", None) or []) if str(m).strip()]
        title = str(getattr(args, "title", "") or "").strip()
        if args.action == "article":
            target = ""
            body_file = str(getattr(args, "body_file", "") or "").strip()
            text = Path(body_file).read_text(encoding="utf-8").strip() if body_file else str(getattr(args, "text", "") or "").strip()
            if not title:
                print("拒绝执行：browser-attach article 需要 --title <标题>")
                return 1
            if not text:
                print("拒绝执行：browser-attach article 需要 --body-file <md> 或 --text <正文>")
                return 1
        else:
            try:
                target, text = _x_browser_payload(args)
            except SystemExit as exc:
                print(str(exc))
                return 1
            if not text:
                print("拒绝执行：browser-attach 需要非空正文（--text，或 --file 里的单条 tweets[0]）")
                return 1
            if len(text) > 280:
                print(f"拒绝执行：正文 {len(text)} 字符，超过 X 的 280 字符预检上限")
                return 1
            if args.action in ("reply", "quote") and not target:
                print(f"拒绝执行：browser-attach {args.action} 需要 --tweet-url <推文 URL>")
                return 1
        recorder = operations_log.LedgerRecorder(_ledger())
        try:
            rec = action_gateway.execute(
                channel="x", action=args.action, data_dir=DATA,
                campaign=args.campaign or "", go=_execution_go(args),
                target=target, text=text, title=title or None,
                media=media_paths or None, transport="browser-attach",
                actor=getattr(args, "actor", "") or "")
        except (ActionError, ActionBlocked, StopChannel, BridgeError) as exc:
            print(f"拒绝执行：{exc}")
            from core import action_resolution
            recovery = action_resolution.recovery(
                {"kind": "channel", "channel": "x", "action": args.action},
                {"code": str(getattr(exc, "code", "") or type(exc).__name__),
                 "detail": str(exc)}, route="browser-attach")
            print(json.dumps(recovery, ensure_ascii=False))
            return 1
        try:
            recorder.flush_operations(
                DATA, channel="x", action=args.action, target=target,
                text=text, campaign=args.campaign or "", go=_execution_go(args),
                operator="cli:mkt-x:browser-attach")
        except Exception as exc:  # noqa: BLE001 日志失败不掩盖动作结果
            print(f"[opslog] 操作日志写入失败：{exc}")
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        result = str(rec.get("result") or "")
        if result in ("committed", "dry-run", "skipped"):
            return 0
        return 3 if result == "indeterminate" else 1

    # x engage (follow/like) 也默认走 WebBridge 后台受管标签；仅 --legacy-cdp 走旧调试浏览器。
    if args.action == "engage" and not getattr(args, "legacy_cdp", False):
        from core import action_gateway, operations_log
        from core.action_runner import ActionError
        from core.browser_attach import BridgeError
        from core.browser_write import ActionBlocked, StopChannel
        extra = list(getattr(args, "extra", None) or [])
        sub = str(extra[0]).strip().lower() if extra else ""
        items = [str(x).strip() for x in extra[1:] if str(x).strip()]
        if sub not in ("follow", "like") or not items:
            print("拒绝执行：x engage 需要子动作与目标，如 follow @handle 或 like <tweet_url>")
            return 1
        if len(items) > 10:
            print("拒绝执行：x engage 单次最多 10 个目标")
            return 1
        recorder = operations_log.LedgerRecorder(_ledger())
        last_rc = 0
        for raw_item in items:
            engage_target = f"{sub}:{raw_item}"
            try:
                rec = action_gateway.execute(
                    channel="x", action="engage", data_dir=DATA,
                    campaign=args.campaign or "", go=_execution_go(args),
                    target=engage_target, text="", transport="browser-attach",
                    actor=raw_item.lstrip("@") if sub == "follow" else (getattr(args, "actor", "") or ""))
            except (ActionError, ActionBlocked, StopChannel, BridgeError) as exc:
                print(f"拒绝执行：{exc}")
                return 1
            print(json.dumps(rec, ensure_ascii=False, indent=1))
            result = str(rec.get("result") or "")
            if result not in ("committed", "dry-run", "skipped"):
                last_rc = 3 if result == "indeterminate" else 1
        try:
            recorder.flush_operations(
                DATA, channel="x", action="engage", target=",".join(items)[:200],
                text="", campaign=args.campaign or "", go=_execution_go(args),
                operator="cli:mkt-x:browser-attach")
        except Exception as exc:  # noqa: BLE001
            print(f"[opslog] 操作日志写入失败：{exc}")
        return last_rc

    previous_legacy_env = os.environ.get("MKT_X_LEGACY_CDP")
    try:
        from channels.x.adapter import run as x_run
        if args.action == "message" and not getattr(args, "legacy_cdp", False):
            print("x message 暂不支持 browser-attach；请显式加 --legacy-cdp（需已登录调试浏览器）")
            return 1
        endpoint = _x_legacy_endpoint(args)
        if _execution_go(args):
            print(f"[x] legacy CDP：{endpoint}（显式通道；身份探测与执行同端点）")
        identity_evidence = None
        if _execution_go(args):
            # G-01：CLI adhoc 直通路径同样过账号身份门禁——绑定身份的授权下，
            # 浏览器实际账号必须与授权一致；未绑定授权不介入（legacy 语义不变）。
            # 门禁返回的观测证据必须随回执落账，否则三条入口的回执字段不一致。
            from core.action_runner import ActionError, gate_account_identity
            try:
                identity_evidence = gate_account_identity(
                    "x", DATA, getattr(args, "account", "") or "")
            except ActionError as exc:
                print(f"拒绝执行：{exc}")
                return 1
        extra = list(args.extra or [])
        if getattr(args, "file", None):
            extra += ["--file", args.file]
        if getattr(args, "thread", False):
            extra += ["--thread"]
        # reply 的 vendor 参数原先只能靠 "--" 透传，argparse 会拒绝；显式暴露两个参数。
        if getattr(args, "tweet_url", None):
            extra += ["--tweet-url", args.tweet_url]
        if getattr(args, "text", None):
            extra += ["--text", args.text]
        # CLI 直通入口也要落统一操作日志（§4.2）：捕获本次动作新增的账本行，
        # 结束后按动作现场扩写成完整记录（不依赖事后扫账本的时间启发式）。
        from core import operations_log
        from core import action_gateway
        recorder = operations_log.LedgerRecorder(_ledger())
        from core.platform_compliance import owner_attested_active
        execution_mode = "owner_attested_cdp" if owner_attested_active(DATA, "x") else "user_visible_cdp"
        try:
            with _write_lease("x", getattr(args, "account", "")):
                rc = x_run(args.action, extra, go=_execution_go(args), adhoc=args.adhoc,
                           campaign=args.campaign, ledger=recorder, data_dir=DATA,
                           identity=identity_evidence, execution_mode=execution_mode)
        except action_gateway.AccountBusy as exc:
            print(f"拒绝执行：{exc}")
            return 1
        try:
            recorder.flush_operations(
                DATA, channel="x", action=args.action,
                target=getattr(args, "tweet_url", None) or "",
                text=getattr(args, "text", None),
                campaign=args.campaign or "", go=_execution_go(args),
                operator="cli:mkt-x:legacy-cdp")
        except Exception as exc:  # noqa: BLE001 日志失败不掩盖动作结果
            print(f"[opslog] 操作日志写入失败：{exc}")
    finally:
        if previous_legacy_env is None:
            os.environ.pop("MKT_X_LEGACY_CDP", None)
        else:
            os.environ["MKT_X_LEGACY_CDP"] = previous_legacy_env
    return rc


def cmd_email(args):
    legacy = bool(getattr(args, "legacy_cdp", False))
    if args.action == "inbox":
        from channels import email_cdp
        email_cdp.scan(legacy_cdp=legacy, data_dir=DATA)
        return 0
    if args.action == "bounces":
        from channels import email_cdp
        email_cdp.bounces(legacy_cdp=legacy, data_dir=DATA)
        return 0
    # 写动作统一走 SMTP 队列（publish/reply/message 同一管道，campaign 区分）
    from channels.email_smtp import BatchBlocked, send_queue
    from core import action_gateway
    try:
        with _write_lease("email", getattr(args, "account", "")):
            res = send_queue(args.queue, go=_execution_go(args), adhoc=args.adhoc, only=args.only,
                             campaign=args.campaign, data_dir=DATA,
                             ledger=_ledger(), throttle=_throttle(),
                             operator="mkt:email",
                             resume_batch=bool(getattr(args, "resume_batch", False)),
                             run_id=str(getattr(args, "run_id", "") or ""))
    except action_gateway.AccountBusy as exc:
        print(f"拒绝执行：{exc}")
        return 1
    except BatchBlocked as exc:
        print(str(exc), file=sys.stderr)
        return 3
    indeterminate = [r for r in res if r.get("result") == "indeterminate"]
    failed = [r for r in res if r.get("result") in ("failed", "rejected")]
    gaps = [r for r in res if r.get("audit_gap")]
    if indeterminate:
        print("发送结果未知（INDETERMINATE）：服务端可能已收下该邮件。本批已中止，"
              "未发送的条目没有动作；先人工核实，再 mkt ledger resolve。",
              file=sys.stderr)
        return 3
    if gaps:
        print("发送已发生但操作日志写入失败（审计缺口）：%s。"
              "不得视为完整核验通过；缺口见 %s。"
              % (gaps[0].get("audit_gap_reason", ""),
                 gaps[0].get("audit_gap", "")), file=sys.stderr)
        return 3
    return 1 if failed else 0


def cmd_reddit(args):
    from channels import reddit
    legacy = bool(getattr(args, "legacy_cdp", False))
    if args.action == "search":
        reddit.search(args.query, limit=args.limit, legacy_cdp=legacy, data_dir=DATA)
        return 0
    if args.action == "reply":
        text = Path(args.text_file).read_text(encoding="utf-8").strip() \
            if args.text_file else args.text
        from core import action_gateway
        try:
            with _write_lease("reddit", getattr(args, "account", "")):
                rec = reddit.reply(args.url, text, go=_execution_go(args), adhoc=args.adhoc,
                                   campaign=args.campaign, ledger=_ledger(), data_dir=DATA,
                                   legacy_cdp=legacy)
        except action_gateway.AccountBusy as exc:
            print(f"拒绝执行：{exc}")
            return 1
        return 0 if rec["result"] in ("committed", "dry-run") else 1
    if args.action == "publish":
        body = Path(args.body_file).read_text(encoding="utf-8").strip() \
            if args.body_file else (args.body or "")
        from core import action_gateway
        try:
            with _write_lease("reddit", getattr(args, "account", "")):
                rec = reddit.publish(args.sub, args.title, body, go=_execution_go(args), adhoc=args.adhoc,
                                     campaign=args.campaign, ledger=_ledger(), data_dir=DATA,
                                     legacy_cdp=legacy)
        except action_gateway.AccountBusy as exc:
            print(f"拒绝执行：{exc}")
            return 1
        return 0 if rec["result"] in ("committed", "dry-run") else 1
    return 2


def cmd_linkedin(args):
    from channels import linkedin
    legacy = bool(getattr(args, "legacy_cdp", False))
    if args.action == "search":
        linkedin.search(args.keywords, limit=args.limit, legacy_cdp=legacy, data_dir=DATA)
        return 0
    if args.action == "message":
        note = Path(args.note_file).read_text(encoding="utf-8").strip() \
            if args.note_file else args.note
        from core import action_gateway
        try:
            with _write_lease("linkedin", getattr(args, "account", "")):
                rec = linkedin.message(args.url, note, go=_execution_go(args), adhoc=args.adhoc,
                                       campaign=args.campaign, ledger=_ledger(), data_dir=DATA,
                                       legacy_cdp=legacy)
        except action_gateway.AccountBusy as exc:
            print(f"拒绝执行：{exc}")
            return 1
        return 0 if rec["result"] in ("committed", "dry-run") else 1
    return 2


def cmd_github(args):
    from channels import github
    if args.action == "audit":
        github.audit(args.repo)
        return 0
    if args.action == "search":
        github.search(args.query, limit=args.limit)
        return 0
    if args.action == "inbox":
        github.inbox(args.repo)
        return 0
    if args.action == "awesome-check":
        from core import awesome_pr
        if not args.repo or not getattr(args, "product_repo", ""):
            print("拒绝执行：github awesome-check 需要 --repo <awesome_owner/repo> 与 --product-repo <owner/repo>")
            return 1
        got = awesome_pr.check_target(
            args.repo, args.product_repo,
            product_stars=getattr(args, "product_stars", None),
        )
        print(json.dumps(got, ensure_ascii=False, indent=2))
        return 0 if got.get("ok") else 1
    if args.action == "awesome-status":
        from core import awesome_pr
        refs = [str(x) for x in (getattr(args, "pr", None) or []) if str(x).strip()]
        if not refs:
            print("拒绝执行：github awesome-status 需要至少一个 --pr <owner/repo#N 或 URL>")
            return 1
        got = awesome_pr.check_open_prs(refs)
        print(json.dumps(got, ensure_ascii=False, indent=2))
        return 0
    if args.action == "reply":
        text = Path(args.text_file).read_text(encoding="utf-8").strip() \
            if args.text_file else args.text
        from core import action_gateway
        try:
            with _write_lease("github", getattr(args, "account", "")):
                rec = github.reply(args.repo, args.number, text, go=_execution_go(args), adhoc=args.adhoc,
                                   campaign=args.campaign, ledger=_ledger(), data_dir=DATA)
        except action_gateway.AccountBusy as exc:
            print(f"拒绝执行：{exc}")
            return 1
        detail = rec.get("detail", "")
        print(f"github reply -> {rec['result']}"
              + (f"（{detail}）" if detail else "")
              + (f"  evidence: {rec.get('evidence')}" if rec.get("evidence") else ""))
        return 0 if rec["result"] in ("committed", "dry-run") else 1
    return 2


def cmd_hn(args):
    from channels import hn
    legacy = bool(getattr(args, "legacy_cdp", False))
    if args.action == "search":
        hn.search(args.query, limit=args.limit)
        return 0
    if args.action == "inbox":
        hn.inbox(legacy_cdp=legacy, data_dir=DATA)
        return 0
    text = Path(args.text_file).read_text(encoding="utf-8").strip() \
        if args.text_file else (args.text or "")
    from core import action_gateway
    try:
        with _write_lease("hn", getattr(args, "account", "")):
            if args.action == "publish":
                rec = hn.publish(args.title, url=args.url, text=text or None,
                                 go=_execution_go(args), adhoc=args.adhoc, campaign=args.campaign,
                                 ledger=_ledger(), data_dir=DATA, legacy_cdp=legacy)
            else:  # reply
                rec = hn.reply(args.item, text, go=_execution_go(args), adhoc=args.adhoc,
                               campaign=args.campaign, ledger=_ledger(), data_dir=DATA,
                               legacy_cdp=legacy)
    except action_gateway.AccountBusy as exc:
        print(f"拒绝执行：{exc}")
        return 1
    detail = rec.get("detail", "")
    print(f"hn {args.action} -> {rec['result']}"
          + (f"（{detail}）" if detail else "")
          + (f"  evidence: {rec.get('evidence')}" if rec.get("evidence") else ""))
    return 0 if rec["result"] in ("committed", "dry-run") else 1


def cmd_douyin(args):
    from channels import douyin
    try:
        return _cmd_douyin(args, douyin)
    except douyin.DouyinError as exc:
        raise SystemExit(f"抖音拒绝执行：{exc}")


def _cmd_douyin(args, douyin):
    if args.action == "auth":
        if args.logout:
            douyin.auth_logout()
            print("已退出抖音登录态")
            return 0
        if args.complete:
            state = douyin.auth_complete()
            print(json.dumps(state, ensure_ascii=False, indent=1))
            return 0 if state.get("status") not in ("pending",) else 1
        if args.begin:
            state = douyin.auth_begin()
            print(json.dumps(state, ensure_ascii=False, indent=1))
            if state.get("qr_image_path"):
                print(f"二维码：{state['qr_image_path']}（用抖音扫码确认；登录态 1 天有效）")
            return 0
        state = douyin.auth_status()
        print(json.dumps(state, ensure_ascii=False, indent=1))
        return 0 if state["logged_in"] and not state["missing_scopes"] else 1
    if args.action == "videos":
        print(json.dumps(douyin.video_list(count=args.count), ensure_ascii=False, indent=1))
        return 0
    if args.action == "comments":
        if not args.video_id:
            raise SystemExit("comments 需要 --video-id")
        print(json.dumps(douyin.comment_list(args.video_id, page_size=args.page_size),
                         ensure_ascii=False, indent=1))
        return 0
    if args.action == "search":
        if not args.query:
            raise SystemExit("search 需要 --query")
        print(json.dumps(douyin.search(args.query, limit=args.limit),
                         ensure_ascii=False, indent=1))
        return 0

    # 写操作：与队列、MCP 共用统一网关（暂停/审批/租约/账本）。
    from core import action_gateway
    from core.action_runner import ActionError
    text = Path(args.text_file).read_text(encoding="utf-8").strip() \
        if args.text_file else (args.text or "")
    kwargs = {
        "channel": "douyin", "action": args.action, "data_dir": DATA,
        "campaign": args.campaign or "", "go": _execution_go(args),
        "allow_unverified": args.allow_unverified, "target": args.target or "",
        "text": text, "account": args.account or "",
    }
    if args.action == "reply":
        kwargs["number"] = args.comment_id
    try:
        rec = action_gateway.execute(**kwargs)
    except ActionError as exc:
        raise SystemExit(f"动作拒跑：{exc}")
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    return 0 if rec.get("result") in ("committed", "dry-run") else 3 \
        if rec.get("result") == "indeterminate" else 1


def cmd_memory(args):
    """Read-only, privacy-safe patterns from execution receipts (never auto-replay)."""
    from core.operations_memory import summarize
    result = summarize(_ledger().all(), campaign=args.campaign,
                       channel=args.channel, minimum_confirmed=args.minimum_confirmed)
    serialized = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        if output.exists() and not args.force:
            print(f"输出已存在: {output}（加 --force 才覆盖）")
            return 1
        output.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 0


def cmd_scorecard(args):
    from core import scorecard
    payload = scorecard.build(Path(DATA), campaign=args.campaign, since=args.since)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        rendered = scorecard.markdown(payload)
        print(rendered)
        if args.output:
            out = Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(rendered, encoding="utf-8")
    return 0


def cmd_optimize(args):
    from core import optimization, scorecard
    from core.operations_memory import summarize
    card = scorecard.build(Path(DATA), campaign=args.campaign, since=args.since)
    memory = summarize(_ledger().all(), campaign=args.campaign,
                       channel=args.channel, minimum_confirmed=args.minimum_confirmed)
    payload = optimization.propose(card, memory=memory)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        rendered = optimization.markdown(payload)
        print(rendered)
        if args.output:
            out = Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(rendered, encoding="utf-8")
    return 0


def cmd_gtm(args):
    cmd = getattr(args, "gtm_cmd", None)
    if cmd == "diagnose":
        from core import gtm
        facts = _load_facts(args.facts)
        payload = gtm.diagnose(facts)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            rendered = gtm.markdown(payload)
            print(rendered)
            if args.output:
                out = Path(args.output)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(rendered, encoding="utf-8")
        return 0
    from core import gtm_design
    if cmd == "taxonomy":
        payload = {
            "schema": gtm_design.SCHEMA,
            "objects": [{"id": key, "label": value["label"],
                         "motions": value["motions"]} for key, value in gtm_design.OBJECTS.items()],
            "objectives": [{"id": key, "label": value["label"],
                            "not_success": value["not_success"]}
                           for key, value in gtm_design.OBJECTIVES.items()],
            "motions": [{"id": key, "label": value["label"],
                         "objects": value["objects"], "objectives": value["objectives"],
                         "requires": value["requires"]}
                        for key, value in gtm_design.MOTIONS.items()],
            "requirements": gtm_design.REQUIREMENTS,
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=1))
        else:
            print("对象：" + "、".join(f"{row['label']}({row['id']})" for row in payload["objects"]))
            print("目标：" + "、".join(f"{row['label']}({row['id']})" for row in payload["objectives"]))
            print("机制：" + "、".join(f"{row['label']}({row['id']})" for row in payload["motions"]))
        return 0
    if cmd == "lint":
        payload = gtm_design.load_json_arg(args.file)
        problems = gtm_design.lint(payload)
        if args.json:
            print(json.dumps({"ok": not problems, "problems": problems},
                             ensure_ascii=False, indent=1))
        else:
            print("设计自洽。" if not problems else "发现问题：\n" + "\n".join(f"- {p}" for p in problems))
        return 0 if not problems else 1
    if cmd == "design":
        try:
            constraints = gtm_design.load_json_arg(args.constraints) if args.constraints else {}
            proposal = gtm_design.load_json_arg(args.proposal) if args.proposal else {}
            payload = gtm_design.design(
                args.task,
                object_id=args.object or None,
                objective_id=args.objective or None,
                constraints=constraints,
                proposal=proposal or None,
            )
        except (OSError, ValueError) as exc:
            print(f"设计失败：{exc}", file=sys.stderr)
            return 2
        if args.save:
            saved = Path(args.save)
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                             encoding="utf-8")
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=1))
        else:
            rendered = gtm_design.render(payload)
            print(rendered)
            if args.out:
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(rendered, encoding="utf-8")
        return 0
    if cmd == "handoff":
        try:
            design = gtm_design.load_json_arg(args.design)
            product = gtm_design.load_json_arg(args.product) if args.product else None
            payload = gtm_design.handoff(design, product=product)
        except (OSError, ValueError) as exc:
            print(f"交接失败：{exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=1))
        else:
            rendered = gtm_design.render_handoff(payload)
            print(rendered)
            if args.out:
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(rendered, encoding="utf-8")
        return 0
    print("用法: mkt gtm diagnose --facts <facts.json> | "
          "mkt gtm design \"<任务>\" [--object …] [--objective …] | mkt gtm lint <file> | "
          "mkt gtm taxonomy", file=sys.stderr)
    return 2


def cmd_goal(args):
    from core import goals
    try:
        facts = _load_facts(args.facts)
    except (OSError, ValueError) as e:
        print(f"事实包读不了：{e}", file=sys.stderr)
        return 2
    act = args.action
    try:
        if act == "list":
            payload = goals.list_goals(facts)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=1))
                return 0
            rendered = goals.render_list(payload)
        elif act == "plan":
            platforms = _split_platforms(getattr(args, "platforms", ""))
            plan = goals.build_plan(facts, args.goal, platforms=platforms,
                                    target=args.target, window_days=args.window_days,
                                    secondary_goal_id=args.secondary or None,
                                    secondary_target=args.secondary_target)
            if args.json:
                print(json.dumps(plan, ensure_ascii=False, indent=1))
                return 0
            rendered = goals.render_plan(plan)
        elif act == "select":
            platforms = _split_platforms(args.platforms)
            selection = goals.select(facts, args.goal, platforms,
                                     target=args.target, window_days=args.window_days,
                                     note=args.note,
                                     secondary_goal_id=args.secondary or None,
                                     secondary_target=args.secondary_target)
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(selection, ensure_ascii=False, indent=1) + "\n",
                           encoding="utf-8")
            if args.json:
                print(json.dumps(selection, ensure_ascii=False, indent=1))
            else:
                print(f"已写入选择：{out}")
                goal_label = selection["goal_id"]
                if selection.get("secondary_goal_id"):
                    goal_label += f" + {selection['secondary_goal_id']}"
                print(f"目标：{goal_label}；平台：{'、'.join(selection['selected'])}")
                print(f"下一步：python3 mkt.py strategy build --facts {args.facts} "
                      f"--selection {out}")
            return 0
        else:
            print("用法: mkt goal list|plan|select", file=sys.stderr)
            return 2
    except goals.GoalError as e:
        print(f"不能生成：{e}", file=sys.stderr)
        return 2
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8")
        print(f"已生成：{out}")
    else:
        print(rendered)
    return 0


def cmd_sprint(args):
    from core import goals, sprint
    try:
        if getattr(args, "selection", ""):
            facts = _load_facts(args.facts)
            goal_plan = _goal_plan_from_selection(args.selection, facts)
        else:
            facts = _load_facts(args.facts)
            platforms = _split_platforms(getattr(args, "platforms", ""))
            goal_plan = goals.build_plan(
                facts, args.goal, platforms=platforms,
                target=args.target, window_days=None,
                secondary_goal_id=args.secondary or None,
                secondary_target=args.secondary_target)
        plan = sprint.build(goal_plan, days=args.days, start=args.start,
                            hours_per_day=args.hours_per_day,
                            launch_hour=args.launch_hour)
        if args.json:
            print(json.dumps(plan, ensure_ascii=False, indent=1))
            return 0
        rendered = sprint.render(plan)
    except (goals.GoalError, sprint.SprintError) as e:
        print(f"不能生成：{e}", file=sys.stderr)
        return 2
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8")
        print(f"已生成：{out}")
    else:
        print(rendered)
    return 0


def _goal_plan_for(args, facts):
    from core import goals
    if getattr(args, "selection", ""):
        return _goal_plan_from_selection(args.selection, facts)
    platforms = _split_platforms(getattr(args, "platforms", ""))
    return goals.build_plan(
        facts, args.goal, platforms=platforms,
        secondary_goal_id=args.secondary or None)


def cmd_channel(args):
    from core import channels, goals
    act = args.action
    if act == "venues":
        rows = channels.VENUES
        if args.platform:
            rows = [r for r in rows if r["platform"] == args.platform]
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return 0
        from core.narrative import table
        print(table(["id", "平台", "地方", "人群", "能不能发", "怎么进", "信号"],
                    [[r["id"], r["platform"], r["name"], "、".join(r["audience"]),
                      r["promo"], r["access"], f"{r['signal_density']}/3"]
                     for r in rows]))
        return 0

    facts = _load_facts(args.facts)
    try:
        goal_plan = (_goal_plan_for(args, facts)
                     if getattr(args, "goal", "") or getattr(args, "selection", "")
                     else None)
        if act == "score":
            row = channels.venue(args.venue)
            scored = channels.score_venue(row, facts, goal_plan)
            if args.json:
                print(json.dumps(scored, ensure_ascii=False, indent=1))
            else:
                print(f"{scored['name']}：{scored['score']} 分；"
                      f"受众命中 {'、'.join(scored['audience_hits']) or '无'}；"
                      f"promo={scored['promo']}，access={scored['access']}")
            return 0
        plan = channels.plan(facts, goal_plan)
        if args.json:
            print(json.dumps(plan, ensure_ascii=False, indent=1))
            return 0
        rendered = channels.render(plan)
    except (goals.GoalError, ValueError) as e:
        print(f"不能生成：{e}", file=sys.stderr)
        return 2
    if getattr(args, "out", ""):
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8")
        print(f"已生成：{out}")
    else:
        print(rendered)
    return 0


def cmd_deal(args):
    from core import conversion
    deals = conversion.Deals(DATA / "deals.jsonl")
    act = args.action
    try:
        if act == "add":
            rec = deals.add(args.contact, name=args.name, campaign=args.campaign,
                            owner=args.owner, note=args.note)
            print(json.dumps(rec, ensure_ascii=False, indent=1) if args.json
                  else f"已建 {rec['id']}：{rec['name']}（{rec['stage']}）")
            return 0
        if act == "advance":
            rec = deals.advance(args.id, args.stage, args.by,
                                evidence=args.evidence, note=args.note,
                                verification_method=getattr(args, "verify_method", ""),
                                verification_ref=getattr(args, "verify_ref", ""))
            print(json.dumps(rec, ensure_ascii=False, indent=1) if args.json
                  else f"{rec['id']} → {rec['stage']}")
            return 0
        if act == "qualify":
            criteria = {"trigger": args.trigger, "contactable": args.contactable,
                        "data": args.data, "cost": args.cost, "price": args.price}
            out = deals.qualify(args.id, criteria)
            print(json.dumps(out, ensure_ascii=False, indent=1) if args.json
                  else f"{args.id}：{out['result']['score']}/5，"
                       f"{'合格' if out['result']['qualified'] else '未合格'}")
            return 0
        if act == "list":
            rows = [r for r in deals.all() if not args.stage or r["stage"] == args.stage]
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=1))
                return 0
            from core.narrative import table
            print(table(["id", "对象", "阶段", "报价", "更新"],
                        [[r["id"], r.get("name", ""), r["stage"],
                          r.get("value", 0), r["updated"]] for r in rows]))
            return 0
        if act == "funnel":
            data = deals.funnel(args.on or None)
            print(json.dumps(data, ensure_ascii=False, indent=1) if args.json
                  else conversion.render_status(data))
            return 0
        if act == "next":
            on = args.on or conversion._today()
            rows = []
            for row in deals.all():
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
            rows.sort(key=lambda r: (r["next"]["due_in_days"], r["id"]))
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=1))
            else:
                print(conversion.render_next(rows))
            return 0
        if act == "quote":
            deal = deals.get(args.id)
            out = conversion.quote(deal, args.offer)
            rendered = conversion.render_quote(out)
            if args.json:
                print(json.dumps(out, ensure_ascii=False, indent=1))
                return 0
            if args.out:
                path = Path(args.out)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(rendered, encoding="utf-8")
                print(f"已生成：{path}")
            else:
                print(rendered)
            return 0
        if act == "objections":
            if args.json:
                print(json.dumps(conversion.OBJECTIONS, ensure_ascii=False, indent=1))
                return 0
            from core.narrative import table
            print(table(["异议", "信号", "怎么回", "什么时候走开"],
                        [[o["label"], o["signal"], o["response"], o["walk_away"]]
                         for o in conversion.OBJECTIONS]))
            return 0
    except conversion.ConversionError as e:
        print(f"不能执行：{e}", file=sys.stderr)
        return 2
    print("用法: mkt deal add|advance|qualify|list|next|funnel|quote|objections",
          file=sys.stderr)
    return 2


def _split_platforms(raw):
    if not raw:
        return None
    return [x.strip() for x in str(raw).replace("，", ",").split(",") if x.strip()]


def cmd_schedule(args):
    from core import scheduler
    data = Path(DATA)
    if args.action == "add":
        schedule = scheduler.add(
            data, schedule_id=args.id, queues=args.queue or [],
            interval_minutes=args.interval, go=_execution_go(args), max_waves=args.max_waves)
        print(json.dumps(schedule, ensure_ascii=False, indent=2))
        return 0
    if args.action == "list":
        print(json.dumps(scheduler.list_schedules(data), ensure_ascii=False, indent=2))
        return 0
    if args.action == "tick":
        result = scheduler.tick(data)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if not any(item.get("outcome") == "needs_review" for item in result["ran"]) else 3
    if args.action == "status":
        print(json.dumps(scheduler.list_schedules(data), ensure_ascii=False, indent=2))
        return 0
    if args.action == "resume":
        if not (args.id and args.note):
            raise SystemExit("schedule resume 需要 --id 与 --note")
        schedule = scheduler.resume(data, args.id, note=args.note, by=args.by)
        print(json.dumps(schedule, ensure_ascii=False, indent=2))
        return 0
    raise SystemExit(f"未知 schedule 动作: {args.action}")


def cmd_workflow(args):
    """Versioned, approved, replayable operation recipes (no implicit sends)."""
    from core import workflows
    from core import action_gateway
    data = Path(DATA)
    action = args.action
    if action == "list":
        rows = workflows.list_workflows(data)
        print(json.dumps([
            {"id": row["workflow"]["id"], "version": row["workflow"].get("version"),
             "channel": row["workflow"].get("channel"), "action": row["workflow"].get("action"),
             "approval": row["approval"]}
            for row in rows
        ], ensure_ascii=False, indent=2))
        return 0
    if action == "show":
        workflow = workflows.find_workflow(data, args.workflow_id)
        print(json.dumps({"workflow": workflow, "approval": workflows.approval(data, workflow),
                          "errors": workflows.lint(workflow)}, ensure_ascii=False, indent=2))
        return 0
    if action == "lint":
        workflow = workflows.find_workflow(data, args.workflow_id)
        errors = workflows.lint(workflow)
        print(json.dumps({"workflow_id": workflow["id"], "errors": errors,
                          "status": "pass" if not errors else "fail"}, ensure_ascii=False, indent=2))
        return 0 if not errors else 1
    if action == "learn":
        if not args.trace:
            raise SystemExit("workflow learn 需要 --trace trace.json")
        trace = json.loads(Path(args.trace).read_text(encoding="utf-8"))
        workflow = workflows.learn_from_trace(trace, workflow_id=args.workflow_id, name=args.name)
        path = workflows.save_workflow(data, workflow)
        print(json.dumps({"status": "learned", "path": str(path), "workflow_id": workflow["id"],
                          "steps": len(workflow["steps"]),
                          "approval": workflows.approval(data, workflow)}, ensure_ascii=False, indent=2))
        return 0
    if action == "approve":
        workflow = workflows.find_workflow(data, args.workflow_id)
        result = workflows.approve(data, workflow, by=args.by, days=args.days, note=args.note or "")
        print(json.dumps({"status": "approved", "workflow_id": workflow["id"],
                          "path": result["path"], "approval": result["approval"]},
                         ensure_ascii=False, indent=2))
        return 0
    if action == "replay":
        workflow = workflows.find_workflow(data, args.workflow_id)
        values = {}
        for pair in args.var or []:
            key, sep, value = str(pair).partition("=")
            if not sep or not key:
                raise SystemExit(f"--var 需要 key=value，收到 {pair!r}")
            values[key] = value
        needs_page = any(str(step.get("kind")) in ("open", "fill", "click", "press", "read")
                         for step in workflow.get("steps") or [])
        page = browser = None
        if needs_page:
            if not args.cdp_url:
                raise SystemExit("该 workflow 含 UI 步骤，需要 --cdp-url http://127.0.0.1:9222")
            from core import cdp
            browser, page = cdp.connect(args.cdp_url)
        def _executor(**kwargs):
            return action_gateway.execute(data_dir=str(data), log=print, **kwargs)
        try:
            result = workflows.replay(data, workflow, page=page, executor=_executor,
                                      go=_execution_go(args), campaign=args.campaign or "",
                                      values=values, log=print)
        finally:
            if page is not None:
                try:
                    cdp.release_page(page)
                finally:
                    if browser is not None:
                        browser.close()
        print(json.dumps({key: value for key, value in result.items() if key != "run"},
                         ensure_ascii=False, indent=2))
        return 0 if result["status"] in ("completed", "dry-run") else 3
    if action == "runs":
        rows = workflows.list_runs(data, args.workflow_id)
        print(json.dumps([
            {"run_id": row.get("run_id"), "workflow_id": row.get("workflow_id"),
             "status": row.get("status"), "stop_reason": row.get("stop_reason"),
             "steps": len(row.get("steps") or []), "started_at": row.get("started_at")}
            for row in rows
        ], ensure_ascii=False, indent=2))
        return 0
    if action == "reconcile":
        if not (args.run and args.outcome and args.note):
            raise SystemExit("workflow reconcile 需要 --run <id> --outcome sent|not_sent --note '…'")
        run = workflows.reconcile(data, args.run, outcome=args.outcome, note=args.note, by=args.by)
        print(json.dumps({"run_id": run["run_id"], "status": run["status"],
                          "reconciliations": run.get("reconciliations")}, ensure_ascii=False, indent=2))
        return 0
    raise SystemExit(f"未知 workflow 动作: {action}")


def cmd_playbook(args):
    from core import playbooks
    if args.name != "github-inbox":
        raise SystemExit(f"未知 playbook: {args.name}")
    if args.input:
        rows = json.loads(Path(args.input).read_text(encoding="utf-8"))
    else:
        from channels import github
        rows = github.inbox(args.repo)
    campaign = args.campaign or ("github-inbox-" + args.repo.replace("/", "-"))
    plan = playbooks.triage_github_inbox(rows, args.repo)
    plan, plan_file = playbooks.save_plan(DATA, plan, campaign=campaign)
    result = {"plan": str(plan_file), "counts": plan.get("counts", {})}
    if args.drafts:
        drafts = playbooks.load_drafts(args.drafts)
        out = Path(args.out or (DATA / "queues" / f"{campaign}.json"))
        queue, errs, meta = playbooks.build_reply_queue(
            plan, drafts, out, force=args.force)
        result.update({"queue": str(out), "queue_errors": errs,
                       **meta})
        if errs:
            print(json.dumps(result, ensure_ascii=False, indent=1))
            return 1
        print(f"已生成 {out}（{meta.get('items', 0)} 条候选回复）")
        print(f"下一步：mkt queue lint {out}；mkt plan approve --id <plan_id> --by <人>；"
              f"mkt queue run {out}（先 dry-run，再 --go）")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(playbooks.render_markdown(plan))
        print(f"计划：{plan_file}")
    return 0


def cmd_action(args):
    from core import action_gateway
    from core.action_runner import ActionError
    from core.browser_attach import BridgeError
    from core.browser_write import ActionBlocked, StopChannel
    transport = getattr(args, "transport", "") or ""
    if transport == "browser-attach":
        from core import engagement_cycle as cycle
        cycle._use_session(getattr(args, "session", "") or cycle.bridge_session(
            cycle.load_policy(DATA)))
    text = Path(args.text_file).read_text(encoding="utf-8").strip() \
        if args.text_file else args.text
    try:
        rec = action_gateway.execute(
            channel=args.channel, action=args.action, data_dir=DATA,
            campaign=args.campaign or "", go=_execution_go(args),
            allow_unverified=args.allow_unverified, target=args.target,
            text=text, title=args.title, url=args.url,
            subreddit=args.subreddit, number=args.number,
            extra=args.extra, routine=args.routine, account=args.account,
            platform_user_id=args.platform_user_id or None,
            transport=transport, actor=getattr(args, "actor", "") or "",
            media=[str(m) for m in (getattr(args, "media", None) or []) if str(m).strip()] or None,
            legacy_cdp=bool(getattr(args, "legacy_cdp", False)))
    except (ActionError, ActionBlocked, StopChannel, BridgeError) as exc:
        raise SystemExit(f"动作拒跑：{exc}")
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    if rec.get("result") in ("committed", "dry-run", "skipped"):
        return 0
    return 3 if rec.get("result") == "indeterminate" else 1


def cmd_collect(args):
    from core import collector
    act = args.action
    if act == "serve":
        token = args.token or os.environ.get("MKT_COLLECT_TOKEN", "")
        return collector.serve(DATA, host=args.host, port=args.port, token=token)
    if act == "event":
        if not args.json:
            raise SystemExit("collect event 需要 --json '{\"subject\":…}'")
        try:
            rec = collector.ingest(DATA, json.loads(args.json),
                                   token=args.token,
                                   expected_token=os.environ.get("MKT_COLLECT_TOKEN", ""))
        except collector.CollectorError as exc:
            raise SystemExit(f"collect 拒收：{exc}")
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    if act == "import":
        if not (args.source and args.csv):
            raise SystemExit("collect import 需要 --source plausible|posthog --csv <文件>")
        if args.source == "plausible":
            res = collector.import_plausible(DATA, args.csv, campaign=args.campaign or "",
                                             dry_run=args.dry_run)
        else:
            from core.outcome_io import import_csv
            mapping = {}
            for pair in (args.event_map or "").split(","):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    mapping[k.strip()] = v.strip()
            res = import_csv(DATA, args.csv, campaign=args.campaign or "",
                             dry_run=args.dry_run, event_map=mapping)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 1 if res.get("errors") else 0
    return 1


def build_parser():
    p = argparse.ArgumentParser(prog="mkt", description="Growovo 营销工具集（写操作默认 live；显式 --dry-run 或 --preview 预演）")
    p.add_argument("--version", action="version", version="mkt %s" % _mkt_version())
    p.add_argument("--workspace", help="工作区目录（优先级：显式参数 > MKT_WORKSPACE > MKT_HOME > 用户数据目录）")
    sub = p.add_subparsers(dest="cmd", required=True)

    import types as _types
    from core.domains.interfaces import (
        mkt_parser_core, mkt_parser_grow, mkt_parser_ops, mkt_parser_work,
    )
    _ns = _types.SimpleNamespace(**globals())
    mkt_parser_core.register(sub, _ns)
    mkt_parser_work.register(sub, _ns)
    mkt_parser_grow.register(sub, _ns)
    mkt_parser_ops.register(sub, _ns)
    p_ws = sub.add_parser("workspace", help="查看工作区解析来源或预演/执行账本目录迁移")
    ws_sub = p_ws.add_subparsers(dest="ws_action", required=True)
    ws_sub.add_parser("info", help="输出最终 data 目录与来源")
    ws_mig = ws_sub.add_parser("migrate", help="迁移旧账本目录（默认 dry-run；--apply 经暂存校验后原子切换，可回滚）")
    ws_mig.add_argument("--from", dest="src", required=True)
    ws_mig.add_argument("--to", dest="dst", required=True)
    ws_mig.add_argument("--apply", action="store_true")
    p_ws.set_defaults(fn=cmd_workspace)

    p_pf = sub.add_parser("preflight-pack", help="单次只读预演预检（dry:true，不执行外部写操作）")
    p_pf.add_argument("--input", required=True, help="JSON 文件（含 channel、actions、可选 suppressed_ids/already_done_ids/wave_target/channel_paused）")
    p_pf.set_defaults(fn=cmd_preflight_pack)

    p_ss = sub.add_parser("strategy-search", help="情境策略候选检索（支持宿主改写扩展词与 --full-catalog 全目录回退）")
    p_ss.add_argument("query", nargs="?", default="", help="自然语言业务情境描述")
    p_ss.add_argument("--expand", action="append", default=[], help="宿主改写的扩展检索词（可重复）")
    p_ss.add_argument("--channel", action="append", default=[], help="可用渠道（可重复）")
    p_ss.add_argument("--limit", type=int, default=8)
    p_ss.add_argument("--full-catalog", action="store_true")
    p_ss.set_defaults(fn=cmd_strategy_search)
    return p


def cmd_preflight_pack(args):
    from core.domains.misc.preflight_pack import preflight_pack as _preflight_pack
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    res = _preflight_pack(
        channel=str(data.get("channel") or ""),
        actions=data.get("actions") or (),
        suppressed_ids=data.get("suppressed_ids") or (),
        already_done_ids=data.get("already_done_ids") or (),
        wave_target=int(data.get("wave_target") or 0),
        channel_paused=bool(data.get("channel_paused")),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_strategy_search(args):
    from core import strategy_intelligence, tactics
    from core.domains.misc import strategy_portfolio as _sp
    mechs = strategy_intelligence.mechanism_cards() if hasattr(strategy_intelligence, "mechanism_cards") else []
    known = {m["id"] for m in mechs}
    for m_id in sorted({t["mechanism"] for t in tactics.TACTICS.values()}):
        if m_id not in known:
            mechs.append({"id": m_id, "principle": m_id, "missing_inputs": [], "ask": "", "evidence_refs": []})
    ctx = {"channels": list(args.channel or ()), "risk_max": "white", "paid_allowed": False}
    res = _sp.search(
        args.query,
        ctx,
        mechs,
        expanded_queries=list(args.expand or ()),
        limit=args.limit,
        full_catalog=bool(args.full_catalog),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _mkt_version():
    try:
        from importlib.metadata import version

        return version("growovo")
    except Exception:
        return "1.20.4"


def cmd_workspace(args):
    from core import workspace as _ws

    if args.ws_action == "info":
        print(json.dumps(_ws.resolve_with_source(DATA), ensure_ascii=False, indent=1, default=str))
        return 0
    try:
        res = _ws.migrate_workspace(args.src, args.dst, apply=bool(args.apply))
    except ValueError as exc:
        print(json.dumps({"status": "error", "reason_code": "WORKSPACE_MIGRATE_REFUSED", "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def _extract_workspace(argv):
    """全局 --workspace（可放在任意位置，argparse 子命令里不重复声明）。"""
    out, ws = [], None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--workspace":
            if i + 1 >= len(argv):
                raise SystemExit("--workspace 需要目录路径")
            ws = argv[i + 1]
            i += 2
            continue
        if a.startswith("--workspace="):
            ws = a.split("=", 1)[1]
            i += 1
            continue
        out.append(a)
        i += 1
    return out, ws


def find_acceptance_home():
    """找到 `ovo-lab` 运行时的目录，找不到返回 None。

    以前这里是硬编码的相对层级 `BASE.parents[2] / "ovo-acceptance"`：只在
    主工作树恰好处于那个深度时成立。在 `git worktree` 或 `临时工作区/<agent>/`
    里跑时层级不同，`mkt case` 直接报"运行时未找到"——而资产库恰恰要求
    非主工作树的运行也能登记。改成从项目目录逐级向上找真正含
    `ovo_acceptance/casebook.py` 的那一层；`OVO_ACCEPTANCE_HOME` 仍然优先。

    目录名两个都认：族级仓库已从 `ovo-acceptance/` 改名为 `ovo-lab/`，但旧
    checkout、`git worktree` 和别人的本地副本可能还叫旧名。只认新名会让
    `mkt case` 在旧目录上装作"运行时不存在"。
    """
    override = os.environ.get("OVO_ACCEPTANCE_HOME")
    if override:
        return Path(override)
    for ancestor in [BASE] + list(BASE.parents):
        for name in ("ovo-lab", "ovo-acceptance"):
            candidate = ancestor / name
            if (candidate / "ovo_acceptance" / "casebook.py").is_file():
                return candidate
    return None


def main(argv=None):
    global DATA
    from core import workspace
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        from core import telemetry as _telemetry
        _telemetry.set_entrypoint("cli")
        _telemetry.emit("product.invoked", status="pending",
                        product_event="cli.command.started",
                        details={"phase": "cli",
                                 "intent": (argv[0] if argv else "help")})
    except Exception:
        pass
    if argv and argv[0] == "case":
        acceptance_home = find_acceptance_home()
        if acceptance_home is None or not acceptance_home.is_dir():
            print("OVO 案例运行时未找到，请设置 OVO_ACCEPTANCE_HOME", file=sys.stderr)
            return 2
        sys.path.insert(0, str(acceptance_home))
        from ovo_acceptance.casebook import main as case_main
        return int(case_main(argv[1:]))
    global _WORKSPACE_INFO
    argv, ws = _extract_workspace(argv)
    try:
        _WORKSPACE_INFO = workspace.resolve_with_source(ws, base=BASE)
        DATA = _WORKSPACE_INFO["path"]
    except workspace.WorkspaceConflictError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=1))
        return 2
    args = build_parser().parse_args(argv)
    if getattr(args, "action", None) in ("send", "publish", "reply", "message") \
            and args.cmd == "email" and not args.queue:
        raise SystemExit("email 写动作需要 --queue data/queues/<campaign>.json")
    if getattr(args, "action", None) == "add" and args.cmd == "contacts" and not args.json:
        raise SystemExit("contacts add 需要 --json '{\"name\":…, \"platforms\":{…}}'")
    if getattr(args, "action", None) in ("dnc", "mark") and args.cmd == "contacts" \
            and not args.contact_id:
        raise SystemExit(f"contacts {args.action} 需要 --contact-id")
    if getattr(args, "action", None) in ("audit", "inbox") and args.cmd == "github" \
            and not args.repo:
        raise SystemExit(f"github {args.action} 需要 --repo owner/repo")
    if getattr(args, "action", None) == "search" and args.cmd == "github" and not args.query:
        raise SystemExit("github search 需要 --query '关键词'")
    if getattr(args, "action", None) == "reply" and args.cmd == "github" \
            and not (args.repo and args.number and (args.text or args.text_file)):
        raise SystemExit("github reply 需要 --repo owner/repo --number N --text '…'（或 --text-file）")
    if getattr(args, "action", None) == "search" and args.cmd == "hn" and not args.query:
        raise SystemExit("hn search 需要 --query '关键词'")
    if getattr(args, "action", None) == "publish" and args.cmd == "hn" \
            and not (args.title and (args.url or args.text or args.text_file)):
        raise SystemExit("hn publish 需要 --title '…' 且 --url 与 --text/--text-file 二选一")
    if getattr(args, "action", None) == "reply" and args.cmd == "hn" \
            and not (args.item and (args.text or args.text_file)):
        raise SystemExit("hn reply 需要 --item <url|item:N> --text '…'（或 --text-file）")
    try:
        return args.fn(args) or 0
    except PermissionError as exc:
        print(json.dumps({
            "status": "error", "reason_code": "WORKSPACE_OR_PERMISSION_DENIED",
            "message": f"权限拒绝（未修改外部状态）：{exc}",
            "hint": "检查 --workspace 目录写权限；浏览器 profiles 不会被读取或修改。",
        }, ensure_ascii=False, indent=1))
        return 2
    except ValueError as exc:
        # 业务输入错误给结构化输出，不让用户面对 Python traceback。
        # 已带语义载荷的异常保留自己的 reason_code，不被通用兜底覆盖。
        payload = getattr(exc, "payload", None)
        if not isinstance(payload, dict):
            payload = {"status": "error", "reason_code": "INPUT_INVALID",
                       "message": str(exc)}
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return 2


if __name__ == "__main__":
    sys.exit(main())
