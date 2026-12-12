"""Grow reply/goal-exit commands, split from the mkt CLI facade."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def cmd_grow_reply(args):
    from core.domains.growth import grow_cli

    """回复导入、人工改判、DNC 登记与统一队列：只登记本地状态，不发送。"""
    from core import reply_case
    act = args.reply_action
    boundary = "边界：只登记本地回复与抑制，不连接邮箱、不自动回复、不自动预约。"

    if act == "import":
        try:
            result = reply_case.import_replies(
                grow_cli.DATA, Path(args.file).expanduser(),
                account_id=args.account,
                channel=args.channel,
                imported_by=args.by,
                authorization_ref=args.authorization,
                run_id=args.run or "",
                ignore_unmapped=bool(args.ignore_unmapped),
                auto_dnc_structured=bool(args.auto_dnc_structured),
                dry_run=bool(args.dry_run),
            )
        except reply_case.ReplyError as exc:
            print("导入失败：%s" % exc, file=sys.stderr)
            return 2
        except OSError as exc:
            print("读不了导入文件：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1,
                             sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0 if not result.get("errors") else 2
        verb = "预演" if result.get("dry_run") else "导入"
        print("%s完成：批次 %s" % (verb, result.get("batch")))
        print("  新建 %s 条，重复 %s 条，冲突 %s 条"
              % (result.get("would_create") if result.get("dry_run")
                 else result.get("created"),
                 result.get("skipped_duplicate"), result.get("conflicts")))
        _relink_count = (result.get("would_relink")
                         if result.get("dry_run") else result.get("relinked"))
        if _relink_count:
            print("  补关联 %s 条（未关联 → linked）" % _relink_count)
        if result.get("auto_dnc") or result.get("auto_dnc_failed"):
            print("  结构化退订登记 DNC：成功 %s 条，失败 %s 条"
                  % (result.get("auto_dnc"), result.get("auto_dnc_failed")))
        if result.get("unknown_columns"):
            print("  ⚠ 未映射列已忽略：%s"
                  % "、".join(result.get("unknown_columns") or []))
        for warning in result.get("warnings") or []:
            print("  ⚠ %s" % warning)
        for err in result.get("errors") or []:
            print("  ✗ %s" % err, file=sys.stderr)
        print("  统一队列：%s" % result.get("queue_path"))
        print(boundary)
        return 0 if not result.get("errors") else 2

    if act == "link":
        try:
            case = reply_case.link_reply(
                grow_cli.DATA, args.reply_case_id, run_id=args.run,
                action_ref=args.action_ref or "", operator=args.by,
                authorization_ref=args.authorization)
        except reply_case.ReplyError as exc:
            print("补关联失败：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(case, ensure_ascii=False, indent=1,
                             sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        if case.get("already_linked"):
            print("案例已关联 %s，无需重复补登。" % case.get("run_id"))
        else:
            print("已补关联：%s → run %s"
                  % (case.get("reply_case_id"), case.get("run_id")))
            print("  关联动作：%s" % (case.get("action_ref") or "—"))
            print("  链接状态：%s" % case.get("link_state"))
            print("  下一动作：%s（%s）"
                  % (case.get("next_required_action"),
                     case.get("next_actor")))
        print(boundary)
        return 0

    if act == "review":
        try:
            case = reply_case.review_reply(
                grow_cli.DATA, args.reply_case_id, reviewer=args.by,
                label=args.label, note=args.note or "")
        except reply_case.ReplyError as exc:
            print("改判失败：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(case, ensure_ascii=False, indent=1,
                             sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        print("已记录人工改判：%s" % case.get("reply_case_id"))
        print("  候选 %s → 人判 %s（%s）"
              % (case.get("classification_candidate"),
                 case.get("human_label"), case.get("review_state")))
        print("  DNC：%s" % case.get("dnc_state"))
        print("  下一动作：%s（%s）"
              % (case.get("next_required_action"), case.get("next_actor")))
        print(boundary)
        return 0

    if act == "dnc":
        try:
            result = reply_case.confirm_dnc(
                grow_cli.DATA, args.reply_case_id, operator=args.by,
                reason=args.reason or "")
        except reply_case.ReplyError as exc:
            print("DNC 登记失败：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1,
                             sort_keys=True))
            if not result.get("ok") and result.get("paused_path"):
                print("发送已暂停：%s" % result.get("paused_path"),
                      file=sys.stderr)
            print(boundary, file=sys.stderr)
            return 0 if result.get("ok") else 1
        if result.get("ok"):
            print("已确认 DNC：%s" % result.get("target"))
            print("  抑制引用：%s" % result.get("dnc_ref"))
            print("  后续新队列会被发送门禁抑制；本命令不提供解除")
        else:
            print("DNC 未能写入：%s" % (result.get("error") or "未知原因"),
                  file=sys.stderr)
            if result.get("paused_path"):
                print("  发送已暂停：%s" % result.get("paused_path"),
                      file=sys.stderr)
        for warning in result.get("warnings") or []:
            print("  ⚠ %s" % warning)
        print(boundary)
        return 0 if result.get("ok") else 1

    if act == "list":
        try:
            cases = reply_case.list_cases(
                grow_cli.DATA, run_id=args.run or "", state=args.state or "",
                limit=args.limit or 0)
        except reply_case.ReplyError as exc:
            print("读取回复队列失败：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({"schema": reply_case.QUEUE_SCHEMA,
                              "count": len(cases), "cases": cases},
                             ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        if not cases:
            print("没有符合条件的回复案例。")
            print(boundary)
            return 0
        print("%-21s %-19s %-7s %-24s %-14s %-14s %-10s %s" % (
            "ID", "收到时间", "渠道", "目标", "候选", "审核", "DNC",
            "下一动作"))
        for c in cases:
            target = c.get("target") or "—"
            if len(target) > 24:
                target = target[:23] + "…"
            print("%-21s %-19s %-7s %-24s %-14s %-14s %-10s %s" % (
                c.get("reply_case_id"), (c.get("received_at") or "")[:19],
                c.get("channel"), target,
                c.get("classification_candidate"),
                c.get("review_state"), c.get("dnc_state"),
                c.get("next_required_action") or "—"))
        print("\n共 %d 条。" % len(cases))
        print(boundary)
        return 0

    if act == "show":
        try:
            case = reply_case.get_case(grow_cli.DATA, args.reply_case_id)
            history = reply_case.case_history(grow_cli.DATA, args.reply_case_id)
        except reply_case.ReplyError as exc:
            print("读取回复案例失败：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({"case": case, "history": history},
                             ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        fields = [
            ("案例", "reply_case_id"), ("来源", "source_ref"),
            ("来源哈希", "source_hash"), ("账号", "account_id"),
            ("渠道", "channel"), ("目标", "target"),
            ("关联 run", "run_id"), ("关联动作", "action_ref"),
            ("链接状态", "link_state"), ("收到时间", "received_at"),
            ("导入时间", "imported_at"), ("候选", "classification_candidate"),
            ("置信度", "confidence"), ("审核状态", "review_state"),
            ("审核人", "reviewer"), ("人判", "human_label"),
            ("DNC", "dnc_state"), ("DNC 引用", "dnc_ref"),
            ("下一执行人", "next_actor"), ("下一动作", "next_required_action"),
        ]
        for label, key in fields:
            value = case.get(key)
            if value in (None, ""):
                value = "—"
            print("%s：%s" % (label, value))
        print("原文哈希：%s" % (case.get("raw_text_hash") or "—"))
        print("版本历史：%d 条" % len(history))
        for row in history:
            print("  v%s %s %s → %s / DNC %s"
                  % (row.get("version"), row.get("imported_at") or "",
                     row.get("review_state"), row.get("human_label") or "—",
                     row.get("dnc_state")))
        print(boundary)
        return 0

    print("未知的 reply 子命令：%s" % act, file=sys.stderr)
    return 2

def cmd_grow_goal_exit(args):
    from core.domains.growth import grow_cli

    """目标退出与个体旅程（G-NEXT-2）：契约、评估、停止记录，全部本地。"""
    from core import goal_exit
    act = args.goal_exit_action
    boundary = ("边界：只登记目标契约与本地判定；不发送、不解除 DNC、"
                "不把先后发生写成因果，不自动回写 canonical。")

    def _exit_events(raw_list):
        """--exit kind=source_ref[::subject_ref] → 退出声明；无绑定不归到个人。"""
        rows = []
        for raw in raw_list or []:
            text = str(raw or "").strip()
            kind, sep, rest = text.partition("=")
            if not sep or not kind.strip() or not rest.strip():
                raise goal_exit.GoalExitError(
                    "--exit 需要 kind=source_ref[::subject_ref]，得到 %r" % raw)
            source_ref, _, subject = rest.partition("::")
            rows.append({"kind": kind.strip(),
                         "source_ref": source_ref.strip(),
                         "subject_ref": subject.strip()})
        return rows

    if act == "contract":
        try:
            contract = goal_exit.build_contract(
                run_id=args.run,
                goal_event={"event_type": args.goal_type,
                            "target": args.target,
                            "metric": args.metric or "",
                            "label": args.label or "",
                            "qualifier": ({"verification_state":
                                           args.verify_state}
                                          if args.verify_state else {})},
                observation_window={"start": args.window_start,
                                    "end": args.window_end},
                exit_events=_exit_events(args.exit),
                attribution_window={"days": args.attr_days},
                created_by=args.by or "",
                note=args.note or "")
            written = goal_exit.write_contract(
                grow_cli.DATA, contract, dry_run=not args.apply)
        except goal_exit.GoalExitError as exc:
            print("目标契约未登记：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({"contract": contract, "write": written},
                             ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        print("%s完成：%s（%s）"
              % ("预演" if not args.apply else "登记",
                 contract.get("contract_id"), written.get("status")))
        goal = contract.get("goal") or {}
        window = contract.get("observation_window") or {}
        print("  目标：%s ≥ %s（%s）"
              % (goal.get("event_type"), goal.get("target"),
                 goal.get("metric")))
        print("  观察窗口：%s → %s；归因窗口 %s 天"
              % (window.get("start"), window.get("end"),
                 (contract.get("attribution_window") or {}).get("days")))
        if contract.get("exit_events"):
            print("  运行级退出声明：%s 条（未绑定对象的只作声明，不归到个人）"
                  % len(contract.get("exit_events") or []))
        if written.get("status") == "would_write":
            print("  加 --apply 才写入：%s" % written.get("path"))
        print(boundary)
        return 0

    if act == "evaluate":
        try:
            contract = goal_exit.get_contract(grow_cli.DATA, args.contract)
            projection = goal_exit.evaluate(
                grow_cli.DATA, contract, subject_ref=args.subject,
                now=args.now or None)
            written = goal_exit.write_projection(
                grow_cli.DATA, projection, dry_run=not args.apply)
            stopped = goal_exit.write_stop(
                grow_cli.DATA, projection, dry_run=not args.apply)
        except goal_exit.GoalExitError as exc:
            print("评估未执行：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({"projection": projection, "write": written,
                              "stop": stopped},
                             ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        print(goal_exit.render_text(projection))
        print("")
        print("投影：%s（%s，revision %s）"
              % (projection.get("projection_id"), written.get("status"),
                 written.get("revision")))
        if stopped.get("status") != "skipped":
            print("停止记录：%s（%s）"
                  % (stopped.get("stop_id") or "—", stopped.get("status")))
        if written.get("status") == "would_write":
            print("加 --apply 才写入：%s" % written.get("path"))
        print(boundary)
        return 0

    if act == "list":
        try:
            contracts = goal_exit.load_contracts(grow_cli.DATA)
        except goal_exit.GoalExitError as exc:
            print("读取目标契约失败：%s" % exc, file=sys.stderr)
            return 2
        rows = sorted(contracts.values(),
                      key=lambda c: (str(c.get("created_at") or ""),
                                     str(c.get("contract_id") or "")))
        if args.run:
            rows = [c for c in rows
                    if str(c.get("run_id") or "") == args.run]
        if args.json:
            print(json.dumps({"count": len(rows), "contracts": rows},
                             ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        if not rows:
            print("没有已登记的目标契约。")
            print(boundary)
            return 0
        print("%-23s %-22s %-10s %-6s %-21s %-21s %s" % (
            "契约", "run", "目标", "目标数", "观察开始", "观察结束",
            "退出声明"))
        for c in rows:
            goal = c.get("goal") or {}
            window = c.get("observation_window") or {}
            print("%-23s %-22s %-10s %-6s %-21s %-21s %s" % (
                c.get("contract_id"), c.get("run_id"),
                goal.get("event_type"), goal.get("target"),
                window.get("start"), window.get("end"),
                len(c.get("exit_events") or [])))
        print("\n共 %d 个契约。" % len(rows))
        print(boundary)
        return 0

    if act == "show":
        try:
            contract = goal_exit.get_contract(grow_cli.DATA, args.contract)
            block = goal_exit.run_projection(
                grow_cli.DATA, str(contract.get("run_id") or ""))
        except goal_exit.GoalExitError as exc:
            print("读取目标契约失败：%s" % exc, file=sys.stderr)
            return 2
        rows = [p for p in block.get("projections") or []
                if p.get("contract_id") == args.contract]
        if args.json:
            print(json.dumps({"contract": contract, "projections": rows},
                             ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        goal = contract.get("goal") or {}
        window = contract.get("observation_window") or {}
        print("契约：%s（run %s）"
              % (contract.get("contract_id"), contract.get("run_id")))
        print("  目标：%s ≥ %s（%s）"
              % (goal.get("event_type"), goal.get("target"),
                 goal.get("metric")))
        print("  观察窗口：%s → %s"
              % (window.get("start"), window.get("end")))
        print("  指纹：%s" % contract.get("fingerprint"))
        print("  登记人：%s" % (contract.get("created_by") or "—"))
        for rec in contract.get("exit_events") or []:
            print("  退出声明：%s 来源 %s 对象 %s"
                  % (rec.get("kind"), rec.get("source_ref"),
                     rec.get("subject_ref") or "—（运行级）"))
        if not rows:
            print("还没有对象投影：用 mkt grow goal-exit evaluate 评估")
        for p in rows:
            print("  %s %s：%s/%s（%s，revision %s）"
                  % (p.get("projection_id"), p.get("subject"),
                     p.get("observed"), p.get("target"), p.get("state"),
                     p.get("revision")))
        print(boundary)
        return 0

    if act == "view":
        block = goal_exit.run_projection(
            grow_cli.DATA, args.run, limit=args.limit or 20)
        if args.json:
            print(json.dumps(block, ensure_ascii=False, indent=1,
                             sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0 if block.get("state") != "unreadable" else 2
        if block.get("state") == "unreadable":
            print("旅程存储读不了：%s" % block.get("error"), file=sys.stderr)
            return 2
        print("旅程视图：run %s（%s）"
              % (block.get("run_id"), block.get("state")))
        print("  契约 %s 个，投影 %s 个，停止记录 %s 条，冲突 %s 条，孤立投影 %s 条"
              % (len(block.get("contracts") or []),
                 len(block.get("projections") or []),
                 block.get("stop_count"), block.get("conflict_count"),
                 block.get("orphan_projections")))
        counts = block.get("counts") or {}
        if counts:
            print("  状态计数：%s"
                  % "，".join("%s %s" % (k, counts[k]) for k in sorted(counts)))
        for p in block.get("projections") or []:
            print("  %s %s：%s/%s（%s，revision %s）"
                  % (p.get("projection_id"), p.get("subject"),
                     p.get("observed"), p.get("target"), p.get("state"),
                     p.get("revision")))
        for row in block.get("unresolved") or []:
            print("  未决：%s %s — %s"
                  % (row.get("contract_id"), row.get("subject"),
                     row.get("reason")))
        for row in block.get("stale") or []:
            print("  过期未评估：%s（窗口止于 %s）"
                  % (row.get("contract_id"), row.get("window_end")))
        if block.get("note"):
            print("  %s" % block.get("note"))
        print(boundary)
        return 0

    print("未知的 goal-exit 子命令：%s" % act, file=sys.stderr)
    return 2
