"""grow v2 planning mixin for GrowRunV2."""
from __future__ import annotations

from .grow_v2_common import *  # noqa: F401,F403
from .grow_v2_common import (
    _belongs, _default_window, _fmt_window, _load_json, _now_utc, _today,
    _write_text,
)


class PlanningMixin:
    @staticmethod
    def policy_command(actions: List[str]) -> str:
        return ('mkt policy enable --by "$USER" --actions '
                + ",".join(sorted(actions)) + " --days 30")

    @staticmethod
    def _missing_policy(data_dir: Path, actions: List[str]) -> List[str]:
        from core.execution_policy import allows
        missing = []
        for item in actions:
            channel, action = str(item).split(":", 1)
            if not allows(Path(data_dir), channel, action, "", ""):
                missing.append(item)
        return missing

    @staticmethod
    def _account_health(data_dir: Path, account_id: str) -> Dict[str, Any]:
        if not account_id:
            return {"checked": False}
        try:
            from core.accounts import AccountRegistry
            acc = AccountRegistry().get(account_id)
        except Exception:  # noqa: BLE001 未注册账号按未检查处理
            return {"checked": False}
        health = acc.get("health") or {}
        score = float(health.get("score") or 0)
        status = str(acc.get("status") or "")
        return {"checked": True, "status": status, "score": score,
                "eligible": status == "eligible" and score >= 60}

    @staticmethod
    def _record_reading(data_dir: Path, data: Dict[str, Any], *,
                        followers: Optional[int] = None,
                        impressions: Optional[int] = None,
                        source: str = "", window: str = "") -> Dict[str, int]:
        written: Dict[str, int] = {}
        ledger = OutcomeLedger(Path(data_dir))
        campaign = data.get("id") or ""
        window = window or _today()
        if isinstance(followers, int):
            ledger.add_count(metric="x_followers", value=followers, window=window,
                             source_ref=source or "reading", approximated=True,
                             campaign=campaign)
            written["x_followers"] = followers
        if isinstance(impressions, int):
            ledger.add_count(metric="x_impressions", value=impressions, window=window,
                             source_ref=source or "reading", approximated=True,
                             campaign=campaign)
            written["x_impressions"] = impressions
        return written

    @staticmethod
    def _write_briefs(data_dir: Path, data: Dict[str, Any]) -> Path:
        supply = data.get("supply") or {}
        lines = [f"# 内容需求单 · {data['id']}", "",
                 f"目标：{data['goal'].get('name')}（{data['goal'].get('target_text')}）",
                 f"周期：{data['goal'].get('starts')} ~ {data['goal'].get('ends')}", "",
                 "运营 agent 按下面的 brief 生产内容，过审稿门后 `mkt grow stage` 入队。",
                 ""]
        for brief in supply.get("briefs") or []:
            lines += [f"## {brief['id']}（{brief['channel']}/{brief['action']}）", "",
                      f"- 每周需要：{brief.get('count_per_week')} 条",
                      f"- 写作公式：{brief.get('formula')}",
                      f"- 受众：{brief.get('audience')}",
                      f"- 长度上限：{brief.get('max_len')} 字符",
                      f"- 必须过的门：{'、'.join(brief.get('gates') or [])}",
                      f"- 纪律：{brief.get('rule')}", ""]
        return _write_text(Path(data_dir) / "grow" / data["id"] / "briefs.md",
                           "\n".join(lines))

    @staticmethod
    def _summary(data: Dict[str, Any]) -> List[str]:
        goal = data["goal"]
        strat = data["strategy"]
        primary = strat["primary"]
        quota = data["quota"]
        windows = data["windows"]
        lines = [
            f"目标：{goal.get('name')} · {goal.get('target_text')}（{goal.get('window_days')} 天）",
            f"打法：主渠道 {primary.get('platform') or primary.get('channel')}"
            f"（{'/'.join(primary.get('actions') or [])}，每周 {quota['actions_per_week']} 条）"
            + (f"＋承接 {'、'.join(s['channel'] for s in strat.get('support') or [])}"
               if strat.get("support") else ""),
            f"节奏：平均每天约 {max(1, round(quota['actions_per_week'] / 7))} 条；受众黄金窗 "
            f"{', '.join(_fmt_window(a, b) for a, b in windows.get('local') or [])}"
            f"（{windows.get('audience')}），凌晨死区不发",
            f"供给：本周需 {quota['actions_per_week']} 条，需求单已写到 "
            f"data/grow/{data['id']}/briefs.md；缺口提前 3 天报警",
            f"读数：每天自动读粉丝与曝光（UNVERIFIED，第一周人工对数后升级）；"
            "每天出日结果，每周出结果单",
            f"开闸：mkt grow arm {data['id']}（之后不需要每天操作；异常才需要裁决）",
        ]
        return lines

    def briefs(self, data_dir=None) -> List[Dict[str, Any]]:
        """内容需求单：agent 按这个生产，人也可以读。"""
        return list((self.load().get("supply") or {}).get("briefs") or [])

    @locked
    def stage(self, data_dir, items: List[Dict[str, Any]], *,
              scheduled_for: Optional[str] = None,
              channel: Optional[str] = None, action: Optional[str] = None,
              window: str = "", by: str = "agent",
              resolve_target_text: bool = False,
              strict: bool = False) -> Dict[str, Any]:
        """把内容写进按日队列（agent 供给入口）。过编辑期门禁才落盘。

        items 每项至少 {target, body}；可选 window/formula/audience。
        同一目标已在本 run 账本 committed 的，直接拒绝，避免供给时重复造内容。
        """
        data = self.load()
        data_dir = Path(data_dir)
        primary = (data.get("strategy") or {}).get("primary") or {}
        channel = channel or str(primary.get("channel") or "x")
        action = action or str((primary.get("actions") or ["reply"])[0])
        if f"{channel}:{action}" not in data.get("actions", []):
            raise GrowError(f"{channel}:{action} 不在本 run 的动作范围内")
        if channel not in (data.get("channels") or []):
            raise GrowError(f"{channel} 不在本 run 的渠道（自动执行或人工辅助） {data.get('channels')}")
        if not items:
            raise GrowError("stage 需要至少一条内容（--from 文件为空）")
        day = str(scheduled_for or _today())
        try:
            date.fromisoformat(day)
        except ValueError as exc:
            raise GrowError(f"--date 应为 YYYY-MM-DD：{day}") from exc
        name = f"{data['id']}-{day.replace('-', '')}"
        path = data_dir / "queues" / f"{name}.json"
        existing: Dict[str, Any] = {}
        if path.is_file():
            try:
                existing = _load_json(path)
            except json.JSONDecodeError as exc:
                raise GrowError(f"现有队列不是合法 JSON：{path}（{exc}）") from exc
        queue = existing or {"campaign": name, "channel": channel,
                             "action": action, "items": []}
        if queue.get("channel") != channel or queue.get("action") != action:
            name = f"{name}-{channel}-{action}"
            path = data_dir / "queues" / f"{name}.json"
            queue = (_load_json(path) if path.is_file() else
                     {"campaign": name, "channel": channel, "action": action, "items": []})
        from core import grow_content
        product_name = str((data.get("product") or {}).get("name") or "")
        kind = "reply" if action == "reply" else "post"
        committed = self._committed_targets(Ledger(data_dir / "ledger.jsonl"), data)
        committed = {self._key(k) for k in committed}
        seen = {self._key(i.get("target")) for p in self._discover_queues(data_dir, data["id"])
                for i in self._load_queue(p).get("items", [])}
        added = 0
        quality_scores: List[int] = []
        for raw in items:
            target = str((raw or {}).get("target") or "").strip()
            body = str((raw or {}).get("body") or "").strip()
            if not target or not body:
                raise GrowError(f"第 {added + 1} 条缺 target 或 body（不许空发）")
            if self._key(target) in committed:
                raise GrowError(f"目标已在本 run 发过：{target}（不要重复造内容）")
            if self._key(target) in seen:
                continue
            target_text = str(raw.get("target_text") or "")
            if not target_text and resolve_target_text and target.startswith("http"):
                try:
                    from core.grow_targets import read_tweet_text
                    target_text = read_tweet_text(target)
                except Exception:  # noqa: BLE001 读原帖失败不阻塞入队
                    target_text = ""
            koc_flag = bool(raw.get("koc"))
            formula = str(raw.get("formula") or "") or grow_content.suggest_formula(
                target_text, kind=kind, koc=koc_flag)
            check = grow_content.lint_stage_item({
                "body": body, "kind": kind,
                "target_text": target_text,
                "formula": formula}, product_name=product_name)
            if kind == "reply" and "回复里带链接" in " ".join(check["issues"]):
                raise GrowError(f"回复里不许带链接：{target}")
            if strict and (check["score"] < 55 or check.get("unknown_formula")):
                raise GrowError(
                    f"内容结构分 {check['score']} 未过严格门槛（55）："
                    + "；".join(check["issues"][:3]))
            item = {"id": f"{name}-{len(queue['items']) + 1:03d}",
                    "target": target, "body": body,
                    "scheduled_for": day, "staged_by": by,
                    "kind": kind, "formula": check["formula"],
                    "target_text": target_text,
                    "content_score": check["score"],
                    "content_issues": check["issues"][:6],
                    "author_handle": str(raw.get("author_handle") or "").lstrip("@")}
            # 三要素准入（G-03）：写了任意一项就必须写全，缺项不进可自动触达集合；
            # 一个都没写的旧手工条目 outreach_ready=None（未评估≠出局）。
            from core import outcome_layers as _ol
            item.update(_ol.outreach_admission(raw))
            if window or raw.get("window"):
                item["window"] = window or raw.get("window")
            for extra in ("audience", "brief_id", "source", "subject", "editorial_review", "fit_review"):
                if raw.get(extra):
                    item[extra] = raw[extra]
            from core import grow_fit as _fit
            author_followers = raw.get("author_followers")
            author_tier = raw.get("author_tier") or _fit.account_tier(author_followers)
            koc = raw.get("koc")
            if koc is None:
                koc = author_tier == "koc"
            item["author_followers"] = author_followers
            item["author_tier"] = author_tier
            item["author_handle"] = str(raw.get("author_handle") or "").lstrip("@")
            item["koc"] = bool(koc)
            if item["author_handle"]:
                try:
                    _fit.mark_engaged(
                        data_dir, data["id"], item["author_handle"], on=day,
                        meta={"followers": author_followers,
                              "tier": author_tier, "is_koc": bool(koc),
                              "score": check["score"]})
                except Exception:  # noqa: BLE001 名单写入失败不阻塞入队
                    pass
            data.setdefault("content_index", {})[target] = {
                "formula": check["formula"], "kind": kind,
                "window": item.get("window") or "",
                "audience": raw.get("audience") or "",
                "author_tier": author_tier, "author_followers": author_followers,
                "author_handle": item["author_handle"],
                "koc": bool(koc),
                "score": check["score"], "staged_at": day}
            quality_scores.append(int(check["score"]))
            queue["items"].append(item)
            seen.add(self._key(target))
            added += 1
        if not queue["items"]:
            return {"path": str(path), "campaign": name, "added": 0, "total": 0,
                    "supply": self._supply_state(data, data_dir, day, committed),
                    "quality": {"average": None, "low": 0, "formulas": {}}}
        from core.queue import lint_queue
        errs = lint_queue(queue, path=path)
        if errs:
            raise GrowError("队列没过编辑期门禁：" + "；".join(errs[:5]))
        _write_text(path, json.dumps(queue, ensure_ascii=False, indent=1) + "\n")
        supply = self._supply_state(data, data_dir, day, committed)
        data["supply_state"] = supply
        self.save(data)
        average = round(sum(quality_scores) / len(quality_scores), 1) if quality_scores else None
        low = [int(s) for s in quality_scores if int(s) < 55]
        formulas: Dict[str, int] = {}
        for path_item in queue.get("items") or []:
            formula = str(path_item.get("formula") or "") if isinstance(path_item, dict) else ""
            if formula:
                formulas[formula] = formulas.get(formula, 0) + 1
        return {"path": str(path), "campaign": name, "added": added,
                "total": len(queue["items"]), "supply": supply,
                "quality": {"average": average, "low": len(low),
                            "formulas": formulas}}

    @staticmethod
    def load_drafts(path) -> List[Dict[str, Any]]:
        """读取待暂存内容：JSON 数组 / {"items": [...]} / CSV（target,body 两列）。"""
        source = Path(path)
        if not source.is_file():
            raise GrowError(f"找不到内容文件：{source}")
        text = source.read_text(encoding="utf-8")
        if source.suffix.lower() == ".json":
            try:
                payload = json.loads(text)
            except json.JSONDecodeError as exc:
                raise GrowError(f"内容文件不是合法 JSON：{exc}") from exc
            if isinstance(payload, dict):
                payload = payload.get("items") or payload.get("drafts") or []
            if not isinstance(payload, list):
                raise GrowError("JSON 内容文件应为数组，或含 items 数组")
            return [dict(x) for x in payload if isinstance(x, dict)]
        rows: List[Dict[str, Any]] = []
        import csv
        for row in csv.DictReader(text.splitlines()):
            rows.append({"target": (row.get("target") or "").strip(),
                         "body": (row.get("body") or "").strip(),
                         "window": (row.get("window") or "").strip()})
        return rows

    @locked
    def _gate_rows(self, data_dir, blocking_check):
        """默认走共享 incident 扫描；显式传入的检查函数优先（测试/编排用）。"""
        if blocking_check is not None:
            return list(blocking_check() or [])
        from core import grow_incidents
        base = Path(data_dir) if data_dir else self.path.parent.parent
        return grow_incidents.blocking_incidents(base, self.path)

    @staticmethod
    def _raise_gate(rows) -> None:
        first = rows[0]
        code = str(first.get("error_code") or "REVIEW_REQUIRED")
        names = "、".join(str(row.get("event_id") or row.get("title"))
                          for row in rows[:3])
        raise GrowError(
            f"{code}：还有 {len(rows)} 条阻塞告警，不能继续：{names}"
            f"\n先处理：mkt grow incident --list（或按告警里的恢复命令执行）")

    def arm(self, *, by: str = "", data_dir=None,
            blocking_check=None) -> Dict[str, Any]:
        """显式人工开闸：必须署名 + 有效常驻授权 + 无阻塞告警。

        署名是声明式身份（谁按下这个按钮），不是强身份证明；真正的执行门
        仍是 policy/quota/pause/账本。`blocking_check` 由 runbook 注入，
        库调用不传时只做署名/状态/授权检查。
        """
        from core.execution_policy import allows, policy_path
        operator = str(by or "").strip()
        if not operator:
            raise GrowError(
                "AUTH_REQUIRED：arm 必须带 --by <operator> 署名；"
                "开闸是人的决定，Agent 不能自签")
        data = self.load()
        if data.get("status") == "draft":
            raise GrowError(
                "这个闭环还停在 draft：先补齐登录态/授权/账号身份"
                "（mkt grow doctor），再 mkt grow arm；不能先跑再补授权")
        if data.get("status") in ("paused", "needs_attention", "completed",
                                  "cancelled"):
            raise GrowError(
                f"当前状态 {data.get('status')} 不能直接开闸："
                "先 mkt grow resume（必要时先裁决未知回执）")
        health = data.get("guards", {}).get("account_health") or {}
        if health.get("checked") and not health.get("eligible"):
            raise GrowError("账号健康不达标，不能开闸（先修账号或换账号）")
        if data.get("status") not in ("ready_to_arm", "active"):
            raise GrowError(
                f"只有 ready_to_arm/未开闸的 active 能 arm；当前 {data.get('status')}")
        base = Path(data_dir) if data_dir else self.path.parent.parent
        policy_file = policy_path(base)
        if not policy_file.is_file():
            raise GrowError(
                "POLICY_DENIED：没有常驻授权，不能开闸；先人工 "
                "mkt policy enable --actions ... --by <operator>")
        try:
            policy_sha = hashlib.sha256(policy_file.read_bytes()).hexdigest()
        except OSError as exc:
            raise GrowError(f"POLICY_DENIED：授权文件读不到（{exc}）") from exc
        account = str((data.get("guards") or {}).get("account_id") or "")
        # CDP-observed mode: record which browser account is actually logged in
        # at arm time. It is informational; the action gate re-probes per send.
        try:
            from core import account_identity
            policy_obj = account_identity.load_policy(base)
            if account_identity.policy_state(policy_obj, account)["mode"] == "observed":
                proof = account_identity.observe(
                    "x", data_dir=base,
                    env={**os.environ, "MKT_CDP_IDENTITY": "1"})
                if proof is not None:
                    data["observed_account"] = {
                        "status": "observed", "channel": proof.channel,
                        "handle": proof.handle, "user_id": proof.user_id,
                        "observed_at": proof.observed_at,
                        "proof_ref": proof.source_ref,
                    }
                else:
                    data["observed_account"] = {
                        "status": "unavailable",
                        "reason": (account_identity.last_probe() or {}).get("reason"),
                    }
                self.save(data)
        except Exception as exc:  # noqa: BLE001 观测失败不阻止开闸；动作门会 fail closed
            data["observed_account"] = {"status": "error", "reason": str(exc)[:200]}
            self.save(data)
        for item in (data.get("actions") or []):
            text = str(item)
            if ":" not in text:
                continue
            channel, action = text.split(":", 1)
            if not allows(base, channel, action, account, ""):
                raise GrowError(
                    f"POLICY_DENIED：常驻授权未覆盖 {text}，或已过期/撤销；"
                    f"先人工 mkt policy enable --actions {text} --by <operator>")
        blocking = self._gate_rows(data_dir, blocking_check)
        if blocking:
            self._raise_gate(blocking)
        if data.get("go"):
            if not data.get("armed_by"):
                data["armed_by"] = operator
                data["armed_at"] = datetime.now().isoformat(timespec="seconds")
                data["armed_policy_sha256"] = policy_sha
                self.save(data)
            return data
        data["go"] = True
        data["armed_by"] = operator
        data["armed_at"] = datetime.now().isoformat(timespec="seconds")
        data["armed_policy_sha256"] = policy_sha
        if data.get("status") == "ready_to_arm":
            data["status"] = "active"
        data.setdefault("history", []).append(
            {"at": _today(), "kind": "arm", "by": operator,
             "policy_sha256": policy_sha,
             "note": "实跑已开闸；暂停闸与全部执行门照旧"})
        self.save(data)
        return data

    @locked
    def pause(self, *, reason: str = "", by: str = "") -> Dict[str, Any]:
        """一键暂停（§4.3 paused）：下一轮 tick 不再选中任何条目。"""
        data = self.load()
        if data.get("status") == "paused":
            return data
        if data.get("status") not in ("active", "needs_attention"):
            raise GrowError(
                f"当前状态 {data.get('status')} 不需要暂停："
                "还没开闸的计划可以直接结束或新建，已暂停的用 resume")
        data.setdefault("history", []).append(
            {"at": _today(), "kind": "pause", "by": by,
             "note": (reason or "人工暂停")[:300]})
        data["status"] = "paused"
        self.save(data)
        return data

    @locked
    def resume(self, *, note: str, by: str = "", data_dir=None,
               blocking_check=None) -> Dict[str, Any]:
        data = self.load()
        if data.get("status") not in ("needs_attention", "paused"):
            return data
        blocking = self._gate_rows(data_dir, blocking_check)
        if blocking:
            self._raise_gate(blocking)
        note = (note or "").strip()
        if not note:
            raise GrowError("恢复需要 --note 写清处理了什么（哪条队列、结论、谁修的）")
        data["status"] = "active"
        data.setdefault("history", []).append(
            {"at": _today(), "kind": "resume", "by": by, "note": note[:300]})
        self.save(data)
        return data
