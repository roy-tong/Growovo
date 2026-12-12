"""grow v2 execution mixin for GrowRunV2."""
from __future__ import annotations

from .grow_v2_common import *  # noqa: F401,F403
from .grow_v2_common import (
    _belongs, _default_window, _fmt_window, _load_json, _now_utc, _today,
    _write_text,
)


class ExecutionMixin:
    def _read_once(self, data: Dict[str, Any], data_dir: Path, on: str,
                   reader: Optional[Callable[..., Any]]) -> Dict[str, Any]:
        day = data.setdefault("telemetry", {}).setdefault("days", {}).setdefault(on, {})
        existing = day.get("readings") or {}
        # 成功读数当天只读一次；失败最多重试 3 次，避免早间 Chrome 未醒就整天没数
        if existing and (not existing.get("error")
                         or int(existing.get("attempts") or 1) >= 3):
            return existing
        attempts = int((existing or {}).get("attempts") or 0) + 1
        result: Dict[str, Any] = {"at": datetime.now().isoformat(timespec="seconds"),
                                  "attempts": attempts}
        if reader is False:
            result["skipped"] = True
            day["readings"] = result
            return result
        try:
            if reader is None:
                readings = data.get("measurement", {}).get("readers") or []
                handle = next((str(r.get("handle") or "") for r in readings
                               if r.get("metric") == "x_followers"), "")
                if not handle:
                    raise GrowError("没有配置读数账号 handle（launch 时加 --handle）")
                from channels.x import read_stats
                stats = read_stats.read(handle, Path(data_dir) / "shots" / "x-stats",
                                        data_dir=Path(data_dir))
                result["followers"] = stats.get("followers")
                result["impressions"] = stats.get("impressions_yesterday")
                result["source"] = stats.get("saved", "")
                self._record_reading(data_dir, data,
                                     followers=result.get("followers"),
                                     impressions=result.get("impressions"),
                                     source=str(result.get("source") or ""),
                                     window=on)
            else:
                got = reader(on) or {}
                result.update({"followers": got.get("followers"),
                               "impressions": got.get("impressions"),
                               "source": got.get("source", "injected-reader")})
                self._record_reading(data_dir, data,
                                     followers=result.get("followers"),
                                     impressions=result.get("impressions"),
                                     source=str(result.get("source") or ""),
                                     window=on)
        except Exception as exc:  # noqa: BLE001 传感器失败只降级，不停闭环
            err_text = " ".join(str(exc).split())
            result["error"] = f"{type(exc).__name__}: {err_text}"[:200]
        day["readings"] = result
        return result

    def produce(self, data_dir, **kwargs):
        from core.grow_lock import run_lock
        from core.grow_agent import produce
        with run_lock(self.path):
            return produce(self, data_dir, **kwargs)

    def configure_agent(self, *, enabled=True):
        from core.grow_agent import executable
        from core.grow_lock import run_lock
        if enabled and not executable():
            raise GrowError("找不到 Codex CLI：设置 GROWOVO_CODEX_BIN")
        with run_lock(self.path):
            data = self.load()
            data.setdefault("automation", {}).update(enabled=enabled, provider="codex")
            if enabled:
                data.setdefault("supply", {})["min_cover_days"] = 1
            self.save(data)
        return data["automation"]

    def tick(self, data_dir, **kwargs):
        from core.grow_lock import run_lock, BusyRun
        try:
            with run_lock(self.path):
                return self._tick(data_dir, **kwargs)
        except BusyRun:
            return {"run": self.load()["id"], "skipped": "busy", "ran": []}

    def _tick(self, data_dir, *, on: Optional[str] = None,
             runner: Optional[Callable[..., Any]] = None,
             reader: Optional[Callable[..., Any]] = None,
             metrics_reader: Optional[Callable[..., Any]] = None,
             content_writer=None, discover=None,
             now: Optional[datetime] = None,
             deliver: bool = False, legacy_cdp: bool = False,
             log: Callable[..., Any] = print) -> Dict[str, Any]:
        data_dir = Path(data_dir)
        on = on or _today()
        now = now or _now_utc()
        data = self.load()
        if data.get("status") != "active":
            return {"run": data["id"], "skipped": data.get("status"), "ran": []}
        if is_paused(data_dir):
            data.setdefault("history", []).append(
                {"at": on, "kind": "skip", "reason": "paused"})
            self.save(data)
            return {"run": data["id"], "skipped": "paused", "ran": []}

        end = (data.get("goal") or {}).get("ends")
        if on < data["started"]:
            return {"run": data["id"], "skipped": "not_started", "ran": []}
        if end and on > end:
            weekly = self._close_week(data, data_dir, on, log=log)
            data["status"] = "completed"
            self.save(data)
            return {"run": data["id"], "skipped": "goal_window_ended", "ran": [], "weekly": weekly}
        production = None
        if (data.get("automation") or {}).get("enabled") and (content_writer is not None or
                (data.get("go") and runner is None)):
            from core.grow_agent import produce
            try:
                production = produce(self, data_dir, on=on, writer=content_writer, discover=discover)
            except Exception as exc:
                production = {"added": 0, "error": str(exc)[:300]}
                log(f"[grow] 自动供给失败：{exc}")
            data = self.load()
            data.setdefault("automation", {})["last_result"] = production
        self._heartbeat(data, on=on, ok=True)
        readings = self._read_once(data, data_dir, on, reader)
        injected_runner = runner is not None

        if runner is None:
            from core.queue_runner import run_queue as runner  # noqa: E731
        from core.queue_runner import rejection_kind

        ledger = Ledger(data_dir / "ledger.jsonl")
        committed_today = self._committed_today(ledger, data, on)
        committed_targets = self._committed_targets(ledger, data)
        committed_targets |= self._suppressed_targets(data_dir)
        week_start = gs.week_start_of(on, data["started"])
        quota = data.get("quota") or {}
        daily = gs.split_week(int(quota.get("actions_per_week") or 0), week_start,
                              quota.get("action_weights"))
        today_quota = daily.get(on, {})
        done_by_action = self._count_by_action(committed_today)
        sent: Dict[str, int] = {}
        ran: List[Dict[str, Any]] = []
        needs_attention = False
        default_window = _default_window(data)

        for queue_path in self._discover_queues(data_dir, data["id"]):
            q = self._load_queue(queue_path)
            channel = str(q.get("channel") or "")
            action = str(q.get("action") or "")
            action_quota = int(today_quota.get(f"{channel}:{action}",
                                               today_quota.get(action, 0)))
            left = action_quota - int(done_by_action.get(action, 0)) \
                - int(sent.get(action, 0))
            marker = f"{on}T{now.strftime('%H')}"
            if data.get("last_queue_run", {}).get(str(queue_path)) == marker:
                continue
            if left <= 0:
                ran.append({"queue": str(queue_path), "records": 0,
                            "note": f"{channel}/{action} 今日配额已满（{action_quota}），顺延"})
                data.setdefault("last_queue_run", {})[str(queue_path)] = marker
                continue
            stale = self._count_stale(q, on=on,
                                      committed_targets=committed_targets)
            candidates = self._select_items(
                q, on=on, now=now, default_window=default_window,
                committed_targets=committed_targets, limit=left,
                audience_tz=str((data.get("windows") or {}).get("iana") or ""))
            if not candidates:
                note = "没有到期且窗口内的条目（留到下个 tick）"
                if stale:
                    note += f"；另有 {stale} 条过期未发"
                ran.append({"queue": str(queue_path), "records": 0,
                            "note": note, "stale": stale})
                continue
            records: List[Dict[str, Any]] = []
            err = None
            try:
                records = list(runner(
                    queue_path, data_dir=data_dir, go=bool(data.get("go")),
                    routine=True, legacy_cdp=legacy_cdp,
                    account=str((data.get("guards") or {}).get("account_id") or ""),
                    continue_on_duplicate=True, only_ids=[c["id"] for c in candidates],
                    interval_seconds=tuple((data.get("quota") or {}).get("interval_seconds") or ()) or None,
                    operator=f"grow:{data['id']}", run_id=str(data["id"]),
                    log=log) or [])
            except Exception as exc:  # noqa: BLE001 队列级失败不吞
                err = f"{type(exc).__name__}: {exc}"[:300]
            results = [str(r.get("result") or "") for r in records if isinstance(r, dict)]
            dup = [r for r in records if isinstance(r, dict)
                   and rejection_kind(r) == "duplicate"]
            suppressed = [r for r in records if isinstance(r, dict)
                          and (r.get("result") == "suppressed"
                               or rejection_kind(r) == "suppression")]
            blocking = [r for r in records if isinstance(r, dict)
                        and (r.get("result") in ("failed", "indeterminate")
                             or (r.get("result") == "rejected"
                                 and rejection_kind(r) == "other"))]
            published = sum(1 for r in results if r == "committed")
            failed_n = sum(1 for r in results if r == "failed")
            indeterminate_n = sum(1 for r in results if r == "indeterminate")
            rejected_n = sum(1 for r in results if r == "rejected")
            entry = {"queue": str(queue_path), "records": len(records),
                     "results": results, "published": published,
                     "duplicates": len(dup), "suppressed": len(suppressed),
                     "stale": stale, "go": bool(data.get("go"))}
            if stale:
                entry["note"] = f"另有 {stale} 条过期未发"
            sent[action] = sent.get(action, 0) + published + len(dup) + len(suppressed)
            self._record_day_telemetry(data, on, action=action, published=published,
                                       duplicates=len(dup), suppressed=len(suppressed),
                                       failed=failed_n,
                                       indeterminate=indeterminate_n,
                                       rejected=rejected_n)
            if err:
                entry["error"] = err
                needs_attention = True
            elif blocking:
                detail = str(blocking[0].get("detail") or "")[:120]
                entry["error"] = "存在未知/失败/被拒结果，需要人工裁决" + (
                    f"：{detail}" if detail else "")
                needs_attention = True
            if dup:
                entry["note"] = f"{len(dup)} 条此前已发过，未重复发送"
            ran.append(entry)
            # 队列级错误（如身份门禁/锁失败）发生在发送之前时，不占用本小时的
            # marker；否则一次可修复的错误会把整小时的重试挡在门外。
            # 未知/失败结果（blocking）仍写 marker 并停车，防止自动重发。
            if not err:
                data.setdefault("last_queue_run", {})[str(queue_path)] = marker
            if needs_attention:
                break

        committed_targets = self._committed_targets(ledger, data)
        committed_today = self._committed_today(ledger, data, on)
        if not injected_runner:
            try:
                self._resolve_post_urls(data, data_dir, on, log=log)
            except Exception as exc:  # noqa: BLE001 URL 解析失败不影响闭环
                log(f"[grow] 解析自己帖子 URL 失败：{exc}")
        # Daily learning is part of the loop, with no external reads in dry-run/tests.
        if metrics_reader is not None or (data.get("go") and not injected_runner):
            from core import learning_ledger, learning_port
            try:
                collected = self.metrics(data_dir, on=on, reader=metrics_reader, _data=data)
                learning = learning_port.run_learning_analysis(data_dir, data["id"], data)
                learning["on"] = on
                learning["collection"] = {k: v for k, v in collected.items() if k != "items"}
                learning_ledger.write_learning(data_dir, data["id"], learning, on=on)
                learning_ledger.emit_learning_event(
                    data_dir, data["id"], "tick_learning",
                    {"sample": learning.get("sample", 0),
                     "analysis_mode": learning.get("analysis_mode", "")}, on=on)
                data["learning"] = learning
            except Exception as exc:
                data["learning"] = {"on": on, "changes": [],
                                    "recommendation": "指标采集失败，保持当前策略并重试",
                                    "error": str(exc)[:300]}
                log(f"[grow] 复盘读数失败：{exc}")
        data["supply_state"] = self._supply_state(data, data_dir, on, committed_targets)
        card = self._build_daily(data, data_dir, on,
                                 committed_today=committed_today,
                                 today_quota=today_quota, readings=readings)
        self._save_daily(data, data_dir, card)
        if deliver:
            self._deliver_daily(data, data_dir, card, log=log)
        due_card = None
        weekly = self._close_week(data, data_dir, on, log=log)
        if weekly:
            due_card = weekly
            self._deliver_weekly(data, data_dir, weekly, deliver=deliver, log=log)

        if needs_attention:
            data["status"] = "needs_attention"
            data.setdefault("history", []).append(
                {"at": on, "kind": "tick",
                 "note": "有队列需要人工处理，循环暂停"})
        else:
            data.setdefault("history", []).append(
                {"at": on, "kind": "tick", "ran": len(ran),
                 "published": sum(int(r.get("published") or 0) for r in ran)})
        self._heartbeat(data, on=on, ok=not needs_attention)
        self.save(data)
        return {"run": data["id"], "on": on, "ran": ran, "daily": card,
                "weekly": weekly, "readings": readings,
                "status": data["status"], "supply": data["supply_state"], "production": production}

    def _resolve_post_urls(self, data: Dict[str, Any], data_dir: Path, on: str,
                           *, limit: int = 3, log=print) -> int:
        """对今天新 committed 的 X 帖子解析「我们自己的 URL」，供指标采集。"""
        from core import learning_ledger
        post_urls = data.setdefault("post_urls", {})
        readers = (data.get("measurement") or {}).get("readers") or []
        handle = next((str(r.get("handle") or "") for r in readers
                       if r.get("handle")), "")
        if not handle:
            return 0
        bodies = {}
        for path in self._discover_queues(data_dir, data["id"]):
            for item in (self._load_queue(path).get("items") or []):
                if isinstance(item, dict) and item.get("target"):
                    bodies[self._key(str(item["target"]))] = str(item.get("body") or "")
        ledger = Ledger(Path(data_dir) / "ledger.jsonl")
        resolved = 0
        for rec in ledger.all():
            if resolved >= limit:
                break
            if rec.get("result") != "committed" or rec.get("channel") != "x":
                continue
            if not _belongs(str(rec.get("campaign") or ""), data["id"]):
                continue
            if str(rec.get("ts") or "")[:10] != on:
                continue
            key = self._key(str(rec.get("target") or ""))
            if not key or key in post_urls:
                continue
            body = bodies.get(key) or ""
            if not body:
                continue
            lookup = f"https://x.com/{handle}" if rec.get("action") == "publish" else key
            found = learning_ledger.resolve_post_url(
                lookup, body, handle, log=log)
            if found:
                post_urls[key] = found
                resolved += 1
                log(f"[grow] 已记录自己的帖子 URL：{found}")
        return resolved

    @staticmethod
    def _key(target: str) -> str:
        return str(target or "").removeprefix("tweet:").strip()

    @staticmethod
    def _heartbeat(data: Dict[str, Any], *, on: str, ok: bool) -> None:
        try:
            from core.grow_ops import stamp_heartbeat
            stamp_heartbeat(data, at=_now_utc().isoformat(timespec="seconds"),
                            interval_minutes=int((data.get("heartbeat") or {}).get(
                                "interval_minutes") or HEARTBEAT_DEFAULT), ok=ok)
        except Exception:  # noqa: BLE001 心跳模块缺失时退化，不影响闭环
            data["heartbeat"] = {"last_tick": datetime.now().isoformat(timespec="seconds"),
                                 "interval_minutes": HEARTBEAT_DEFAULT, "ok": ok}

    @staticmethod
    def _load_queue(path: Path) -> Dict[str, Any]:
        try:
            return _load_json(path)
        except (json.JSONDecodeError, OSError):
            return {}

    @staticmethod
    def _discover_queues(data_dir: Path, run_id: str) -> List[Path]:
        directory = Path(data_dir) / "queues"
        if not directory.is_dir():
            return []
        return sorted(p for p in directory.glob(f"{run_id}-*.json") if p.is_file())

    @staticmethod
    def _committed_today(ledger: Ledger, data: Dict[str, Any], on: str) -> List[Dict[str, Any]]:
        out = []
        for rec in ledger.all():
            if rec.get("result") != "committed":
                continue
            if not _belongs(str(rec.get("campaign") or ""), data["id"]):
                continue
            if str(rec.get("ts") or "")[:10] != on:
                continue
            out.append(rec)
        return out

    @staticmethod
    def _committed_targets(ledger: Ledger, data: Dict[str, Any]) -> set:
        out = set()
        for rec in ledger.all():
            if rec.get("result") != "committed":
                continue
            if not _belongs(str(rec.get("campaign") or ""), data["id"]):
                continue
            if rec.get("target"):
                out.add(str(rec["target"]))
            if rec.get("ref"):
                out.add(str(rec["ref"]))
        return out

    @staticmethod
    def _suppressed_targets(data_dir: Path) -> set:
        from core.gates import load_suppressions
        try:
            return {str(x) for x in load_suppressions(Path(data_dir))}
        except Exception:  # noqa: BLE001 抑制源坏了由发送门禁 fail-closed，不在选条目处放大
            return set()

    @staticmethod
    def _count_by_action(records: List[Dict[str, Any]]) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for rec in records:
            act = str(rec.get("action") or "")
            out[act] = out.get(act, 0) + 1
        return out

    @staticmethod
    def _count_stale(queue: Dict[str, Any], *, on: str,
                     committed_targets: set) -> int:
        """统计过期未发（scheduled_for 早于今天-STALE_DAYS 且未发）。"""
        oldest = (date.fromisoformat(on)
                  - timedelta(days=STALE_DAYS)).isoformat()
        count = 0
        for item in queue.get("items") or []:
            if not isinstance(item, dict):
                continue
            key = str(item.get("target") or item.get("id") or "")
            if key and key in committed_targets:
                continue
            scheduled = str(item.get("scheduled_for") or on)
            if scheduled < oldest:
                count += 1
        return count

    @staticmethod
    def _select_items(queue: Dict[str, Any], *, on: str, now: datetime,
                      default_window: str, committed_targets: set,
                      limit: int, max_lateness_days: int = 2,
                      audience_tz: str = "") -> List[Dict[str, Any]]:
        from core import outcome_layers as _ol
        selected = []
        oldest = (date.fromisoformat(on)
                  - timedelta(days=max(0, int(max_lateness_days)))).isoformat()
        for item in queue.get("items") or []:
            if not isinstance(item, dict):
                continue
            key = str(item.get("target") or item.get("id") or "")
            if key and key in committed_targets:
                continue
            scheduled = str(item.get("scheduled_for") or on)
            if scheduled < oldest:
                continue  # 过期内容不再发：宁可少发，不补发陈旧回复
            # 三要素不全的条目不进可自动触达集合；旧条目未评估（None）照旧放行。
            if not _ol.is_outreach_ready(item):
                continue
            window = item.get("window") or default_window
            probe = dict(item)
            probe.setdefault("window", window)
            # 窗口按 RunSpec 的 IANA 时区算；没给 IANA 时保持旧固定偏移口径。
            if not gs.item_due(probe, today=on, now_utc=now,
                               iana=audience_tz or None):
                continue
            selected.append(item)
            if len(selected) >= max(0, int(limit)):
                break
        return selected

    @staticmethod
    def _record_day_telemetry(data: Dict[str, Any], on: str, *, action: str,
                              published: int, duplicates: int, suppressed: int,
                              failed: int = 0, indeterminate: int = 0,
                              rejected: int = 0, stale: int = 0) -> None:
        day = data.setdefault("telemetry", {}).setdefault("days", {}).setdefault(on, {})
        counts = day.setdefault("counts", {})
        bucket = counts.setdefault(action or "?", {
            "published": 0, "duplicates": 0, "suppressed": 0,
            "failed": 0, "indeterminate": 0, "rejected": 0, "stale": 0})
        bucket["published"] += int(published)
        bucket["duplicates"] += int(duplicates)
        bucket["suppressed"] += int(suppressed)
        bucket["failed"] += int(failed)
        bucket["indeterminate"] += int(indeterminate)
        bucket["rejected"] += int(rejected)
        bucket["stale"] += int(stale)

    def _supply_state(self, data: Dict[str, Any], data_dir: Path, on: str,
                      committed_targets: set) -> Dict[str, Any]:
        queues = []
        for path in self._discover_queues(data_dir, data["id"]):
            queues.append({"path": str(path), "queue": self._load_queue(path)})
        week_start = gs.week_start_of(on, data["started"])
        daily = gs.split_week(int(data["quota"]["actions_per_week"]), week_start,
                              data["quota"].get("action_weights"))
        daily_quota = max(1, sum(daily.get(on, {}).values()) or 1)
        state = gs.supply_status(queues, today=on, days=int(
            (data.get("supply") or {}).get("min_cover_days") or 3),
            daily_quota=daily_quota, committed_targets=committed_targets)
        state["week_plan"] = int(data["quota"]["actions_per_week"])
        return state

    def daily(self, data_dir, *, on: Optional[str] = None,
              reader: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
        """生成（或重放）某天的日结果卡；不发送。"""
        data_dir = Path(data_dir)
        on = on or _today()
        data = self.load()
        if reader is not None:
            self._read_once(data, data_dir, on, reader)
        ledger = Ledger(data_dir / "ledger.jsonl")
        committed_today = self._committed_today(ledger, data, on)
        week_start = gs.week_start_of(on, data["started"])
        daily = gs.split_week(int(data["quota"]["actions_per_week"]), week_start,
                              data["quota"].get("action_weights"))
        card = self._build_daily(data, data_dir, on,
                                 committed_today=committed_today,
                                 today_quota=daily.get(on, {}),
                                 readings=(data.get("telemetry", {})
                                           .get("days", {}).get(on, {})
                                           .get("readings") or {}))
        # G-05：日卡与 growth-service、夜间波次共用同一运行关联契约。
        from core.runtime import RunContext
        card["correlation"] = RunContext.create(
            data_dir, str(data["id"]), str(on)).correlation()
        self.save(data)
        return card

    @staticmethod
    def _readings_with_fallback(data: Dict[str, Any], data_dir: Path, on: str,
                                readings: Dict[str, Any]) -> Dict[str, Any]:
        """读数缺项时回落到 outcome 计数快照（G-03）。

        平台读数可能因为传感器没跑而缺，但同一份账里可能已经有当天/更早的
        x_followers/x_impressions 计数。回落值仍标 approximated；取不到就保持
        取不到，不填 0。"""
        out = dict(readings or {})
        if out.get("followers") is not None and out.get("impressions") is not None:
            return out
        from core.attribution import OutcomeLedger
        latest: Dict[str, tuple] = {}
        for rec in OutcomeLedger(Path(data_dir)).records():
            if rec.get("kind") != "count":
                continue
            campaign = str(rec.get("campaign") or "")
            # 只认本 run 或无 campaign 的读数；别的 run 的读数不能借来用。
            if campaign and not _belongs(campaign, str(data.get("id") or "")):
                continue
            metric = str(rec.get("metric") or "")
            window = str(rec.get("window") or "")
            if metric not in ("x_followers", "x_impressions") or not window:
                continue
            if window > on:  # 未来/更晚的读数不能提前用
                continue
            prev = latest.get(metric)
            if prev is None or window > prev[0]:
                latest[metric] = (window, int(rec.get("value") or 0))
        filled = []
        for metric, key in (("x_followers", "followers"),
                            ("x_impressions", "impressions")):
            if out.get(key) is not None or metric not in latest:
                continue
            out[key] = latest[metric][1]
            out.setdefault("%s_window" % key, latest[metric][0])
            filled.append(key)
        if filled:
            out.setdefault("source", "outcomes/events.jsonl")
            out["approximated"] = True
            out["fallback"] = "计数快照（%s）" % "、".join(filled)
        return out

    @staticmethod
    def _layers(data_dir: Path, data: Dict[str, Any], on: str) -> Dict[str, Any]:
        """日卡里的三层视图：窗口取本自然周 Start～当天；读不到就标 UNKNOWN。"""
        from core import outcome_layers
        week_start = gs.week_start_of(on, data["started"])
        try:
            return outcome_layers.layer_summary(
                data_dir, run_id=data["id"],
                window={"start": week_start, "end": on})
        except Exception as exc:  # noqa: BLE001 账本坏了不能把日卡变成 0 结果
            return outcome_layers.unknown_summary(
                "三层账本读取失败：%s: %s" % (type(exc).__name__, exc))
