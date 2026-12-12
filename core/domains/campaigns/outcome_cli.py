"""Outcome CLI commands: result cards, opportunities, signals and value artifacts."""
from __future__ import annotations

import json
from pathlib import Path


def cmd_result(args, *, data_dir, ledger):
    from core import result
    from core.followups import Followups
    from core.intent import IntentCampaign
    from core.scope import scope_from_args, filter_rows, ScopedFollowups
    scope = scope_from_args(args)
    entries = filter_rows(ledger().all() if hasattr(ledger(), "all") else [], scope)
    fu = ScopedFollowups(Followups(data_dir / "followups.jsonl"), scope)
    ic = None
    if getattr(args, "intent", ""):
        pth = data_dir / "intent" / f"{args.intent}.json"
        if pth.exists():
            ic = IntentCampaign(pth)
    isum = ic.summary() if ic else None
    events = []
    ev = data_dir / "outcomes" / "events.jsonl"
    if ev.exists():
        events = [json.loads(x) for x in ev.read_text(encoding="utf-8").splitlines() if x.strip()]
    events = filter_rows(events, scope)
    crit = json.loads(args.criteria) if getattr(args, "criteria", "") else []
    value_events = [x.strip() for x in str(getattr(args, "value_events", "") or "").split(",") if x.strip()]
    from core.task_outcome import read_records
    task_records = result.scoped_task_outcomes(read_records(data_dir), scope)
    r = result.collect(ledger_entries=entries, followups=fu, intent_summary=isum,
                       outcome_events=events, criteria=crit, scope=scope,
                       value_events=value_events or None,
                       task_outcome_records=task_records)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        print(result.render(r))
    return 0


def _journey_summary(payload):
    from core.narrative import table
    lines = ["# 用户旅程诊断", ""]
    if payload.get("status") in ("no_data", "insufficient_data"):
        lines.append("当前范围没有足够的已确认事件，不把历史对象当成本轮进展。")
    rows = [[x["label"], x["subjects"], x["events"]] for x in payload.get("funnel", [])]
    lines.append(table(["阶段", "确认人数", "记录数"], rows))
    rec = payload.get("priority_recommendation") or {}
    if rec:
        lines.extend(["", f"下一步：{rec.get('label', '')}——{rec.get('reason', '')}"])
    if payload.get("acquisition", {}).get("should_pause"):
        lines.append("存在未解除的产品阻断，先修产品并暂停新增获客。")
    return "\n".join(lines)


def cmd_opportunity(args, *, load_facts):
    from core import opportunity
    facts = load_facts(args.facts)
    signals = json.loads(Path(args.signals).read_text(encoding="utf-8"))
    payload = opportunity.discover(facts, signals)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0
    from core.narrative import table
    lines = ["# 需求机会候选", ""]
    rows = []
    for c in payload.get("candidates", []):
        action = c.get("next_action") or {}
        rows.append([c.get("need", "")[:36], c.get("demand_match", {}).get("status", ""),
                     action.get("label") or action.get("code", ""),
                     (c.get("explanation") or [""])[0]])
    if not rows:
        lines.append("没有形成候选；继续采集或补产品事实，不编造机会。")
    else:
        lines.append(table(["需求", "匹配", "下一动作", "判断依据"], rows))
        lines.append("")
        lines.append("> 匹配分只表示产品事实匹配，不证明需求强度、购买意愿或收入。")
    print("\n".join(lines))
    return 0


def cmd_signal_interpretation(args):
    from core import signal_interpretation
    candidates = json.loads(Path(args.candidates).read_text(encoding="utf-8"))
    payload = signal_interpretation.interpret_many(candidates)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        summary = payload["summary"]
        print("Signal Interpretation（只读）："
              f"qualified={summary['qualified']} needs_review={summary['needs_review']} "
              f"rejected={summary['rejected']} duplicates={summary['duplicates']}")
        for row in payload["candidates"]:
            print(f"- {row['id']}: {row['status']}；commercial={row['commercial_intent']['status']}；"
                  + ("；".join(row["issues"]) if row["issues"] else "结构与证据字段齐全，仍需现实验证"))
    return 0


def cmd_value_chain(args):
    from core import value_delivery
    spec = json.loads(Path(args.file).read_text(encoding="utf-8"))
    payload = value_delivery.run_chain(spec)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        print(f"价值交付链：state={payload['state']} complete={payload['complete']}")
        reproduction = payload.get("reproduction") or {}
        if reproduction:
            print(f"复现：verified={reproduction['verified']} exit_code={reproduction['exit_code']} "
                  f"source_ref={reproduction['source_ref']}")
        for error in payload.get("errors") or []:
            print(f"- {error}")
    return 0 if payload["complete"] else 2


def cmd_artifact(args):
    from core import value_artifact
    artifact = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if args.action == "lint":
        errors = value_artifact.lint(artifact)
        if errors:
            print("\n".join(errors))
            return 2
        print("价值资产校验通过。")
        return 0
    print(value_artifact.render(artifact))
    return 0
