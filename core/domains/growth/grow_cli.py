"""Growth command implementations extracted from the mkt CLI facade."""
from __future__ import annotations

import json
import sys
from pathlib import Path

DATA = Path(".")
_deps = {}


def configure(data_dir, execution_go, emit):
    """Bind the CLI facade's data root and helpers."""
    global DATA, _execution_go, _emit
    DATA = Path(data_dir)
    _execution_go = execution_go
    _emit = emit


def _execution_go(args):  # pragma: no cover - replaced by configure
    raise RuntimeError("grow_cli is not configured")


def _emit(payload):  # pragma: no cover - replaced by configure
    print(json.dumps(payload, ensure_ascii=False, indent=1))



from .grow_cli_reply import cmd_grow_reply, cmd_grow_goal_exit
from .grow_cli_publish import cmd_grow_signal, cmd_grow_preview, cmd_grow_handoff, cmd_grow_serve


def cmd_grow(args):
    from core.grow import GrowError as V1Error, GrowRun
    try:
        from core.grow_v2 import GrowError as V2Error
    except Exception:  # noqa: BLE001 兼容旧安装
        V2Error = V1Error
    GrowErrors = (V1Error, V2Error)
    act = args.action
    if act == "reply":
        return cmd_grow_reply(args)
    if act == "goal-exit":
        return cmd_grow_goal_exit(args)
    if act == "signal":
        return cmd_grow_signal(args)
    if act == "preview":
        return cmd_grow_preview(args)
    if act == "handoff":
        return cmd_grow_handoff(args)
    if act == "serve":
        return cmd_grow_serve(args)
    path = DATA / "grow" / f"{getattr(args, 'id', '')}.json" if getattr(args, "id", "") else None

    def _open():
        """按 run 文件 schema 选 v1 / v2 实现；缺文件给友好错误。"""
        if not path.exists():
            raise FileNotFoundError(f"没有这个闭环：{path}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("schema") == "growovo.grow-run/2":
            from core.grow_v2 import GrowRunV2
            return GrowRunV2(path), raw
        return GrowRun(path), raw

    if act == "detail":
        from core import run_detail
        detail = run_detail.build_run_detail(
            DATA, args.id, on=args.on or None)
        if args.json:
            print(json.dumps(detail, ensure_ascii=False, indent=1,
                             sort_keys=True))
        if args.html:
            out = Path(args.html).expanduser()
            if out.exists():
                print(f"拒绝覆盖已有文件：{out}", file=sys.stderr)
                return 2
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(run_detail.render_html(detail), encoding="utf-8")
            print(f"已写入 {out}")
        if not args.json and not args.html:
            print(run_detail.render_summary(detail))
        if args.json:
            print("边界：本页是只读投影，不审批、不裁决、不恢复、不发送、不重试。",
                  file=sys.stderr)
        else:
            print("\n边界：本页是只读投影，不审批、不裁决、不恢复、不发送、不重试。")
        return 0

    if act == "platforms":
        from core import platform_caps
        print("业务可自主执行的平台（写通道已验证；平台风险仅提示）：")
        for row in platform_caps.matrix():
            if row["tier"] != platform_caps.AUTO:
                continue
            write = row.get("write") or []
            if not row.get("autonomous", True):
                continue
            print(f"  ✅ {row['platform']:<12} {row['status']:<8} "
                  f"动作 {'/'.join(write[1:]) or '—'}｜{row['reason']}")
            if (row.get("policy") or {}).get("risk_warning"):
                print(f"     风险提示：{row['policy']['risk_warning']}（不阻断）")
        print("\n技术首跑确认（不是平台合规阻断）：")
        for row in platform_caps.matrix():
            if row["tier"] != platform_caps.GATED:
                continue
            print(f"  ⚠️  {row['platform']:<12} {row['status']:<8} {row['reason']}")
        print("\n只能出人工作业单（不假装自动）：其余平台。")
        from core import platform_strategy
        rows = platform_strategy.summary_rows()
        stale = [r["platform"] for r in rows if r["stale"]]
        note = f"，{len(stale)} 个待刷新" if stale else "，全部在复核窗口内"
        print(f"\n平台策略卡：{len(rows)} 个平台（节奏/上限/门禁/证据{note}）；mkt strategy cards 查看。")
        return 0

    if act == "handoff-verovo":
        from core.verovo_handoff import HandoffError, write_handoff
        try:
            result = write_handoff(DATA, args.id, args.out)
        except (HandoffError, OSError, ValueError) as exc:
            print(f"Verovo 交接失败：{exc}", file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=1))
        print("边界：证据交接完成 ≠ 已入 Verovo canonical、已验收交付或已确认收入。")
        return 0


    from . import grow_cli_experiment, grow_cli_lifecycle, grow_cli_ops
    for handler in (grow_cli_experiment.handle, grow_cli_lifecycle.handle, grow_cli_ops.handle):
        rc = handler(args, act=act, path=path, _open=_open, GrowErrors=GrowErrors)
        if rc is not None:
            return rc

    return 0
