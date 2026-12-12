"""Retro CLI: scan logs, extract evidence and render a review report."""
from __future__ import annotations

import sys
from pathlib import Path


def cmd_retro(args, *, data_dir, base_dir, load_facts):
    from core import logscan, retro, narrative
    act = args.action

    if act == "scan":
        root = Path(args.path).expanduser()
        if not root.exists():
            print(f"路径不存在：{root}", file=sys.stderr)
            return 2
        out = Path(args.out) if args.out else (data_dir / "retro" / "scan.json")
        res = logscan.scan(root, out, max_files=args.max_files)
        inv = res["inventory"]
        print(f"扫描 {inv['files']} 个文件（{inv['bytes'] / 1024:.0f} KB），"
              f"{res['files_with_claims']} 个有可用事实，共提取 {res['claims']} 条")
        print(f"  已保存：{res['saved']}")
        return 0

    src = Path(args.scan) if getattr(args, "scan", "") else (data_dir / "retro" / "scan.json")

    if act == "analyze":
        if not src.exists():
            print("还没有扫描结果，先跑 mkt retro scan --path <目录>", file=sys.stderr)
            return 2
        data = logscan.load(src)
        pool = retro.evidence_pool(data["claims"])
        print("日志里在说的那些话（同一句重复出现越多次，越可能是关键事实）\n")
        for row in pool[:8]:
            print(f"【{row['name']}】")
            for it in row["items"]:
                name = retro.METRIC_NAMES.get(it["metric"], it["metric"])
                mark = f" ×{it['support']}" if it["support"] > 1 else ""
                print(f"  ({name}){mark} {it['sentence'][:110]}")
                print(f"         └ {it['file']}")
            print()
        return 0

    if act == "report":
        data = None
        if getattr(args, "path", ""):
            root = Path(args.path).expanduser()
            if root.exists():
                tmp = data_dir / "retro" / "scan.json"
                logscan.scan(root, tmp, max_files=args.max_files)
                data = logscan.load(tmp)
        if data is None:
            if not src.exists():
                print("需要 --path <目录> 或先跑 mkt retro scan", file=sys.stderr)
                return 2
            data = logscan.load(src)

        if not getattr(args, "facts", ""):
            print("报告需要一个钉好口径的事实文件（--facts）。\n"
                  "机器只负责把证据摊开；动作数/回应数用哪个口径，必须人来钉，"
                  "否则算出来的比率是假的。", file=sys.stderr)
            return 2
        facts = load_facts(args.facts)
        rows = retro.rates_from_facts(facts)
        for r in rows:
            r["sources"] = [f"{args.facts}#{r['channel']}"]
        analysis = {"channels": rows, "waste": retro.waste(rows),
                    "conflicts": retro.conflicts(retro.consolidate(data["claims"]),
                                                 only_channels=list(facts.keys())),
                    "timeline": retro.timeline(data["claims"]),
                    "evidence_index": {}}
        claims = narrative.build_claims(analysis)
        problems = narrative.audit_claims(claims)
        if problems:
            print("结论不合格，拒绝出报告：", file=sys.stderr)
            for p in problems:
                print("  - " + p, file=sys.stderr)
            return 3
        md = _retro_markdown(analysis, claims, data, Path(args.path) if args.path else None)
        out = Path(args.out) if args.out else (base_dir / "reports" / "retro.md")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        print(f"已生成：{out}")
        print(f"  证据 {len(data['claims'])} 条 · 渠道 {len(rows)} 个 · "
              f"结论 {len(claims)} 条（全部通过四件套自检）")
        return 0
    return 0


def _retro_markdown(a, claims, data, root):
    from core import narrative as na
    from core import retro as rt
    inv = data["inventory"]
    t = a["timeline"]
    parts = ["# 复盘报告", ""]
    parts.append(na.lede(
        f"扫了 {inv['files']} 个文件，提取 {len(data['claims'])} 条带出处的事实，"
        f"覆盖 {t['start']} → {t['end']}（{t['days']} 天，{t['active_days']} 个有记录的日子）。"))
    parts.append("")
    parts.append(na.section("渠道账",
        "动作数与回应数采用人工钉定的口径；机器只负责把日志里的证据摊开。",
        na.table(["渠道", "动作", "回应", "结果", "每百次动作带来回应", "每百次动作带来结果"],
                 [[r["name"], r["actions"], r["responses"], r["outcomes"],
                   r["response_per_100"], r["outcome_per_100"]] for r in a["channels"]])))
    parts.append("")
    w = rt.wins(a)
    if w:
        parts.append("")
        parts.append(na.section("做对了什么",
            "复盘不能只列错误。这些动作有效率和量，下一轮直接复用。",
            na.table(["打法", "类型", "为什么算做对了"],
                     [[x["name"], x["kind"], x["why"]] for x in w])))
    parts.append("")
    if claims:
        parts.append(na.section("结论", "每条都按「结论—依据—机制—所以」写，缺一项就不允许出现。",
                                na.render_claims(claims)))
    else:
        thin = [r for r in a["channels"] if (r.get("actions") or 0) < 30]
        names = "、".join(r["name"] for r in thin) or "全部渠道"
        parts.append(na.section("结论：样本不足，不下判断",
            "复盘不允许在数据不够的时候给结论。这不是留白，是明确说「现在还看不出来」。",
            "\n".join([
                f"- 所有渠道的单轮动作都不到 30 次（{names}），任何比率都没有统计意义",
                "- 现在的阶段目标是**把一轮动作跑完**，不是判断渠道好坏",
                "- 下一步：按策略跑满 4 周、每周 ≥20 次触达，再回来复盘",
            ])))
    pool = rt.evidence_pool(data["claims"])
    if pool:
        lines = []
        for row in pool[:5]:
            lines.append(f"**{row['name']}**")
            for it in row["items"][:4]:
                name = rt.METRIC_NAMES.get(it["metric"], it["metric"])
                mark = f"（重复 {it['support']} 次）" if it["support"] > 1 else ""
                lines.append(f"- ({name}) {it['sentence'][:140]}{mark}")
            lines.append("")
        parts.append("")
        parts.append(na.section("证据池",
            "日志里被反复提到的数字，按出现次数排序。不作为结论，只作为核对与反驳的材料。",
            "\n".join(lines)))
    if a["conflicts"]:
        parts.append("")
        parts.append(na.section("数字对不上的地方",
            "跨渠道比较之前必须先统一口径，否则比的是记录方式，不是效果。",
            na.table(["渠道", "指标", "日志里出现的取值"],
                     [[c["name"], c["metric"], "、".join(map(str, c["values"]))] for c in a["conflicts"]])))
    rules = rt.derive_rules(a)
    if rules:
        parts.append("")
        parts.append(na.section("下次的规则", "每条都挂在数字上，不是口号。",
                                na.table(["规则", "依据"], [[r["rule"], r["basis"]] for r in rules])))
    parts.append("")
    parts.append(na.section("数据说明",
        "这一节决定了上面的结论能被信到什么程度。",
        "\n".join([
            f"- 扫描范围：{root if root else inv['root']}",
            f"- 文件 {inv['files']} 个，其中 {len(data.get('files_with_claims', []))} 个含可用事实",
            "- 跳过 json/jsonl/csv 原始语料：那里面的数字是数据本身，不是运营动作",
            "- 单文件最多读 256KB；超过一万的数值、8 位日期、PR 号一律丢弃",
            "- 同一个指标有多个合理取值时全部保留，不自动裁决——口径由人钉",
        ])))
    return "\n".join(parts)
