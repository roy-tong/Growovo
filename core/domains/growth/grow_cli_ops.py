"""Grow ops/reporting/monitoring commands, extracted from grow_cli."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def handle(args, *, act, path, _open, GrowErrors):
    from core.domains.growth import grow_cli
    DATA = grow_cli.DATA
    _execution_go = grow_cli._execution_go
    _emit = grow_cli._emit

    if act == "prospects":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("prospects 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        queries = list(getattr(args, "query", None) or [])
        from core import grow_fit
        enricher = None if not getattr(args, "no_enrich", False) else (
            lambda handle: {"handle": handle})
        try:
            result = run.prospects(DATA, queries, limit=args.limit, top=args.top,
                                   max_age_hours=args.max_age_hours,
                                   min_likes=args.min_likes, pages=args.pages,
                                   on=args.on or None, enricher=enricher,
                                   koc_only=(True if args.koc_only else
                                             (False if args.all_accounts else None)),
                                   min_followers=args.min_followers or None,
                                   max_followers=args.max_followers or None,
                                   include_engaged=args.include_engaged,
                                   seen_days=args.exclude_seen_days)
        except Exception as exc:  # noqa: BLE001
            print(f"账号发现失败：{exc}")
            return 2
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            print(grow_fit.render(result["prospects"], limit=args.top))
            print(f"已存：{result['path']}（候选帖 {result['targets']} 条 / "
                  f"账号 {result['count']} 个 / KOC {result['koc']} 个 / "
                  f"读主页 {result['enriched']} 个 / 排除已触达 "
                  f"{result.get('excluded_engaged', 0)} 个）")
            print(f"  搜索词：{'；'.join(result.get('queries') or [])}")
            print(f"  KOC 名单已更新：{result.get('watchlist')}")
            if result.get("koc_only"):
                print("筛选：只看 KOC（500–5k）；要放宽加 --all-accounts")
            if result.get("near_misses"):
                print("本轮没筛到 KOC；接近的账号：")
                for row in result["near_misses"]:
                    print(f"  @{row['handle']}（{row.get('koc_tier')}｜"
                          f"{row.get('followers')} 粉丝｜{row['score']} 分｜"
                          f"{row.get('why_not', '')}）")
            print("下一步：选 A/B 级账号的最佳帖子 → 按内容公式写回复 → mkt grow stage")
        return 0

    if act == "koc":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("koc 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        result = run.watchlist(DATA)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            print(result["rendered"])
        return 0

    if act == "metrics":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("metrics 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        result = run.metrics(DATA, days=args.days, limit=args.limit,
                             on=args.on or None, resolve=bool(args.resolve))
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            print(f"帖子指标：待采 {result['pending']} 条｜已写 {result['written']} 条")
            for item in result.get("items") or []:
                print(f"  {item.get('url')}：查看 {item.get('views')}｜喜欢 "
                      f"{item.get('likes')}｜回复 {item.get('replies')}"
                      + (f"｜{item['note']}" if item.get("note") else ""))
        return 0

    if act == "learn":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("learn 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        result = run.learn(DATA, on=args.on or None)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            print(result["rendered"])
            print(f"已存：{result['path']}")
            if result.get("changes"):
                print("可用：mkt grow decide %s --action optimize --dry-run 查看提案" % args.id)
        return 0

    if act == "targets":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("targets 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        queries = list(getattr(args, "query", None) or [])
        if not queries:
            print("至少给一个 --query（可重复）")
            return 2
        from core import grow_targets
        try:
            result = run.targets(DATA, queries,
                                 limit=args.limit, max_age_hours=args.max_age_hours,
                                 min_likes=args.min_likes,
                                 min_replies=args.min_replies,
                                 pages=args.pages, on=args.on or None)
        except Exception as exc:  # noqa: BLE001 搜索失败要给人话
            print(f"目标发现失败：{exc}")
            return 2
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            print(grow_targets.render(result["candidates"]))
            print(f"已存：{result['path']}（排除已发/已暂存/自己 {result['excluded_urls']} 个目标）")
            print("下一步：按 brief 写回复 → mkt grow stage 入队（不要因为搜到就直接发）")
        return 0

    if act == "review":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("review 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        result = run.review(DATA, days=args.days, on=args.on or None)
        if args.json:
            print(json.dumps(result["summary"], ensure_ascii=False, indent=1))
        else:
            print(result["markdown"])
            if result.get("paths"):
                print(f"已存：{result['paths'].get('html') or result['paths'].get('markdown')}")
        return 0

    if act == "daemon":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("daemon 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        try:
            run.daemon(DATA, interval_minutes=args.interval,
                       deliver=not args.no_deliver, once=args.once)
        except V1Error as exc:
            print(f"daemon 未启动：{exc}")
            return 2
        return 0

    if act == "calibrate":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("calibrate 只支持 v2 闭环（先 mkt grow launch）")
            return 2
        result = run.calibrate(followers=getattr(args, "followers", None),
                               match=not getattr(args, "mismatch", False),
                               note=args.note or "", by=args.by or "",
                               on=args.on or None)
        bar = "一致" if result["match"] else "不一致"
        print(f"人工对数：{result['on']} 自动 {result['auto']} / 人工 {result['human']}"
              f" → {bar}｜连续 {result['streak']}/7 个日历日｜当前级别 {result['verification']}")
        if result.get("invalid_reasons"):
            print(f"本次不计数：{'; '.join(result['invalid_reasons'])}")
        if result["promoted"]:
            print("读数已升级 PROVEN：后续结果单仍保留 approximated 快照口径")
        return 0

    if act == "status":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if getattr(args, "explain", False):
            from core import grow_runbook as rb
            if raw.get("schema") != "growovo.grow-run/2":
                print("--explain 只支持 v2 闭环（先 mkt grow launch）")
                return 2
            explain = rb.explain_status(DATA, path, on=args.on or None)
            if getattr(args, "json", False):
                print(json.dumps(explain, ensure_ascii=False, indent=1))
            else:
                print(rb.render_status(explain))
            return 0
        if raw.get("schema") == "growovo.grow-run/2":
            s = run.status(DATA, on=args.on or None)
            goal = s.get("goal") or {}
            heartbeat = s.get("heartbeat") or {}
            supply = s.get("supply") or {}
            print(f"{s['run']}｜第 {s['week']} 周｜状态 {s['status']}｜实跑 go={s['go']}")
            print(f"  目标进度：{goal.get('target_text') or goal.get('metric')}"
                  f"｜当前 {goal.get('current') if goal.get('current') is not None else '取不到'}"
                  f"｜基线 {goal.get('baseline') if goal.get('baseline') is not None else '取不到'}"
                  + (f"｜{goal['progress']}%" if goal.get("progress") is not None else ""))
            print(f"  今日配额 {s.get('today_quota')}｜已发 {s['committed_today']} 条"
                  f"｜本周计划 {s['plan_actions_per_week']} 条")
            print(f"  供给：已暂存 {supply.get('staged', 0)} 条"
                  + (f"（未来 {supply.get('horizon_days')} 天缺 {supply['gap']}）"
                     if supply.get("gap") else "（充足）"))
            today_read = s.get("readings") or {}
            has_reading = (today_read.get("followers") is not None
                           or today_read.get("impressions") is not None)
            print(f"  读数：今天 {'有' if has_reading else '无（' + str(today_read.get('error') or '未读')[:40] + '）'}"
                  f"｜心跳 {'正常' if not heartbeat.get('stale', True) else '过期/未记录'}"
                  f"｜今日决策 {'已记录' if not s['pending_decision'] else '未记录（默认继续）'}")
            print(f"  队列 {s['queues']} 个｜已出周卡 {len(s['result_cards'])} 张"
                  f"｜日卡 {s['daily_cards']} 张｜调整记录 {s['adjustments']} 条")
            return 0
        s = run.status(DATA, on=args.on or None)
        goal = s.get("goal") or {}
        print(f"{s['run']}｜第 {s['week']} 周｜状态 {s['status']}｜实跑 go={s['go']}")
        print(f"  目标进度：{goal.get('metric')} 当前 {goal.get('current')}"
              f"（基线 {goal.get('baseline')} → 目标 {goal.get('target')}）"
              + (f" {goal['progress']}%" if goal.get("progress") is not None else ""))
        if goal.get("note"):
            print(f"  {goal['note']}")
        print(f"  本周计划量 {s['plan_actions_per_week']} 条"
              f"｜今日待跑队列 {len(s['pending_queues_today'])} 个"
              f"｜已出结果卡 {len(s['result_cards'])} 张｜调整记录 {s['adjustments']} 条")
        return 0

    if act == "report":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") == "growovo.grow-run/2":
            if getattr(args, "json", False):
                data = run.load()
                cards = data.get("result_cards") or []
                if args.week is not None:
                    cards = [c for c in cards if int(c.get("week") or 0) == int(args.week)]
                if cards:
                    payload = cards[-1]
                else:
                    from datetime import date
                    on = args.on or date.today().isoformat()
                    payload = {
                        "run": data["id"],
                        "status": "not_ready",
                        "reason": ("week not completed yet" if args.week is None
                                   else f"week {args.week} has no result card yet"),
                        "started": data.get("started"),
                        "on": on,
                        "result_cards": 0,
                        "next": f"mkt grow report {data['id']}",
                    }
                print(json.dumps(payload, ensure_ascii=False, indent=1))
            else:
                print(run.report(DATA, week=getattr(args, "week", None),
                                 on=args.on or None))
        else:
            print(run.report(DATA, on=args.on or None))
        return 0

    if act == "doctor":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("doctor 只支持 v2 闭环（旧版请重新 mkt grow launch）")
            return 2
        result = run.doctor(DATA)
        print(f"体检：{'通过' if result.get('ok') else '有阻断项'}")
        for check in result.get("checks") or []:
            mark = "✅" if check.get("ok") else ("⛔" if check.get("level") == "blocker" else "⚠️")
            print(f"  {mark} {check.get('name')}：{check.get('detail')}")
            if not check.get("ok") and check.get("fix"):
                print(f"     修法：{check['fix']}")
        return 0 if result.get("ok") else 2

    if act == "install":
        try:
            run, raw = _open()
        except FileNotFoundError as exc:
            print(str(exc))
            return 2
        if raw.get("schema") != "growovo.grow-run/2":
            print("install 只支持 v2 闭环（旧版请重新 mkt grow launch）")
            return 2
        result = run.install(DATA, interval_minutes=int(getattr(args, "interval", 30) or 30),
                             load=bool(getattr(args, "load", False)))
        print(f"定时任务已生成：{result['path']}")
        if result.get("fallback"):
            print(f"  前台常驻脚本：{result['fallback']}（双击运行，Ctrl-C 停止）")
        print(f"  安装命令：{result.get('command')}")
        if result.get("installed"):
            print(f"  launchd：{result['installed']}")
        if result.get("verified") is False:
            print(f"  ⚠ {result.get('reason')}")
            return 2
        if result.get("error"):
            print(f"  ⚠ {result['error']}")
        return 0

    return None
