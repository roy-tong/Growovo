"""grow v2 delivery mixin for GrowRunV2."""
from __future__ import annotations

from .grow_v2_common import *  # noqa: F401,F403
from .grow_v2_common import (
    _belongs, _default_window, _fmt_window, _load_json, _now_utc, _today,
    _write_text,
)


class DeliveryMixin:
    def _build_daily(self, data: Dict[str, Any], data_dir: Path, on: str, *,
                     committed_today: List[Dict[str, Any]],
                     today_quota: Dict[str, int],
                     readings: Dict[str, Any]) -> Dict[str, Any]:
        by_action: Dict[str, int] = self._count_by_action(committed_today)
        published = sum(by_action.values())
        planned = sum(int(v) for v in today_quota.values())
        readings = self._readings_with_fallback(data, data_dir, on, readings)
        goal = self._goal_progress(data, data_dir)
        day_telemetry = data.get("telemetry", {}).get("days", {}).get(on, {})
        counts = day_telemetry.get("counts") or {}
        guards = {
            "failed": sum(int(v.get("failed") or 0) for v in counts.values()),
            "indeterminate": sum(int(v.get("indeterminate") or 0)
                                 for v in counts.values()),
            "duplicates": sum(int(v.get("duplicates") or 0) for v in counts.values()),
            "suppressed": sum(int(v.get("suppressed") or 0) for v in counts.values()),
        }
        decisions = [d for d in data.get("decisions") or [] if d.get("on") == on]
        card = {
            "schema": "growovo.daily-card/1",
            "run": data["id"],
            "date": on,
            "goal": goal,
            "published": {"total": published, "planned": planned,
                          "by_action": by_action},
            "readings": readings or {},
            "layers": self._layers(data_dir, data, on),
            "guardrails": guards,
            "supply": data.get("supply_state") or {},
            "learning": data.get("learning") or {},
            "production": (data.get("automation") or {}).get("last_result") or {},
            "decision": {"pending": not decisions,
                         "options": ["continue", "optimize"],
                         "last": decisions[-1] if decisions else None},
            "go": bool(data.get("go")),
            "status": data.get("status"),
            "task_state": task_state.normalize("grow_v2", data.get("status")),
        }
        card["strategy"] = self._strategy_decision(data, card, data_dir)
        return card

    @staticmethod
    def _daily_business_main(card: Dict[str, Any]) -> List[str]:
        goal = card.get("goal") or {}
        published = (card.get("published") or {}).get("total", 0)
        readings = card.get("readings") or {}
        layers = card.get("layers") or {}
        l2 = layers.get("L2") or {}
        l3 = layers.get("L3") or {}
        guards = card.get("guardrails") or {}
        current = goal.get("current") if goal.get("current") is not None else "取不到"
        lines = [
            "## 业务结论",
            "",
            f"- **主目标进展**：当前 {current}；{goal.get('target_text') or goal.get('metric')}",
            f"- 已确认完成 {published} 次运营动作；这只说明执行，不代表增长或转化。",
        ]
        if any(block.get("state") == "UNKNOWN" for block in (l2, l3)):
            lines.append("- 还不能判断互动、激活或付费：相关结果尚未接入或仍需核验。")
        else:
            if l2.get("text"):
                lines.append(f"- **目标人群互动**：{l2['text']}")
            if l3.get("text"):
                lines.append(f"- **产品使用与转化**：{l3['text']}")
        lines.extend([
            "- 平台估计：曝光 %s；关注者 %s。它们用于观察变化，不证明运营动作带来了转化。" % (
                readings.get("impressions") if readings.get("impressions") is not None else "取不到",
                readings.get("followers") if readings.get("followers") is not None else "取不到"),
            "",
            "## 下一步怎么推进",
            "",
        ])
        if any(block.get("state") == "UNKNOWN" for block in (l2, l3)):
            lines.append("- 先接入互动、激活和付费结果，再判断今天的运营动作是否有效。")
        elif current == "取不到":
            lines.append("- 先补齐平台读数，再判断主目标是否改善。")
        else:
            lines.append("- 保持当前节奏，继续观察互动、激活和付费；需要优化时由负责人作出决定。")
        failed = int(guards.get("failed", 0) or 0)
        unknown = int(guards.get("indeterminate", 0) or 0)
        if failed or unknown:
            lines.extend(["", "## 需要处理的风险", "",
                          f"- 有 {failed} 次执行失败、{unknown} 次结果未知，需要人工核对后再继续。"])
        lines.append("")
        return lines

    @staticmethod
    def _strategy_decision(data: Dict[str, Any], card: Dict[str, Any], data_dir=None) -> Dict[str, Any]:
        """把日结果卡映射成策略上下文并给出只读建议。

        上下文只取显式字段，缺少观察时保留空值，缺的输入由
        `strategy_intelligence.recommend` 的 `missing_inputs` 暴露，不猜。
        建议不自动修改执行参数——`continue` / `optimize` 仍由负责人决定。
        """
        from core import strategy_intelligence
        learning = data.get("learning") or {}
        published = card.get("published") or {}
        readings = card.get("readings") or {}
        channels = sorted({
            str(key).split("/")[0]
            for key in ((data.get("quota") or {}).get("action_weights") or {})
            if key
        })
        context = {
            "intent": str(data.get("intent") or "scale"),
            "stage": str(data.get("stage") or "early"),
            "channels": channels,
            "portfolio_id": data.get("id"), "goal": card.get("goal"),
            "quality_score": learning.get("quality_score"),
            "accepted_results": learning.get("accepted_results"),
            "product_assets": list(data.get("product_assets") or []),
            "paid_allowed": data.get("paid_allowed") is True,
            "event": data.get("event"),
        }
        outcomes = {
            "actions": int(published.get("total") or 0),
            "qualified_interactions": readings.get("interactions"),
            "first_runs": readings.get("first_runs"),
            "accepted_results": context["accepted_results"],
            "second_use": learning.get("second_use"),
            "quality_score": context["quality_score"],
            "channel_stop": learning.get("channel_stop"),
        }
        decision = strategy_intelligence.recommend(context, outcomes,
                                                   with_examples=False, data=data_dir)
        request = decision["portfolio"]["request"]
        return {
            "portfolio_id": context["portfolio_id"], "strategy_context": context, "observations": outcomes,
            "last_host_plan": request["previous"], "context_basis": request["basis"],
            "selection_mode": decision["selection_mode"],
            "decision_id": decision.get("decision_id"),
            "status": decision.get("status"),
            "selected": [row.get("id") for row in decision.get("selected") or []],
            "adjustment": decision.get("adjustment"),
            "blocked_strategy": decision.get("blocked_strategy"),
            "missing_inputs": decision.get("missing_inputs") or [],
            "evidence_status": decision.get("evidence_status"),
            "basis": "日结果卡显式字段；未自动修改执行参数，由负责人决定 continue/optimize",
        }

    def _save_daily(self, data: Dict[str, Any], data_dir: Path,
                    card: Dict[str, Any]) -> None:
        cards = data.setdefault("daily_cards", [])
        cards[:] = [c for c in cards if c.get("date") != card["date"]]
        cards.append(card)
        cards.sort(key=lambda c: str(c.get("date") or ""))
        text = self.render_daily(card)
        try:
            from core.deliver import write_card
            write_card(data_dir, data["id"], "daily", card["date"], text,
                       title=f"日结果 {card['date']}")
        except Exception:  # noqa: BLE001 投递模块缺失不影响记账
            _write_text(Path(data_dir) / "grow" / data["id"] / "cards"
                        / f"daily-{card['date']}.md", text)

    def _deliver_daily(self, data: Dict[str, Any], data_dir: Path,
                       card: Dict[str, Any], *, log=print) -> None:
        text = self.render_daily(card)
        try:
            from core.deliver import deliver_card
            out = deliver_card(data_dir, data["id"], "daily", card["date"], text,
                               title=f"日结果 {data['id']} {card['date']}",
                               to=str(data.get("owner") or ""),
                               subject=f"{data['id']} 日结果 {card['date']}",
                               live=False)
            log(f"[grow] 日结果已落盘：{out.get('html') or out}")
        except Exception as exc:  # noqa: BLE001 投递失败不影响结果生成
            log(f"[grow] 日结果投递失败（已保留卡片）：{exc}")

    def _close_week(self, data: Dict[str, Any], data_dir: Path, on: str,
                    log=print) -> Optional[Dict[str, Any]]:
        windows = result_card.week_bounds(data["started"], on)
        closed = {str(c.get("week_end") or c.get("end") or "")
                  for c in data.get("result_cards") or []}
        due = None
        for week, start, end in windows:
            if end < on and end not in closed:
                due = (week, start, end)
                break
        if not due:
            return None
        week, start, end = due
        data.setdefault("telemetry", {}).setdefault("weeks", {})[start] = \
            self._week_telemetry(data, start, end)
        card = result_card.build(data_dir, data, start, end, on=on)
        card["week"] = week
        card["week_start"] = start
        card["week_end"] = end
        self._apply_adjustments(data, card, week, start, end)
        # 结算调整要出现在「下周动作」里，但不能改写本周的「计划量」：
        # 只用重算结果替换调整相关字段，三件套与计划量保持结算当刻口径。
        fresh = result_card.build(data_dir, data, start, end, on=on)
        card["adjustments"] = fresh.get("adjustments") or []
        card["next_week"] = fresh.get("next_week") or {}
        data.setdefault("result_cards", []).append(card)
        data["result_cards"].sort(key=lambda c: str(c.get("week_start") or c.get("start") or ""))
        log(f"[grow] 第 {week} 周结果单已生成：{start} ~ {end}")
        return card

    @staticmethod
    def _week_telemetry(data: Dict[str, Any], start: str, end: str) -> Dict[str, Any]:
        days = (data.get("telemetry") or {}).get("days") or {}
        out = {"failed": 0, "indeterminate": 0, "rejected": 0,
               "duplicates": 0, "suppressed": 0, "stale": 0,
               "readings_days": 0, "published": 0}
        for day, entry in days.items():
            if not (start <= day <= end):
                continue
            counts = entry.get("counts") or {}
            out["failed"] += sum(int(v.get("failed") or 0) for v in counts.values())
            out["indeterminate"] += sum(int(v.get("indeterminate") or 0)
                                        for v in counts.values())
            out["rejected"] += sum(int(v.get("rejected") or 0) for v in counts.values())
            out["stale"] += sum(int(v.get("stale") or 0) for v in counts.values())
            out["duplicates"] += sum(int(v.get("duplicates") or 0) for v in counts.values())
            out["suppressed"] += sum(int(v.get("suppressed") or 0) for v in counts.values())
            out["published"] += sum(int(v.get("published") or 0) for v in counts.values())
            if (entry.get("readings") or {}).get("followers") is not None:
                out["readings_days"] += 1
        out["account_health"] = ((data.get("guards") or {}).get("account_health") or {}).get("score")
        return out

    @staticmethod
    def _apply_adjustments(data: Dict[str, Any], card: Dict[str, Any], week: int,
                           start: str, end: str) -> None:
        plan = data.setdefault("plan", {})
        quota = data.setdefault("quota", {})
        committed = int(card["published"]["total"])
        planned = int(plan.get("actions_per_week") or quota.get("actions_per_week") or 0)
        adjustments = data.setdefault("adjustments", [])
        health = ((data.get("guards") or {}).get("account_health") or {}).get("score")
        if isinstance(health, (int, float)) and health < 60:
            old = int(plan.get("actions_per_week") or 0)
            new = max(1, round(old * 0.8))
            detail = f"账号健康 {health} < 60：先降量 20%，修好再谈加量"
            from core import strategy_gate
            try:
                # G-04：降量属于 auto_safe，可自动执行；记录改动前后策略 hash。
                strategy_gate.record_auto_reduce(
                    data, param="actions_per_week", from_value=old,
                    to_value=new, reason=detail, on=end)
            except Exception:  # noqa: BLE001 受控层失败也先降量（安全方向）
                plan["actions_per_week"] = new
                quota["actions_per_week"] = new
                adjustments.append({"on": end, "kind": "safety",
                                    "param": "actions_per_week",
                                    "from": old, "to": new,
                                    "detail": detail})
            return
        if planned and committed >= 0.9 * planned:
            old = int(plan.get("actions_per_week") or planned)
            initial = int(plan.get("initial_actions_per_week") or old)
            cap = round(SCALE_UP_CAP_RATIO * initial)
            new = min(round(old * SCALE_UP_RATIO), cap)
            if new != old:
                from core import strategy_gate
                change = {"param": "actions_per_week", "from": old, "to": new}
                adjustments.append({
                    "on": end, "kind": "proposal",
                    "param": "actions_per_week", "from": old, "to": new,
                    "detail": f"第 {week} 周完成 {committed}/{planned}"
                              f"（≥90%），建议下周计划量 {old} → {new}（上限 {cap}）；等待用户决定",
                    "requires_reapproval": True,
                    "change_sha256": strategy_gate.change_sha256(change)})
        elif planned and committed < QUOTA_ATTENTION_BELOW * planned:
            kind = "dry-run" if not data.get("go") and committed == 0 else "attention"
            adjustments.append({
                "on": end, "kind": kind,
                "detail": f"第 {week} 周完成 {committed}/{planned}："
                          + ("未开闸（dry-run），不计完成率" if kind == "dry-run"
                             else "先查供给与读数，不自动降量")})
        supply = data.get("supply_state") or {}
        if supply.get("gap"):
            adjustments.append({"on": end, "kind": "supply",
                                "detail": f"未来供给缺口 {supply['gap']} 条："
                                          "先补内容，缺口不算完成"})

    def _deliver_weekly(self, data: Dict[str, Any], data_dir: Path,
                        card: Dict[str, Any], *, deliver: bool, log=print) -> None:
        text = result_card.render(card)
        label = f"week-{card.get('week'):02d}" if card.get("week") else "week"
        try:
            from core.deliver import deliver_card
            outcome = deliver_card(data_dir, data["id"], "weekly", label, text,
                                   title=f"结果单 {data['id']} {card.get('week_start')}",
                                   to=str(data.get("owner") or ""),
                                   subject=f"{data['id']} 第 {card.get('week')} 周结果单",
                                   live=False)
            log(f"[grow] 结果单已落盘：{outcome.get('html') or outcome}")
        except Exception as exc:  # noqa: BLE001 投递失败不影响结果生成
            log(f"[grow] 结果单投递失败（已保留卡片）：{exc}")
        card["delivery"] = {"delivered": False, "mode": "local", "at": _today()}
        data["last_delivery"] = {"kind": "weekly", "week": card.get("week"),
                                 "at": _today()}

    @locked
    def decide(self, *, action: str, note: str = "", by: str = "",
               on: Optional[str] = None, dry_run: bool = False,
               data_dir=None) -> Dict[str, Any]:
        """继续 / 优化。优化走 G-04 受控层：低风险改动落地，升权改动 held。"""
        action = str(action or "").strip().lower()
        if action not in ("continue", "optimize"):
            raise GrowError("--action 只能是 continue 或 optimize")
        on = on or _today()
        data_dir = Path(data_dir) if data_dir else self.path.parent.parent
        data = self.load()
        from core import learning_ledger, learning_port, strategy_gate
        proposal = None
        changes: List[Dict[str, Any]] = []
        held: List[Dict[str, Any]] = []
        status = "no_change"
        if action == "optimize":
            proposal = self._proposal(data, data_dir, on)
            changes = list(proposal.get("changes") or [])
            evidence_hash = str(proposal.get("evidence_hash")
                                or proposal.get("evidence_id") or "")
            if proposal.get("source") == "learning":
                assessment = learning_port.assess_proposal(proposal)
                proposal["assessment"] = assessment
                if not assessment["can_optimize"]:
                    held = [self._held_change(change, assessment["next_action"])
                            for change in changes]
                    changes = []
            if dry_run:
                proposal["would_need_review"] = [
                    change for change in changes
                    if strategy_gate.classify_change(change)["requires_human_reapproval"]]
                status = "preview" if (changes or held) else "no_change"
            elif changes:
                outcome = strategy_gate.apply_changes(
                    data, changes, actor="human", by=by or "local-operator",
                    evidence_hash=evidence_hash, on=on)
                proposal["applied"] = outcome["applied"]
                held = held + list(outcome["held"])
                changes = list(outcome["applied"])
                if outcome["applied"]:
                    self._write_briefs(data_dir, data)
                    if proposal.get("evidence_id"):
                        data.setdefault("applied_learning", []).append(
                            proposal["evidence_id"])
                if outcome.get("no_op"):
                    proposal.setdefault("rationale", []).append(
                        "同一份证据已应用过：本次不重复改参数")
                if outcome["held"]:
                    proposal.setdefault("rationale", []).append(
                        "有改动需要重新人审："
                        + "、".join(sorted({str(h["change_sha256"])[:16]
                                            for h in outcome["held"]})))
                status = ("partial" if changes and held else
                          ("applied" if changes else
                           ("needs_review" if held else "no_change")))
            if not dry_run and held and not changes:
                status = "needs_review"  # 样本不足/需复审：旧策略继续跑，等决定
            proposal["held"] = held
        elif dry_run:
            proposal = {"changes": [], "rationale": ["继续当前策略，不做参数调整"]}
        decision = {"at": datetime.now().isoformat(timespec="seconds"), "on": on,
                    "action": action, "note": (note or "")[:300], "by": by,
                    "changes": changes, "held": held, "status": status,
                    "dry_run": bool(dry_run),
                    "snapshot": self._snapshot(data)}
        data.setdefault("decisions", []).append(decision)
        if not dry_run:
            self.save(data)
            learning_ledger.emit_learning_event(
                data_dir, data["id"], "decision",
                {"action": action, "status": status,
                 "applied": len(changes), "held": len(held)}, on=on)
        return {"decision": decision, "proposal": proposal}

    @staticmethod
    def _held_change(change: Dict[str, Any], reason: str) -> Dict[str, Any]:
        """把一项待批准改动整理成 decision.held 的形状。"""
        from core import strategy_gate
        info = strategy_gate.classify_change(change)
        return {"change": change, "tier": info["tier"],
                "reason_code": "REVIEW_REQUIRED", "detail": reason,
                "change_sha256": strategy_gate.change_sha256(change),
                "next_actor": "human"}

    @locked
    def approve_change(self, data_dir, change_sha256: str, *, by: str,
                       on: Optional[str] = None,
                       dry_run: bool = False) -> Dict[str, Any]:
        """人审批准当前提案里的某一项改动（按 change_sha256 定位）。"""
        from core import strategy_gate
        if not str(by or "").strip():
            raise GrowError("批准改动必须署名（--by）：机器不能替人背书")
        data = self.load()
        on = on or _today()
        proposal = self._proposal(data, Path(data_dir), on)
        hit = next((c for c in proposal.get("changes") or []
                    if strategy_gate.change_sha256(c) == change_sha256), None)
        if hit is None:
            raise GrowError(
                "这个 change_sha256 不在当前提案里：批准必须针对当前策略下的具体改动"
                "（先 mkt grow decide <id> --action optimize 看提案）")
        record = strategy_gate.approve_change(data, hit, by=by, on=on)
        if not dry_run:
            self.save(data)
        return record

    @locked
    def rollback_changes(self, data_dir, *, by: str, on: Optional[str] = None,
                         change_id: str = "", note: str = "",
                         dry_run: bool = False) -> Dict[str, Any]:
        """撤销上一次策略改动：恢复前一份策略，不撤销已发外部动作。"""
        from core import strategy_gate
        data = self.load()
        result = strategy_gate.rollback_changes(
            data, by=by, on=on or _today(), change_id=change_id, note=note)
        if result.get("rolled_back") and not dry_run:
            self.save(data)
            try:
                self._write_briefs(Path(data_dir), data)
            except Exception:  # noqa: BLE001 需求单写失败不影响回滚记账
                pass
        return result

    def list_changes(self) -> Dict[str, Any]:
        """策略改动、批准与已应用证据（只读）。"""
        from core import strategy_gate
        data = self.load()
        return {"run": data.get("id"),
                "current_hash": strategy_gate.strategy_hash(data),
                "changes": data.get("strategy_changes") or [],
                "approvals": data.get("change_approvals") or [],
                "applied_evidence": data.get("applied_evidence") or []}

    def _snapshot(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return {"plan": int((data.get("plan") or {}).get("actions_per_week") or 0),
                "supply": data.get("supply_state") or {},
                "status": data.get("status"),
                "go": bool(data.get("go"))}

    def _proposal(self, data: Dict[str, Any], data_dir: Path, on: str) -> Dict[str, Any]:
        from core.learning_ledger import latest_proposal
        learning = latest_proposal(data_dir, data.get("id") or "")
        if learning.get("changes"):
            evidence_id = hashlib.sha256(json.dumps(
                {k: learning.get(k) for k in ("changes", "sample", "buckets")},
                sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if evidence_id in data.get("applied_learning", []):
                return {"on": on, "changes": [], "source": "learning",
                        "rationale": ["这批证据的调整已应用；等待新的业务反馈"]}
            return {"on": on, "changes": learning["changes"],
                    "evidence_id": evidence_id, "evidence_hash": evidence_id,
                    "sample": learning.get("sample"),
                    "min_sample_declared": learning.get("min_sample_declared"),
                    "review_required": learning.get("review_required"),
                    "review_reasons": learning.get("review_reasons"),
                    "rationale": [learning.get("recommendation", "")],
                    "observed": {"sample": learning.get("sample"),
                                 "buckets": learning.get("buckets")},
                    "rollback": {"content": "恢复原配比"}, "source": "learning"}
        plan = int((data.get("quota") or {}).get("actions_per_week") or 0)
        initial = int((data.get("quota") or {}).get("initial_actions_per_week") or plan or 1)
        supply = self._supply_state(data, data_dir, on,
                                    self._committed_targets(
                                        Ledger(data_dir / "ledger.jsonl"), data))
        staged = int(supply.get("staged") or 0)
        window_days = int((data.get("supply") or {}).get("min_cover_days") or 3)
        daily_quota = max(1, sum((data.get("quota", {}).get("daily_preview", {})
                                  .get(on, {}) or {"reply": 1}).values()))
        projected = int(round(staged / max(1, window_days) * 7)) if staged else 0
        committed_week = self._committed_in_range(data_dir, data, on, days=7)
        completion = committed_week / plan if plan else 0
        old = plan
        target = plan
        rationale: List[str] = []
        if projected < plan:
            target = max(1, projected)
            rationale.append(f"未来 {window_days} 天只有 {staged} 条内容（折合每周约 "
                             f"{projected} 条），低于计划 {plan}；先降计划对齐供给")
        elif completion >= 0.9:
            cap = round(SCALE_UP_CAP_RATIO * initial)
            target = min(cap, max(plan, round(plan * SCALE_UP_RATIO)))
            rationale.append(f"近 7 天完成率 {completion:.0%}（{committed_week}/{plan}），"
                             f"按规则加量到 {target}（上限 {cap}）")
        elif completion < QUOTA_ATTENTION_BELOW:
            target = max(1, round(plan * 0.9))
            rationale.append(f"近 7 天完成率 {completion:.0%}（{committed_week}/{plan}），"
                             f"先降 10% 找原因（{plan} → {target}）")
        else:
            rationale.append(f"近 7 天完成率 {completion:.0%}，介于 50%–90%，维持计划")
        changes = []
        if target != old:
            changes.append({"param": "actions_per_week", "from": old, "to": target,
                            "rollback": old,
                            "detail": f"周计划 {old} → {target}"})
        observed = {"committed_7d": committed_week, "plan": plan,
                    "staged": staged, "projected_weekly": projected,
                    "completion": round(completion, 3)}
        evidence_hash = hashlib.sha256(json.dumps(
            {"source": "quota", "observed": observed, "changes": changes},
            sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return {"on": on, "changes": changes, "rationale": rationale,
                "observed": observed, "evidence_hash": evidence_hash,
                "rollback": {"actions_per_week": old}}

    def _committed_in_range(self, data_dir: Path, data: Dict[str, Any], on: str,
                            days: int) -> int:
        start = (date.fromisoformat(on) - timedelta(days=days - 1)).isoformat()
        ledger = Ledger(Path(data_dir) / "ledger.jsonl")
        n = 0
        for rec in ledger.all():
            if rec.get("result") != "committed":
                continue
            if not _belongs(str(rec.get("campaign") or ""), data["id"]):
                continue
            day = str(rec.get("ts") or "")[:10]
            if start <= day <= on:
                n += 1
        return n

    @staticmethod
    def _goal_progress(data: Dict[str, Any], data_dir: Path) -> Dict[str, Any]:
        from core.attribution import OutcomeLedger as OL
        metric = (data.get("goal") or {}).get("metric")
        goal = data.get("goal") or {}
        if metric != "followers":
            return {"metric": metric, "current": None,
                    "note": "该指标暂无自动读数通道，人工核对后入账"}
        by_day = {}
        for rec in OL(Path(data_dir)).records(campaign=data.get("id")):
            if rec.get("kind") != "count" or rec.get("metric") != "x_followers":
                continue
            day = str(rec.get("window") or "")
            if day and day not in by_day:
                by_day[day] = int(rec.get("value") or 0)
        current = list(dict(sorted(by_day.items())).values())[-1] if by_day else None
        baseline = goal.get("baseline")
        target = goal.get("target")
        progress = None
        if isinstance(current, int) and isinstance(target, (int, float)) and target:
            if goal.get("target_kind") == "delta":
                if isinstance(baseline, (int, float)):
                    progress = round((current - baseline) / target * 100, 1)
            elif isinstance(baseline, (int, float)) and target > baseline:
                progress = round((current - baseline) / (target - baseline) * 100, 1)
        return {"metric": metric, "current": current, "baseline": baseline,
                "target": target, "target_kind": goal.get("target_kind"),
                "target_text": goal.get("target_text"), "progress": progress,
                "note": "" if current is not None else "还没有关注者读数（先跑 mkt x stats）"}

    def _measurement_projection(self, data):
        """G-08: 当前读数可信度与重新校准要求（status 必须能看见）。

        PROVEN 只覆盖 metric+handle+parser+时期；一次明确冲突把它降级为
        CONFLICTED 并要求重新校准，但历史 promoted_at 保留。
        """
        measurement = data.get("measurement") or {}
        calibration = measurement.get("calibration") or {}
        verification = str(measurement.get("verification") or "UNVERIFIED")
        requalify = bool(calibration.get("requalify_required"))
        due = str(calibration.get("due") or "")
        if verification == "PROVEN" and not requalify:
            text = "读数已通过七日校准（PROVEN），仅覆盖该指标与该账号"
            action = ""
        elif verification == "CONFLICTED":
            text = ("读数与人工对数冲突，当前可信度降级为 CONFLICTED"
                    "（曾在 %s 通过七日校准）" % (calibration.get("promoted_at") or "—"))
            action = "重新校准：对不上的一天不复用旧结论；due %s" % (due or "立即")
        else:
            text = "读数尚未通过七日校准（UNVERIFIED）：只作参考，不当已证明准确"
            action = "继续每日人工对数，届满七日再升级（due %s）" % (due or "今天")
        return {"verification": verification,
                "requalify_required": requalify,
                "due": due or None,
                "promoted_at": calibration.get("promoted_at"),
                "conflicted_at": calibration.get("conflicted_at"),
                "streak_days": calibration.get("streak_days"),
                "handle": measurement.get("handle"),
                "text": text,
                "next_required_action": action}
