"""Grow experiment/change commands, extracted from grow_cli."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def handle(args, *, act, path, _open, GrowErrors):
    from core.domains.growth import grow_cli
    DATA = grow_cli.DATA
    _execution_go = grow_cli._execution_go
    _emit = grow_cli._emit

    if act == "experiment":
        from core import controlled_learning as cl
        sub = getattr(args, "experiment_action", "")
        if sub == "design":
            try:
                exp = cl.design_experiment(
                    DATA, exp_id=args.exp_id,
                    hypothesis=args.hypothesis, segment=args.segment,
                    mechanism=args.mechanism,
                    control_or_baseline=args.baseline,
                    primary_metric=args.metric, guardrail=args.guardrail,
                    window={"start": args.start, "end": args.end},
                    min_sample_declared=args.min_sample,
                    analysis_limitations=args.limitations,
                    stop_conditions=args.stop_conditions,
                    decision_rule=args.decision_rule, owner=args.owner,
                    randomized=args.randomized,
                    assignment_ref=args.assignment_ref,
                    dry_run=not args.apply)
            except cl.ControlledLearningError as exc:
                print(f"实验未创建：{exc}")
                return 2
            if args.json:
                print(json.dumps(exp, ensure_ascii=False, indent=1))
                return 0
            label = "已创建" if args.apply else "预演（未写入）"
            print(f"{label}：实验 {exp['exp_id']}｜预声明样本 "
                  f"{exp['min_sample_declared']}｜计划指纹 "
                  f"{str(exp['plan_sha256'])[:24]}…")
            print(f"下一步：mkt grow experiment approve {exp['exp_id']} "
                  "--by <谁> --apply（批准后才能 start）")
            if not args.apply:
                print("确认无误后加 --apply 落盘（默认只校验，不写文件）。")
            return 0
        if sub == "approve":
            try:
                record = cl.approve_experiment(
                    DATA, args.id, by=args.by, note=args.note,
                    dry_run=not args.apply)
            except cl.ControlledLearningError as exc:
                print(f"未批准：{exc}")
                return 2
            if args.json:
                print(json.dumps(record, ensure_ascii=False, indent=1))
                return 0
            approval = record.get("approval") or record
            print(("已批准" if args.apply else "预演（未写入）")
                  + f"：实验 {args.id} 由 {approval.get('by')} 批准，绑定计划指纹 "
                  f"{str(approval.get('plan_sha256'))[:24]}…")
            return 0
        if sub == "start":
            try:
                exp = cl.start_experiment(DATA, args.id, dry_run=not args.apply)
            except cl.ControlledLearningError as exc:
                print(f"未启动：{exc}")
                return 2
            if args.json:
                print(json.dumps(exp, ensure_ascii=False, indent=1))
                return 0
            print(("已启动" if args.apply else "预演（未写入）")
                  + f"：实验 {args.id} 状态 {exp.get('status')}")
            return 0
        if sub == "observe":
            try:
                result = cl.record_observation(
                    DATA, args.id, note=args.note, value=args.value,
                    evidence_ref=args.evidence_ref,
                    evidence_hash=args.evidence_hash,
                    approximated=args.approximated)
            except cl.ControlledLearningError as exc:
                print(f"未记录：{exc}")
                return 2
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=1))
                return 0
            if not result["recorded"]:
                print(f"未记录：同一份证据已记过（{result['reason']}），"
                      f"当前有效样本 {result['sample']} 条")
            else:
                print(f"已记录：有效样本 {result['sample']} 条"
                      f"｜分析口径 {result['analysis']['analysis_mode']}")
            return 0
        if sub == "analyze":
            try:
                analysis = cl.analyze_experiment(DATA, args.id)
            except cl.ControlledLearningError as exc:
                print(f"分析不了：{exc}")
                return 2
            if args.json:
                print(json.dumps(analysis, ensure_ascii=False, indent=1))
                return 0
            print(f"# 实验 {analysis['exp_id']}（{analysis['status']}）")
            print(f"- 口径：{analysis['analysis_mode']}"
                  f"｜有效样本 {analysis['sample']}/{analysis['min_sample_declared']}"
                  f"｜随机分组 {'是' if analysis['randomized'] else '否'}")
            print(f"- 结论：{analysis['wording']}")
            print(f"- 下一步：{analysis['next_action']}")
            for item in analysis.get("limitations") or []:
                print(f"- 限制：{item}")
            return 0
        if sub == "compare":
            channels = [c.strip() for c in (args.channels or "").split(",")
                        if c.strip()]
            window = ({"start": args.start, "end": args.end}
                      if (args.start or args.end) else None)
            try:
                comparison = cl.freeze_comparison(
                    DATA, args.id, product=args.product, channels=channels,
                    quota={"actions_per_week": args.quota_actions},
                    window=window, cost_basis=args.cost_basis,
                    dry_run=not args.apply)
            except cl.ControlledLearningError as exc:
                print(f"比较上下文未冻结：{exc}")
                return 2
            if args.json:
                print(json.dumps(comparison, ensure_ascii=False, indent=1))
                return 0
            print(("已冻结" if args.apply else "预演（未写入）")
                  + f"：三种替代 + 上下文指纹 "
                  f"{str(comparison['comparison_hash'])[:24]}…")
            for arm in comparison["arms"]:
                print(f"  - {arm['name']}：{arm['description']}")
            print("冻结后换时间窗/换渠道不能把结果说成有效。")
            return 0
        if sub == "metrics":
            window = ({"start": args.start, "end": args.end}
                      if (args.start or args.end) else None)
            metrics = cl.falsification_metrics(
                DATA, run_id=args.run or None, window=window)
            if args.json:
                print(json.dumps(metrics, ensure_ascii=False, indent=1))
            else:
                print(cl.render_falsification(metrics))
            return 0
        if sub == "list":
            experiments = cl.list_experiments(DATA)
            if args.json:
                print(json.dumps(experiments, ensure_ascii=False, indent=1))
                return 0
            if not experiments:
                print("还没有受控实验。先 mkt grow experiment design ...")
                return 0
            for exp in experiments:
                approval = exp.get("approval") or {}
                print(f"  {exp.get('exp_id')}｜{exp.get('status')}"
                      f"｜声明样本 {exp.get('min_sample_declared')}"
                      f"｜{'已批准 ' + str(approval.get('by')) if approval.get('by') else '未批准'}")
            return 0
        print("experiment 只支持 design/approve/start/observe/analyze/list")
        return 2

    if act == "change":
        from core import strategy_gate
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("change 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        sub = getattr(args, "change_action", "")
        if sub == "list":
            listing = run.list_changes()
            if args.json:
                print(json.dumps(listing, ensure_ascii=False, indent=1))
                return 0
            print(f"当前策略指纹：{listing['current_hash']}")
            if not listing["changes"]:
                print("还没有策略改动记录。")
                return 0
            for record in listing["changes"]:
                print(f"  {record.get('change_id')}｜{record.get('kind')}"
                      f"｜{record.get('param')}：{record.get('from')} → "
                      f"{record.get('to')}｜{record.get('on')}"
                      f"｜{str(record.get('before_hash'))[:16]}… → "
                      f"{str(record.get('after_hash'))[:16]}…")
            for record in listing["approvals"]:
                print(f"  批准 {str(record.get('change_sha256'))[:16]}…"
                      f"｜by {record.get('by')}｜{record.get('on')}")
            return 0
        if sub == "approve":
            try:
                record = run.approve_change(
                    DATA, args.change, by=args.by, on=args.on or None,
                    dry_run=not args.apply)
            except GrowErrors + (strategy_gate.StrategyGateError,) as exc:
                print(f"未批准：{exc}")
                return 2
            if args.json:
                print(json.dumps(record, ensure_ascii=False, indent=1))
                return 0
            print(("已记录批准" if args.apply else "预演（未写入）")
                  + f"：{str(record['change_sha256'])[:16]}… 由 "
                  f"{record['by']} 批准，绑定策略指纹 "
                  f"{str(record['before_hash'])[:16]}…")
            return 0
        if sub == "rollback":
            try:
                result = run.rollback_changes(
                    DATA, by=args.by, on=args.on or None,
                    change_id=args.change or "", dry_run=not args.apply)
            except GrowErrors + (strategy_gate.StrategyGateError,) as exc:
                print(f"未回滚：{exc}")
                return 2
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=1))
                return 0
            if not result.get("rolled_back"):
                print(f"没有回滚：{result.get('reason', '')}")
                return 0
            print(("已回滚" if args.apply else "预演（未写入）")
                  + f"：恢复策略指纹 {str(result['restored_hash'])[:16]}…"
                  "；已发出去的外部动作不回滚。")
            return 0
        print("change 只支持 list/approve/rollback")
        return 2

    if act in ("events", "layers", "journey", "qualify"):
        from core import outcome_layers

        def _window(ns):
            """--window-start/--window-end → 时间窗；都没给就是 None（不限）。"""
            start = getattr(ns, "window_start", "") or ""
            end = getattr(ns, "window_end", "") or ""
            return {"start": start, "end": end} if (start or end) else None

        if act == "events":
            sub = getattr(args, "events_action", "")
            if sub == "import":
                try:
                    result = outcome_layers.import_events(
                        DATA, args.from_file,
                        allowed_sources=args.allowed_source,
                        imported_by=args.by, window=_window(args),
                        dry_run=not args.apply,
                        trusted_verifiers=set(args.trusted_verifier or []))
                except outcome_layers.OutcomeLayerError as exc:
                    print(f"导入未执行：{exc}")
                    return 2
                if args.json:
                    print(json.dumps(result, ensure_ascii=False, indent=1))
                    return 0 if not result["errors"] else 1
                added = (result["created"] if args.apply
                         else result.get("would_create", 0))
                print(f"导入{'已写入' if args.apply else '预演（未写入）'}："
                      f"新增 {added} 条｜重复跳过 {result['skipped_duplicate']} 条"
                      f"｜错误 {len(result['errors'])} 条")
                for err in result["errors"]:
                    print(f"  第 {err['row']} 行 {err.get('event_id') or '-'}："
                          f"{err['reason']}（{err['detail']}）")
                for warning in result.get("warnings") or []:
                    print(f"  注意：{warning}")
                if result.get("partial"):
                    print("  注意：这是一次部分导入——被拒的行没有写入，其余已写入；"
                          "先修被拒行再补导。")
                if args.apply and result["created"]:
                    print("已写：outcomes/product_events.jsonl、三层凭证，"
                          "并把通过核验的业务事件投影进业务台账。")
                elif not args.apply and result["event_ids"]:
                    print("确认无误后加 --apply 落盘（默认只校验，不写任何文件）。")
                return 0 if not result["errors"] else 1
            if sub == "list":
                events = outcome_layers.read_product_events(
                    DATA, run_id=args.id or None)
                states = outcome_layers.qualification_states(DATA)
                if args.json:
                    print(json.dumps({"events": events,
                                      "qualifications": states},
                                     ensure_ascii=False, indent=1))
                    return 0
                if not events:
                    print("还没有导入过产品事件。先 `mkt grow events import "
                          "--from <file> --allowed-source <system> --by <谁>` 预演。")
                    return 0
                print(f"已导入产品事件 {len(events)} 条"
                      "（核验未通过的不计入；资格是另一条线，需人工改）：")
                for rec in events:
                    qualifies = states.get(rec.get("event_id"), True)
                    print(f"  {rec.get('event_id')}｜{rec.get('event_type')}"
                          f"｜{rec.get('subject_id')}｜{rec.get('occurred_at')}"
                          f"｜{rec.get('source_system')}"
                          f"｜核验 {rec.get('verification_state')}"
                          f"｜资格 {'计入' if qualifies else '人工判为不计入'}")
                print("资格变更留审计：mkt grow qualify <event_id> --no/--yes "
                      "--by <谁> --note <依据>")
                return 0
            if sub == "sync":
                result = outcome_layers.sync_action_receipts(
                    DATA, run_id=args.id or None, window=_window(args),
                    by=args.by or "local-ledger", dry_run=not args.apply)
                if args.json:
                    print(json.dumps(result, ensure_ascii=False, indent=1))
                    return 0
                if args.apply:
                    print(f"L1 回执已补齐 {result['written']} 张（扫描账本 "
                          f"{result['scanned']} 条）。")
                else:
                    print(f"预演：将补 {result['would_write']} 张 L1 回执"
                          f"（扫描账本 {result['scanned']} 条，未写入）。"
                          "加 --apply 落盘。")
                return 0
            print("events 只支持 import/list/sync")
            return 2

        if act == "layers":
            summary = outcome_layers.layer_summary(
                DATA, run_id=getattr(args, "id", "") or None,
                window=_window(args))
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, indent=1))
            else:
                print(outcome_layers.render_summary(summary))
            return 0

        if act == "journey":
            try:
                journey = outcome_layers.prospect_journey(
                    DATA, prospect_ref=args.ref,
                    run_id=getattr(args, "id", "") or None)
            except outcome_layers.OutcomeLayerError as exc:
                print(f"查不了：{exc}")
                return 2
            if args.json:
                print(json.dumps(journey, ensure_ascii=False, indent=1))
            else:
                print(outcome_layers.render_journey(journey))
            return 0

        if act == "qualify":
            if getattr(args, "list", False):
                wanted = str(getattr(args, "event", "") or args.event_id or "").strip()
                rows = [row for row in outcome_layers.read_qualifications(DATA)
                        if not wanted or str(row.get("event_id")) == wanted]
                latest = rows[-1] if rows else {}
                event = {}
                if wanted:
                    event = next((rec for rec in outcome_layers.read_product_events(DATA)
                                  if str(rec.get("event_id")) == wanted), {})
                payload = {"event_id": wanted or None,
                           "event": {k: event.get(k) for k in
                                     ("event_id", "event_type", "subject_id",
                                      "occurred_at", "source_system", "source_ref")
                                     if k in event} or None,
                           "qualifies": bool(latest.get("qualifies")),
                           "history": rows,
                           "count": len(rows),
                           "changes": rows,
                           "boundary": ("资格变更只追加审计，原事件不改；投影按最新资格"
                                        "过滤，台账行仍可审计")}
                if args.json:
                    print(json.dumps(payload, ensure_ascii=False, indent=1))
                else:
                    print(f"资格变更 {len(rows)} 条"
                          + (f"（事件 {wanted}）" if wanted else ""))
                    for row in rows:
                        verdict = "计入" if row.get("qualifies") else "不计入"
                        subject = row.get("subject_id") or "-"
                        kind = row.get("event_type") or "-"
                        print(f"- {row.get('ts')} {row.get('event_id')}"
                              f"（{kind}，主体 {subject}）→ {verdict}"
                              f" by {row.get('by')}：{row.get('note')}")
                return 0
            if bool(args.yes) == bool(args.no):
                print("二选一：--yes（计入）或 --no（不计入），不要两个都给或都不给")
                return 2
            try:
                record = outcome_layers.set_event_qualification(
                    DATA, args.event_id, qualifies=bool(args.yes),
                    by=args.by, note=args.note, dry_run=not args.apply)
            except outcome_layers.OutcomeLayerError as exc:
                print(f"资格未改：{exc}")
                return 2
            if args.json:
                print(json.dumps(record, ensure_ascii=False, indent=1))
                return 0
            verdict = "计入" if record["qualifies"] else "不计入"
            if args.apply:
                print(f"已记录资格变更：{record['event_id']} → {verdict}"
                      f"（原事件没改；审计 {record['ts']} by {record['by']}）。")
            else:
                print(f"预演：将把 {record['event_id']} 标为{verdict}"
                      "（原事件不改，只追加审计记录）。加 --apply 写入。")
            return 0

    return None
