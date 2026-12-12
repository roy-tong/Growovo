"""Grow signal/preview/handoff/serve commands, split from the mkt CLI facade."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def cmd_grow_signal(args):
    from core.domains.growth import grow_cli

    """信号证据包（G-NEXT-3）：登记、撤销与只读视图；写入默认预演。"""
    from core import signal_envelope
    act = args.signal_action
    boundary = ("边界：信号只证明对应来源在对应时间出现过该内容，不证明身份、"
                "意图或购买倾向；撤销不删除历史、不改账本；不发送、不自动回写 canonical。")

    def _view():
        return signal_envelope.signal_view(
            grow_cli.DATA, run_id=getattr(args, "run", "") or "")

    def _show_row(row, text):
        if args.json:
            print(json.dumps(row, ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
        else:
            print(text)
            print(boundary)
        return 0

    if act == "add":
        raw_text = args.raw_text or ""
        if args.raw_file:
            try:
                raw_text = Path(args.raw_file).read_text(encoding="utf-8")
            except OSError as exc:
                print("信号未登记：读取 --raw-file 失败：%s" % exc,
                      file=sys.stderr)
                return 2
        try:
            envelope = signal_envelope.build_signal(
                source_family=args.source_family,
                source_ref=args.source_ref,
                observed_at=args.observed_at or "",
                raw_text=raw_text,
                raw_hash=args.raw_hash or "",
                subject_ref=args.subject or "",
                identity_basis=args.identity_basis or "",
                allowed_use=args.use or None,
                consent_ref=args.consent or "",
                content_claim_refs=args.claim or [],
                max_age_days=args.max_age_days,
                run_id=args.run or "",
                note=args.note or "")
            written = signal_envelope.write_signal(
                grow_cli.DATA, envelope, dry_run=not args.apply)
        except signal_envelope.SignalError as exc:
            print("信号未登记：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({"signal": envelope, "write": written},
                             ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        print("%s完成：%s（%s）"
              % ("预演" if not args.apply else "登记",
                 envelope.get("signal_id"), written.get("status")))
        print(signal_envelope.render_signal_text(envelope))
        if written.get("status") == "would_write":
            print("  加 --apply 才写入：%s" % written.get("path"))
        print(boundary)
        return 0

    if act == "list":
        try:
            view = _view()
        except signal_envelope.SignalError as exc:
            print("信号读取失败：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(view, ensure_ascii=False, indent=1,
                             sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        if not view["signals"]:
            print("还没有登记信号。")
            print(boundary)
            return 0
        counts = view["counts"]
        print("信号 %d 条（可用 %d / 过期 %d / 撤销 %d / 不完整 %d / 身份未决 %d）"
              % (counts["total"], counts["usable"], counts["stale"],
                 counts["revoked"], counts["incomplete"],
                 counts["unresolved_identity"]))
        for row in view["signals"]:
            print("  %s  %s/%s  观察 %s  %s  个性化=%s"
                  % (row.get("signal_id"), row.get("source_family"),
                     row.get("source_ref"), row.get("observed_at") or "UNKNOWN",
                     row.get("state"),
                     "允许" if (row.get("permission") or {}).get(
                         "personalization", {}).get("allowed") else "拒绝"))
        if view.get("gaps"):
            print("  证据缺口：%d 条（详见 --json）" % len(view["gaps"]))
        print(boundary)
        return 0

    if act == "show":
        try:
            view = _view()
        except signal_envelope.SignalError as exc:
            print("信号读取失败：%s" % exc, file=sys.stderr)
            return 2
        target = next((row for row in view["signals"]
                       if row.get("signal_id") == args.signal), None)
        if target is None:
            print("没有这个信号：%s" % args.signal, file=sys.stderr)
            return 2
        return _show_row(target, signal_envelope.render_signal_text(target))

    if act == "revoke":
        try:
            result = signal_envelope.revoke_source(
                grow_cli.DATA, source_family=args.source_family,
                source_ref=args.source_ref, by=args.by or "",
                reason=args.reason or "", dry_run=not args.apply)
        except signal_envelope.SignalError as exc:
            print("撤销未登记：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1,
                             sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        print("%s完成：%s/%s（%s）"
              % ("预演" if not args.apply else "撤销",
                 args.source_family, args.source_ref, result.get("status")))
        if result.get("status") == "would_revoke":
            print("  加 --apply 才写入：%s" % result.get("path"))
        print(boundary)
        return 0

    print("未知的 signal 子命令：%s" % act, file=sys.stderr)
    return 2

def cmd_grow_preview(args):
    from core.domains.growth import grow_cli

    """变更预演（G-NEXT-3）：只读快照与 stale 检查；不批准、不执行。"""
    from core import signal_envelope
    act = args.preview_action
    boundary = ("边界：预演只读，不批准、不写队列、不执行、不产生外部效果；"
                "stale/过期必须重新生成；外部效果未知先走 mkt ledger resolve。")

    if act == "create":
        try:
            preview = signal_envelope.build_preview(
                grow_cli.DATA, plan_id=args.plan, changes=args.change or [],
                permission_required=args.permission or None,
                approval_ref=args.approval_ref or "",
                expires_at=args.expires_at or "",
                run_id=args.run or "", created_by=args.by or "",
                note=args.note or "")
            written = signal_envelope.write_preview(
                grow_cli.DATA, preview, dry_run=not args.apply)
        except signal_envelope.SignalError as exc:
            print("预演未登记：%s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({"preview": preview, "write": written},
                             ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        print("%s完成：%s（%s）"
              % ("预演" if not args.apply else "登记",
                 preview.get("preview_id"), written.get("status")))
        print(signal_envelope.render_preview_text(preview))
        if written.get("status") == "would_write":
            print("  加 --apply 才写入：%s" % written.get("path"))
        print(boundary)
        return 0

    if act == "show":
        try:
            preview = signal_envelope.get_preview(grow_cli.DATA, args.preview)
        except signal_envelope.SignalError as exc:
            print("预演读取失败：%s" % exc, file=sys.stderr)
            return 2
        if preview is None:
            print("没有这个预演：%s" % args.preview, file=sys.stderr)
            return 2
        check = signal_envelope.check_preview(
            grow_cli.DATA, preview, account=args.account or None,
            workspace=args.workspace or None)
        if args.json:
            print(json.dumps({"preview": preview, "check": check},
                             ensure_ascii=False, indent=1, sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        print(signal_envelope.render_preview_text(preview, check))
        print(boundary)
        return 0

    if act == "check":
        try:
            preview = signal_envelope.get_preview(grow_cli.DATA, args.preview)
        except signal_envelope.SignalError as exc:
            print("预演读取失败：%s" % exc, file=sys.stderr)
            return 2
        if preview is None:
            print("没有这个预演：%s" % args.preview, file=sys.stderr)
            return 2
        check = signal_envelope.check_preview(
            grow_cli.DATA, preview, account=args.account or None,
            workspace=args.workspace or None)
        if args.json:
            print(json.dumps(check, ensure_ascii=False, indent=1,
                             sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        print("预演 %s：%s" % (preview.get("preview_id"), check.get("state")))
        for reason in check.get("reasons") or []:
            print("  - %s" % reason)
        print("  审批：%s（valid=%s）%s"
              % (check.get("approval_state"), check.get("approval_valid"),
                 check.get("approval_reason") or ""))
        for incident in check.get("incidents") or []:
            print("  事故：%s → %s"
                  % (incident.get("ref"), incident.get("next_command")))
        print(boundary)
        return 0

    if act == "list":
        try:
            view = signal_envelope.signal_view(grow_cli.DATA, run_id=args.run or "")
        except signal_envelope.SignalError as exc:
            print("预演读取失败：%s" % exc, file=sys.stderr)
            return 2
        block = {"schema": view["schema"], "run_id": view["run_id"],
                 "previews": view["previews"],
                 "preview_stale": view["preview_stale"],
                 "delete_items": view["delete_items"],
                 "incidents": view["incidents"],
                 "injection_note": view["injection_note"]}
        if args.json:
            print(json.dumps(block, ensure_ascii=False, indent=1,
                             sort_keys=True))
            print(boundary, file=sys.stderr)
            return 0
        if not block["previews"]:
            print("还没有变更预演。")
            print(boundary)
            return 0
        print("变更预演 %d 条（删除项 %d）"
              % (len(block["previews"]), len(block["delete_items"])))
        for row in block["previews"]:
            check = row.get("check") or {}
            print("  %s  plan=%s  %s  dry_run=%s  external_effect=%s"
                  % (row.get("preview_id"), row.get("plan_id"),
                     check.get("state"), row.get("dry_run"),
                     row.get("external_effect")))
            for item in row.get("changes") or []:
                if item.get("op") == "remove":
                    print("    删除：%s / %s  %s"
                          % (item.get("kind"), item.get("ref"),
                             item.get("summary") or ""))
        if block["preview_stale"]:
            print("  需重新生成：%s"
                  % "、".join(row.get("preview_id")
                              for row in block["preview_stale"]))
        print(boundary)
        return 0

    print("未知的 preview 子命令：%s" % act, file=sys.stderr)
    return 2

def cmd_grow_handoff(args):
    from core.domains.growth import grow_cli

    """Agent 主入口的伴随 GUI 交接：只读摘要、handoff 生命周期与回链。"""
    from core import agent_bridge
    act = args.handoff_action
    boundary = agent_bridge.BOUNDARY

    def _emit(payload):
        print(json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True))
        print(boundary, file=sys.stderr)
        return 0

    try:
        if act == "locate":
            summary = agent_bridge.risk_summary(
                grow_cli.DATA, run_id=args.run or "", limit=args.limit,
                host=args.host or "", companion_url=args.companion_url or "")
            if args.json:
                return _emit(summary)
            print(agent_bridge.render_summary(summary))
            print(boundary)
            return 0
        if act == "create":
            handoff = agent_bridge.create_handoff(
                grow_cli.DATA, object_type=args.object_type, object_id=args.object_id,
                entry_route=args.entry_route or "",
                focus_ref=args.focus_ref or "",
                requested_action=args.requested_action or "",
                allowed_actions=args.allowed_action or None,
                host=args.host or "", companion_url=args.companion_url or "",
                ttl_seconds=args.ttl, by=args.by or "agent")
            if args.json:
                return _emit(handoff)
            print(agent_bridge.render_handoff(handoff))
            print(boundary)
            return 0
        if act == "show":
            handoff = agent_bridge.get_handoff(grow_cli.DATA, args.handoff_ref)
            if args.json:
                return _emit(handoff)
            print(agent_bridge.render_handoff(handoff))
            print(boundary)
            return 0
        if act == "list":
            rows = agent_bridge.list_handoffs(grow_cli.DATA)
            if args.json:
                return _emit(rows)
            if not rows:
                print("没有 handoff。")
            for row in rows:
                print(agent_bridge.render_handoff(row))
                print("")
            print(boundary)
            return 0
        if act == "revoke":
            handoff = agent_bridge.revoke_handoff(
                grow_cli.DATA, args.handoff_ref, by=args.by, reason=args.reason or "")
            if args.json:
                return _emit(handoff)
            print(agent_bridge.render_handoff(handoff))
            print(boundary)
            return 0
        if act == "resolve":
            resolution = agent_bridge.resolve_handoff(grow_cli.DATA, args.handoff_ref)
            if args.json:
                return _emit(resolution)
            print(agent_bridge.render_resolution(resolution))
            print(boundary)
            return 0
    except agent_bridge.BridgeError as exc:
        print("handoff 未完成（%s）：%s" % (exc.code, exc.message),
              file=sys.stderr)
        if args.json:
            print(json.dumps({"ok": False,
                              "error": {"code": exc.code,
                                        "message": exc.message}},
                             ensure_ascii=False))
        return 2
    print("未知的 handoff 子命令：%s" % act, file=sys.stderr)
    return 2

def cmd_grow_serve(args):
    from core.domains.growth import grow_cli

    """启动本机伴随 GUI：只读投影＋受控写，只监听 127.0.0.1。"""
    from core import gui_server
    if args.dry_run:
        if args.json:
            print(json.dumps({"schema": "growovo.gui-routes/1",
                              "routes": gui_server.routes_table(),
                              "boundary": gui_server.BOUNDARY},
                             ensure_ascii=False, indent=1, sort_keys=True))
        else:
            print(gui_server.render_routes_text())
        return 0
    if not grow_cli.DATA.exists():
        print("数据目录不存在：%s" % grow_cli.DATA, file=sys.stderr)
        return 2
    try:
        return gui_server.serve(grow_cli.DATA, port=args.port,
                                open_browser=not args.no_open)
    except gui_server.GuiError as exc:
        print("GUI 未启动（%s）：%s" % (exc.code, exc.message), file=sys.stderr)
        return 2
    except OSError as exc:
        print("GUI 未启动：%s" % exc, file=sys.stderr)
        return 2
