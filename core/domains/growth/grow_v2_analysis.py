"""grow v2 analysis mixin for GrowRunV2."""
from __future__ import annotations

from .grow_v2_common import *  # noqa: F401,F403
from .grow_v2_common import (
    _belongs, _default_window, _fmt_window, _load_json, _now_utc, _today,
    _write_text,
)


class AnalysisMixin:
    def report(self, data_dir, *, week: Optional[int] = None,
               on: Optional[str] = None) -> str:
        data = self.load()
        cards = data.get("result_cards") or []
        if not cards:
            return (f"{data['id']}：还没有完成整周（开始于 {data['started']}，"
                    "周窗口走完自动出第一张结果单）")
        if week is None:
            latest = cards[-1]
        else:
            hit = [c for c in cards if int(c.get("week") or 0) == int(week)]
            if not hit:
                return f"{data['id']}：第 {week} 周没有结果单（现有：" + \
                       "、".join(str(c.get("week")) for c in cards) + "）"
            latest = hit[-1]
        return result_card.render(latest)

    def targets(self, data_dir, queries, *, limit: int = 10,
                max_age_hours: float = 48, min_likes: int = 0,
                min_replies: int = 0, pages: int = 1,
                on: Optional[str] = None) -> Dict[str, Any]:
        """只读发现回复目标：排除自己、已发目标、已暂存目标。"""
        from core import grow_targets
        data = self.load()
        on = on or _today()
        data_dir = Path(data_dir)
        readers = (data.get("measurement") or {}).get("readers") or []
        own = [str(r.get("handle") or "") for r in readers if r.get("handle")]
        ledger = Ledger(data_dir / "ledger.jsonl")
        exclude_urls = self._committed_targets(ledger, data)
        for path in self._discover_queues(data_dir, data["id"]):
            queue = self._load_queue(path)
            for item in queue.get("items") or []:
                if isinstance(item, dict) and item.get("target"):
                    exclude_urls.add(str(item["target"]))
                    exclude_urls.add(str(item["target"]).removeprefix("tweet:"))
        rows = grow_targets.discover(
            list(queries or []), limit=limit, max_age_hours=max_age_hours,
            min_likes=min_likes, min_replies=min_replies, pages=pages,
            exclude_handles=own, exclude_urls=exclude_urls)
        path = grow_targets.save_candidates(data_dir, data["id"], rows, on=on)
        return {"candidates": rows, "path": str(path), "count": len(rows),
                "excluded_urls": len(exclude_urls)}

    def _engaged_handles(self, data: Dict[str, Any]) -> set:
        out = set()
        for meta in (data.get("content_index") or {}).values():
            handle = str((meta or {}).get("author_handle") or "").lstrip("@").lower()
            if handle:
                out.add(handle)
        try:
            from core import grow_fit
            for handle, row in grow_fit.load_watchlist(
                    self.path.parent.parent, data["id"]).items():
                if row.get("last_engaged_at"):
                    out.add(handle.lstrip("@").lower())
        except Exception:  # noqa: BLE001 名单缺失不影响候选
            pass
        return out

    def watchlist(self, data_dir) -> Dict[str, Any]:
        from core import grow_fit
        accounts = grow_fit.load_watchlist(Path(data_dir), self.load()["id"])
        return {"accounts": accounts, "count": len(accounts),
                "rendered": grow_fit.render_watchlist(accounts)}

    def metrics(self, data_dir, *, days: int = 7, limit: int = 20,
                on: Optional[str] = None, reader=None,
                resolve: bool = False, _data=None) -> Dict[str, Any]:
        """采集最近 N 天已 committed 帖子的公开指标（查看/喜欢/回复）。"""
        from core import learning_ledger
        data = _data if _data is not None else self.load()
        data_dir = Path(data_dir)
        end = date.fromisoformat(on or _today())
        start = (end - timedelta(days=max(1, int(days)) - 1)).isoformat()
        ledger = Ledger(data_dir / "ledger.jsonl")
        if resolve:
            cursor = date.fromisoformat(start)
            while cursor <= end:
                self._resolve_post_urls(data, data_dir, cursor.isoformat(), limit=3)
                cursor += timedelta(days=1)
            self.save(data)
            ledger = Ledger(data_dir / "ledger.jsonl")
        rows = []
        for rec in ledger.all():
            if rec.get("result") != "committed":
                continue
            if not _belongs(str(rec.get("campaign") or ""), data["id"]):
                continue
            day = str(rec.get("ts") or "")[:10]
            if not (start <= day <= end.isoformat()):
                continue
            target = self._key(str(rec.get("target") or ""))
            if rec.get("channel") != "x":
                continue
            published = (data.get("post_urls") or {}).get(self._key(target)) or ""
            if published:
                rows.append({"target": target, "published_url": published, "on": day})
        if not rows:
            skipped = sum(1 for rec in ledger.all()
                          if rec.get("result") == "committed"
                          and _belongs(str(rec.get("campaign") or ""), data["id"])
                          and str(rec.get("ts") or "")[:10] >= start)
            return {"pending": 0, "written": 0, "items": [], "skipped": skipped,
                    "note": "没有可采集的自己帖子 URL：加 --resolve 让引擎回原帖解析，"
                            "或先跑 tick" if skipped else "最近没有已发布帖子"}
        return learning_ledger.collect(data_dir, data["id"], rows=rows,
                                       limit=limit, reader=reader, on=end.isoformat())

    def learn(self, data_dir, *, on: Optional[str] = None) -> Dict[str, Any]:
        """按公式/窗口归因，输出样本与调参建议（样本不足只给建议）。"""
        from core import learning_ledger, learning_port
        data = self.load()
        data_dir = Path(data_dir)
        payload = learning_port.run_learning_analysis(data_dir, data["id"], data)
        payload["on"] = on or _today()
        payload["assessment"] = learning_port.assess_proposal(payload)
        path = learning_ledger.write_learning(data_dir, data["id"], payload,
                                              on=payload["on"])
        learning_ledger.emit_learning_event(
            data_dir, data["id"], "learn",
            {"sample": payload.get("sample", 0),
             "analysis_mode": payload.get("analysis_mode", "")},
            on=payload["on"])
        payload["path"] = str(path)
        payload["rendered"] = learning_port.render_learning(payload)
        return payload

    def prospects(self, data_dir, queries, *, limit: int = 20, top: int = 8,
                  max_age_hours: float = 48, min_likes: int = 0,
                  pages: int = 1, on: Optional[str] = None,
                  enricher=None, koc_only: Optional[bool] = None,
                  min_followers: Optional[int] = None,
                  max_followers: Optional[int] = None,
                  include_engaged: bool = False,
                  seen_days: int = 0) -> Dict[str, Any]:
        """账号级候选：先搜帖子，再读作者主页，按契合度排序。"""
        from core import grow_fit
        data = self.load()
        data_dir = Path(data_dir)
        on = on or _today()
        if koc_only is None:
            strategy = data.get("growth_strategy") or {}
            koc_only = strategy.get("focus") == "koc" and strategy.get("phase") == "early"
        profile = data.get("fit_profile") or {}
        facts_ref = str(data.get("facts_ref") or "")
        if facts_ref and Path(facts_ref).is_file():
            try:
                profile = grow_fit.product_profile(
                    json.loads(Path(facts_ref).read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError):
                pass
        queries = [str(q).strip() for q in (queries or []) if str(q).strip()]
        if not queries:
            queries = grow_fit.auto_queries(profile)
        engaged = self._engaged_handles(data)
        if seen_days and not include_engaged:
            # 最近 N 天出现在名单里的人不再重复富化：发现端要的是新人，
            # 不是把同一批作者每小时重读一遍主页。
            try:
                engaged |= grow_fit.recently_seen(data_dir, data["id"], on=on,
                                                  days=int(seen_days))
            except Exception:  # noqa: BLE001 读名单失败不阻塞发现
                pass
        target_result = self.targets(
            data_dir, queries, limit=limit, max_age_hours=max_age_hours,
            min_likes=min_likes, pages=pages, on=on)
        rows = target_result.get("candidates") or []
        # 第一段：只按帖子分挑作者，避免把主页读取配额花在无关账号。
        # KOC 只看 top 个不够：粉丝量要先读主页才知道，多读几个才有机会筛到 KOC。
        enrich_limit = min(max(1, int(limit)), max(int(top) * 2, 10))
        handles = grow_fit.preselect_handles(rows, profile, limit=enrich_limit)
        accounts = {}
        for handle in handles:
            try:
                account = (enricher(handle) if enricher is not None
                           else grow_fit.enrich_account(handle))
            except Exception as exc:  # noqa: BLE001 读主页失败只降级评分
                account = {"handle": handle, "note": f"主页读取失败：{exc}"}
            accounts[handle] = account or {"handle": handle}
        ranked = grow_fit.rank_prospects(
            rows, profile, accounts,
            exclude_handles=() if include_engaged else engaged)
        prospects = []
        for row in ranked:
            followers = (row.get("account") or {}).get("followers")
            if koc_only and not row.get("is_koc"):
                continue
            if min_followers is not None and (not isinstance(followers, int)
                                              or followers < min_followers):
                continue
            if max_followers is not None and (not isinstance(followers, int)
                                              or followers > max_followers):
                continue
            prospects.append(row)
        prospects = grow_fit.select_prospect_mix(
            prospects, limit=top, koc_only=koc_only,
            koc_share=(data.get("growth_strategy") or {}).get("koc_share_target", 0.6))
        path = grow_fit.save_prospects(data_dir, data["id"], prospects, on=on)
        watchlist_path = grow_fit.update_watchlist(
            data_dir, data["id"], ranked, on=on, engaged=engaged)
        koc_count = sum(1 for row in ranked if row.get("is_koc"))
        near = [{"handle": row["handle"], "score": row["score"],
                 "koc_tier": row.get("koc_tier"),
                 "followers": (row.get("account") or {}).get("followers"),
                 "why_not": (row.get("koc_risks") or row.get("risks") or [""])[0]}
                for row in ranked[:3]] if koc_only and not prospects else []
        return {"prospects": prospects, "path": str(path),
                "watchlist": str(watchlist_path),
                "queries": queries, "count": len(prospects),
                "targets": len(rows), "enriched": len(handles),
                "koc": koc_count, "koc_only": koc_only,
                "near_misses": near,
                "excluded_engaged": 0 if include_engaged else len(engaged)}

    def review(self, data_dir, *, days: int = 7, on: Optional[str] = None) -> Dict[str, Any]:
        """最近 N 天的业务复盘：发布、读数、供给、决策与建议。"""
        data = self.load()
        data_dir = Path(data_dir)
        on = on or _today()
        requested_days = max(1, int(days))
        days = requested_days
        end_date = date.fromisoformat(on)
        started = date.fromisoformat(str(data["started"]))
        if end_date < started:
            text = (f"# 业务复盘 · {data['id']}（{on}）\n\n"
                    f"任务尚未开始（开始于 {data['started']}）；今天没有可复盘的数据。\n\n"
                    "边界：committed 只证明发出，不代表转化；本窗口没有执行记录。\n")
            return {"markdown": text, "paths": {}, "summary": {
                "days": 0, "requested_days": requested_days,
                "start": on, "end": on, "published": 0, "coverage": 0,
                "advice": ["任务尚未开始：到期后再复盘"],
                "shortfalls": [], "next_actions": [f"mkt grow status {data['id']}"]}}
        # 7 天窗口不能回看到 run 开始日之前：按任务开始日截断，而不是抛
        # ScheduleError。第 1–6 天做周复盘时，窗口会自动缩成已积累天数。
        start_date = max(end_date - timedelta(days=days - 1), started)
        days = (end_date - start_date).days + 1
        start = start_date.isoformat()
        ledger = Ledger(data_dir / "ledger.jsonl")
        days_data = data.get("telemetry", {}).get("days") or {}
        rows = []
        total_published = 0
        coverage = 0
        for i in range(days):
            day = (date.fromisoformat(start) + timedelta(days=i)).isoformat()
            committed = [rec for rec in ledger.all()
                         if rec.get("result") == "committed"
                         and _belongs(str(rec.get("campaign") or ""), data["id"])
                         and str(rec.get("ts") or "")[:10] == day]
            week_start = gs.week_start_of(day, data["started"])
            plan = gs.split_week(int(data["quota"]["actions_per_week"]), week_start,
                                 data["quota"].get("action_weights")).get(day, {})
            readings = ((days_data.get(day) or {}).get("readings") or {})
            counts = ((days_data.get(day) or {}).get("counts") or {})
            failed = sum(int(v.get("failed") or 0) for v in counts.values())
            duplicates = sum(int(v.get("duplicates") or 0) for v in counts.values())

            if readings.get("followers") is not None:
                coverage += 1
            total_published += len(committed)
            rows.append({"date": day, "published": len(committed),
                         "planned": sum(int(v) for v in plan.values()),
                         "followers": readings.get("followers"),
                         "impressions": readings.get("impressions"),
                         "reading_error": readings.get("error"),
                         "failed": failed, "duplicates": duplicates})
        goal = self._goal_progress(data, data_dir)
        decisions = [d for d in data.get("decisions") or []
                     if start <= str(d.get("on") or "") <= on]
        supply = data.get("supply_state") or {}
        advice = []
        if coverage < max(1, min(3, days)):
            advice.append("读数覆盖过低：先修读数（handle/CDP），不要用这张表判断策略")
        if int(supply.get("gap") or 0) > 0:
            advice.append(f"供给缺口 {supply['gap']} 条：先补内容，缺口不算完成")
        if not decisions:
            advice.append("这几天没有记录决定：看完复盘用 mkt grow decide 明确继续或优化")
        if not advice:
            advice.append("数据与供给正常：默认继续；若要加量，等完成率与读数覆盖都稳定")
        lines = [f"# 业务复盘 · {data['id']}（{start} ~ {on}）", ""]
        if requested_days != days:
            lines += [f"> 请求 {requested_days} 天；任务开始于 {data['started']}，"
                      f"本次按已积累的 {days} 天窗口复盘。", ""]
        lines += [f"目标：{goal.get('target_text') or goal.get('metric')}"
                 f"｜当前 {goal.get('current') if goal.get('current') is not None else '取不到'}"
                 f"｜基线 {goal.get('baseline') if goal.get('baseline') is not None else '取不到'}"
                 + (f"｜{goal['progress']}%" if goal.get("progress") is not None else ""),
                 "",
                 f"汇总：发布 {total_published} 条｜读数覆盖 {coverage}/{days} 天"
                 f"｜供给 已暂存 {supply.get('staged', 0)} 条"
                 + (f"（缺 {supply['gap']}）" if supply.get("gap") else ""),
                 "",
                 "| 日期 | 发布/计划 | 关注者 | 曝光 | 失败 | 重复 |",
                 "|---|---|---|---|---|---|"]
        for row in rows:
            lines.append(f"| {row['date']} | {row['published']}/{row['planned']} | "
                         f"{row['followers'] if row['followers'] is not None else '取不到'} | "
                         f"{row['impressions'] if row['impressions'] is not None else '取不到'} | "
                         f"{row['failed']} | {row['duplicates']} |")
        lines += ["", "## 决定记录", ""]
        if decisions:
            for item in decisions:
                lines.append(f"- {item.get('on')} {item.get('action')}"
                             + (f"：{item.get('note')}" if item.get("note") else ""))
        else:
            lines.append("- 无（默认继续运行）")
        today_row = rows[-1] if rows else {}
        shortfalls: List[str] = []
        next_actions: List[str] = []
        if today_row.get("planned") and today_row.get("published", 0) < today_row["planned"]:
            shortfalls.append(f"今天只发 {today_row.get('published', 0)}/"
                              f"{today_row['planned']} 条：先查供给与窗口")
            next_actions.append("补足明天配额：mkt grow targets → 写内容 → mkt grow stage")
        if today_row.get("followers") is None:
            shortfalls.append("今天没有拿到关注者读数")
            next_actions.append("修读数：mkt grow doctor；手动补跑 mkt grow tick")
        if int(supply.get("gap") or 0) > 0:
            shortfalls.append(f"未来供给缺 {supply['gap']} 条")
            next_actions.append("按 briefs.md 生产内容，优先填最近 3 天")
        targets_file = data_dir / "grow" / data["id"] / "targets" / f"{on}.json"
        if not targets_file.is_file():
            shortfalls.append("今天没有做目标发现（没有候选清单）")
            next_actions.append('mkt grow targets %s --query "<产品相关搜索词>"' % data["id"])
        queue_scores = []
        for path in self._discover_queues(data_dir, data["id"]):
            for item in (self._load_queue(path).get("items") or []):
                if isinstance(item, dict) and item.get("content_score") is not None:
                    queue_scores.append(int(item["content_score"]))
        index = data.get("content_index") or {}
        koc_targets, koc_touches = set(), 0
        for target, meta in index.items():
            if not meta.get("koc"):
                continue
            koc_targets.add(target)
            if any(target == str(rec.get("target") or "").removeprefix("tweet:")
                   or target == str(rec.get("target") or "")
                   for rec in ledger.all()
                   if rec.get("result") == "committed"
                   and _belongs(str(rec.get("campaign") or ""), data["id"])
                   and start <= str(rec.get("ts") or "")[:10] <= on):
                koc_touches += 1
        koc_share = round(koc_touches / total_published, 2) if total_published else 0.0
        range_scores = [int(meta.get("score") or 0) for meta in index.values()
                        if start <= str(meta.get("staged_at") or "") <= on]
        content_avg = round(sum(range_scores) / len(range_scores), 1) if range_scores else None
        prospects_dir = data_dir / "grow" / data["id"] / "prospects"
        prospect_dates = sorted(p.stem for p in prospects_dir.glob("*.json")) \
            if prospects_dir.is_dir() else []
        latest_prospect = prospect_dates[-1] if prospect_dates else ""
        try:
            from core import learning_ledger
            all_metrics = learning_ledger.load_metrics(data_dir, data["id"])
            metric_rows = [row for row in all_metrics
                           if start <= str(row.get("read_at") or "")[:10] <= on]
            metric_count = len(all_metrics)
        except Exception:  # noqa: BLE001
            metric_rows, metric_count = [], 0
        from core import grow_fit as _fit
        watch_count = len(_fit.load_watchlist(data_dir, data["id"]))
        koc_target_share = float((data.get("growth_strategy") or {})
                                 .get("koc_share_target", 0.5))
        if total_published and koc_share < koc_target_share:
            shortfalls.append(
                f"KOC 触达占比 {int(koc_share * 100)}%，低于目标 "
                f"{int(koc_target_share * 100)}%")
            next_actions.append("先用 mkt grow prospects --koc-only 找 KOC，再写回复")
        if queue_scores and sum(queue_scores) / len(queue_scores) < 60:
            shortfalls.append(f"暂存内容结构分均值 "
                              f"{round(sum(queue_scores) / len(queue_scores))}，偏低")
            next_actions.append("按内容公式重写：mkt grow formulas；先同意具体观点再补事实")
        if metric_count == 0:
            shortfalls.append("还没有采集帖子指标，无法判断哪种内容有效")
            next_actions.append(f"mkt grow metrics {data['id']} --resolve → "
                                f"mkt grow learn {data['id']}")
        if content_avg is not None and content_avg < 60:
            shortfalls.append(f"近 {days} 天暂存内容结构分均值 {content_avg}，偏低")
            next_actions.append("按 mkt grow formulas 重写；回复结尾要带真问题")
        if not latest_prospect:
            shortfalls.append("还没有 KOC 候选名单")
            next_actions.append(f"mkt grow prospects {data['id']} --koc-only")
        if latest_prospect and latest_prospect < on:
            shortfalls.append(f"最近一次账号发现是 {latest_prospect}，名单已过期")
            next_actions.append("重新跑 prospects，更新 KOC 名单")
        stale_total = 0
        for path in self._discover_queues(data_dir, data["id"]):
            stale_total += self._count_stale(
                self._load_queue(path), on=on,
                committed_targets=self._committed_targets(ledger, data))
        if stale_total:
            shortfalls.append(f"有 {stale_total} 条内容过期未发（超过 {STALE_DAYS} 天）")
            next_actions.append("检查配额与时间窗；过期内容换新帖，不补发陈旧回复")
        if not decisions:
            shortfalls.append("今天没有记录决定（默认继续）")
            next_actions.append(f"mkt grow decide {data['id']} --action continue|optimize")
        lines += ["", "## 内容与名单", "",
                  f"- 暂存内容结构分均值："
                  f"{content_avg if content_avg is not None else '取不到'}（近 {days} 天）",
                  f"- KOC 名单：{watch_count} 人",
                  f"- 最近账号发现：{latest_prospect or '无'}",
                  f"- 已采指标：{len(metric_rows)} 条",
                  f"- 过期未发：{stale_total} 条",
                  f"- KOC 触达：{koc_touches} 位（占发布 {int(koc_share * 100)}%）"]
        lines += ["", "## 今日不足与明天动作", ""]
        if shortfalls:
            lines += [f"- 不足：{item}" for item in shortfalls]
            lines += [f"- 明天：{item}" for item in next_actions]
        else:
            lines.append("- 今天没有发现结构性缺口；按当前节奏继续，不额外加量")
        lines += ["", "## 建议", ""] + [f"- {item}" for item in advice]
        lines += ["", "边界：committed 只证明发出，不代表转化；读数 UNVERIFIED 期间只做方向参考；"
                      "建议不替代你的判断。", ""]
        text = "\n".join(lines)
        paths = {}
        try:
            from core.deliver import write_card
            paths = write_card(data_dir, data["id"], "review", on, text,
                               title=f"业务复盘 {data['id']} {on}")
        except Exception:  # noqa: BLE001
            fallback = data_dir / "grow" / data["id"] / "reviews" / f"{on}.md"
            fallback.parent.mkdir(parents=True, exist_ok=True)
            fallback.write_text(text, encoding="utf-8")
            paths = {"markdown": str(fallback)}
        summary = {"days": days, "requested_days": requested_days,
                   "start": start, "end": on,
                   "published": total_published, "coverage": coverage,
                   "koc_touches": koc_touches, "koc_share": koc_share,
                   "content_avg": content_avg,
                   "prospect_date": latest_prospect,
                   "metrics_collected": len(metric_rows),
                   "supply": supply, "advice": advice,
                   "shortfalls": shortfalls, "next_actions": next_actions}
        data.setdefault("reviews", [])
        data["reviews"] = [row for row in data["reviews"]
                           if str(row.get("end") or "") != on]
        data["reviews"].append(summary)
        data["reviews"] = data["reviews"][-30:]
        self.save(data)
        return {"markdown": text, "paths": paths, "summary": summary}

    @staticmethod
    def _valid_count(value):
        """读数须为合法非负整数（bool/负数/非整数不收）；否则返回 None。"""
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, int):
            return value if value >= 0 else None
        if isinstance(value, float) and value.is_integer() and value >= 0:
            return int(value)
        return None

    @locked
    def calibrate(self, *, followers: Optional[int] = None, match: bool = True,
                  note: str = "", by: str = "",
                  on: Optional[str] = None) -> Dict[str, Any]:
        """记录一次人工对数；连续 7 个日历日（每日一条有效对数）后标 PROVEN。

        「人工对数」= 人打开 X 后台手读一次粉丝数，与当天自动读数比对。
        这是读数从 UNVERIFIED 升级的唯一路径，不接受自动判定。
        有效对数 = 当日自动与人工读数均为非负整数且严格相等、署名非空、
        且与当前 measurement.readers 的账号（handle）一致。
        · 同日重复提交只追加审计记录，不重复计日；同日冲突则该日作废；
        · 缺数日或不一致日中断连续：连续段锚定本次提交日，当日无效即归零，
          搁置后的旧连续段不能隔着缺数日复活；
        · 账号/读数口径变化（或 scope 凭据缺失）后，旧 PROVEN 降级
          UNVERIFIED，且连续计数从当日重新开始；
        · PROVEN 只覆盖本次 scope（metric+handle+解析器），不外推其他指标。
        """
        on = on or _today()
        try:
            date.fromisoformat(on)
        except ValueError as exc:
            raise GrowError(f"校准日期非法：{on}") from exc
        if on > _today():
            raise GrowError(f"校准日期不能是未来：{on}")
        data = self.load()
        measurement = data.setdefault("measurement", {})
        readers = measurement.get("readers") or []
        handle = next((str(r.get("handle") or "") for r in readers), "")
        reading = ((data.get("telemetry", {}).get("days", {}).get(on, {})
                    or {}).get("readings") or {})
        auto_value = reading.get("followers")
        auto_v = self._valid_count(auto_value)
        human_v = self._valid_count(followers)
        strict_match = (auto_v is not None and human_v is not None
                        and auto_v == human_v)
        if not strict_match:
            match = False  # --mismatch 或读数缺失/不等，都不能记成一致
        reasons: List[str] = []
        if human_v is None:
            reasons.append("missing_human_reading")
        if auto_v is None:
            reasons.append("missing_auto_reading")
        if not (by or "").strip():
            reasons.append("missing_reviewer")
        if not handle:
            reasons.append("missing_account_handle")
        if auto_v is not None and human_v is not None and auto_v != human_v:
            reasons.append("reading_mismatch")
        if not match and strict_match:
            reasons.append("reviewer_marked_mismatch")
        valid_day = strict_match and bool(match) and not reasons

        calibration = measurement.setdefault("calibration",
                                             {"due": "", "checks": []})
        checks = calibration.setdefault("checks", [])
        checks.append({"on": on, "handle": handle, "auto": auto_value,
                       "human": followers, "match": bool(match),
                       "valid": bool(valid_day), "reasons": reasons,
                       "note": (note or "")[:200], "by": by,
                       "at": datetime.now().isoformat(timespec="seconds")})

        scope = {"metric": "followers", "handle": handle,
                 "parser": "followers-v1"}
        if (measurement.get("verification") == "PROVEN"
                and calibration.get("scope") != scope):
            # 账号/解析器/口径变化（或旧 PROVEN 无 scope 凭据）：降级重计
            measurement["verification"] = "UNVERIFIED"
            calibration["downgraded_at"] = on
        if (calibration.get("scope") != scope
                or calibration.get("counted_from") is None):
            # 口径新建/变化/凭据缺失：连续计数从今天重新开始——历史有效日
            # 只留审计，不再参与升级，防止旧连续段借降级或迁移复活。
            calibration["counted_from"] = on
        counted_from = str(calibration.get("counted_from") or on)

        # 每日一计：同日全部条目均有效才算有效日；counted_from 之前的
        # 历史条目按同一规则重演但只作审计，不参与本次连续段。
        day_states: Dict[str, bool] = {}
        for check in checks:
            day = str(check.get("on") or "")
            if not day or day < counted_from:
                continue
            a = self._valid_count(check.get("auto"))
            h = self._valid_count(check.get("human"))
            ok = (a is not None and h is not None and a == h
                  and bool(check.get("match"))
                  and str(check.get("by") or "").strip()
                  and str(check.get("handle") or "") == handle)
            day_states[day] = day_states.get(day, True) and ok
        valid_days = {d for d, ok in day_states.items() if ok}

        # 连续段锚定「本次提交日」：当日无效（缺数/读数不等/冲突）则连续段
        # 归零；长期搁置后的旧连续段不能隔着缺数日复活。
        streak_days = 1 if day_states.get(on) else 0
        if streak_days:
            anchor = date.fromisoformat(on)
            while ((anchor - timedelta(days=streak_days)).isoformat()
                   in valid_days):
                streak_days += 1
        last_valid = max(valid_days) if valid_days else None

        # G-08：区分「曾经通过七日校准」与「当前读数是否可信」。
        # 一次明确冲突（当日读数无效/不一致）就要把当前读数降级，而不是等
        # 账号或解析器口径变化——否则第八天对不上，界面还显示 PROVEN。
        conflicted = measurement.get("verification") == "PROVEN" and not day_states.get(on)
        if conflicted:
            measurement["verification"] = "CONFLICTED"
            calibration["requalify_required"] = True
            calibration["conflicted_at"] = on
        elif measurement.get("verification") == "CONFLICTED" and not valid_day:
            # 连续无效日：保持降级，继续要求重新校准。
            calibration["requalify_required"] = True

        promoted = (streak_days >= 7
                    and measurement.get("verification") != "PROVEN")
        if promoted:
            measurement["verification"] = "PROVEN"
            calibration["promoted_at"] = last_valid
            calibration["requalify_required"] = False
        calibration["scope"] = scope
        calibration["streak"] = streak_days          # 兼容旧读法
        calibration["streak_days"] = streak_days
        calibration["last_valid_date"] = last_valid
        if (measurement.get("verification") == "PROVEN"
                and not calibration.get("requalify_required")):
            calibration["due"] = ""
        else:
            calibration["due"] = on
            calibration["requalify_required"] = True
        data.setdefault("history", []).append(
            {"at": on, "kind": "calibrate", "by": by,
             "note": f"{'一致' if match else '不一致'}；"
                     f"连续 {streak_days} 个有效日历日"
                     + ("；已升级 PROVEN" if promoted else "")})
        self.save(data)
        return {"on": on, "auto": auto_value, "human": followers,
                "match": bool(match), "streak": streak_days,
                "streak_days": streak_days, "valid_day": valid_day,
                "invalid_reasons": reasons, "last_valid_date": last_valid,
                "scope": scope,
                "verification": measurement.get("verification"),
                "promoted": promoted, "checks": len(checks)}
