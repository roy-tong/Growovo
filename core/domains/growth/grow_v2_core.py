"""grow v2 core mixin for GrowRunV2."""
from __future__ import annotations

from .grow_v2_common import *  # noqa: F401,F403
from .grow_v2_common import (
    _belongs, _default_window, _fmt_window, _load_json, _now_utc, _today,
    _write_text,
)


class CoreMixin:
    def load(self) -> Dict[str, Any]:
        if not self.path.exists():
            raise FileNotFoundError(f"没有这个闭环执行记录：{self.path}")
        data = _load_json(self.path)
        if data.get("schema") != SCHEMA:
            raise GrowError(f"{self.path} 不是 v2 闭环（schema={data.get('schema')!r}）")
        return data

    def save(self, data: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False,
                                         encoding="utf-8") as fh:
            temporary = Path(fh.name)
            try:
                fh.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)

    @classmethod
    def launch(cls, path, *, run_id: str, facts_path: str, goal_id: str,
               channels: List[str], target: Optional[float] = None,
               window_days: Optional[int] = None, actions_per_week: int = 20,
               started: Optional[str] = None, owner: str = "", account: str = "",
               handle: str = "", audience: str = gs.DEFAULT_AUDIENCE,
               actions: Optional[List[str]] = None,
               data_dir, probe: Optional[Callable[..., Any]] = None,
               skip_probe: bool = False) -> Dict[str, Any]:
        """预检 + 编译 + 落盘。返回 {run, summary, missing_policy, warnings}。"""
        data_dir = Path(data_dir)
        facts_file = Path(facts_path).expanduser().resolve()
        if not facts_file.is_file():
            raise GrowError(f"找不到产品事实包：{facts_file}")
        try:
            facts = _load_json(facts_file)
        except json.JSONDecodeError as exc:
            raise GrowError(f"事实包不是合法 JSON：{exc}") from exc
        started = started or _today()
        try:
            spec = compile_run(run_id=run_id, facts=facts, goal_id=goal_id,
                               channels=channels, target=target,
                               window_days=window_days,
                               actions_per_week=actions_per_week,
                               started=started, owner=owner, account=account,
                               handle=handle, audience=audience,
                               actions=actions, data_dir=data_dir)
        except CompileError as exc:
            raise GrowError(f"策略编译失败：{exc}",
                            payload=getattr(exc, "payload", None)) from exc
        except Exception as exc:  # goal 库的 GoalError 等统一带上上下文
            raise GrowError(f"策略编译失败：{exc}") from exc
        spec["facts_ref"] = str(facts_file)

        missing = cls._missing_policy(data_dir, spec["actions"])
        warnings: List[str] = list(spec.get("warnings") or [])
        if missing:
            raise GrowError(
                "常驻授权未覆盖本 run 的动作：" + "、".join(missing)
                + f"\n先人工执行：{cls.policy_command(spec['actions'])}")
        policy = {}
        try:
            from core.execution_policy import get_policy
            policy = get_policy(data_dir) or {}
        except Exception:  # noqa: BLE001 授权范围检查失败由执行门禁兜底
            policy = {}
        allowed = [str(a) for a in (policy.get("allow_actions")
                                    or policy.get("actions") or [])]
        extra = sorted(a for a in allowed if a not in set(spec["actions"]))
        if extra:
            warnings.append(
                "常驻授权还覆盖本 run 不用的动作：" + "、".join(extra)
                + "；canary 结束后建议收窄（会替换当前策略）")
        if spec["strategy"]["primary"].get("residency_days"):
            warnings.append(
                f"该渠道账号建议养号 {spec['strategy']['primary']['residency_days']} 天；"
                "health 不达标的账号 arm 后会被安全检查拦住")

        # 账号健康（注册过才校验；没注册只提醒，不阻塞本地试用）
        health = cls._account_health(data_dir, account)
        if health.get("checked"):
            if not health.get("eligible"):
                warnings.append(
                    f"账号 {account} 当前 {health.get('status')}（health="
                    f"{health.get('score')}）：只能 dry-run，先把账号修到 eligible")
            spec["guards"]["account_health"] = health

        # 环境探针：有 X 渠道时默认要做；失败直接拒绝启动，避免「第一次 tick
        # 才发现通道不可用」。纯邮件计划不做 X 探针（SMTP 由 doctor 检查）。
        probe_result: Dict[str, Any] = {}
        wants_x = "x" in (spec.get("channels") or [])
        if skip_probe:
            warnings.append("已跳过环境探针：第一次实跑前请先 `mkt grow doctor`")
        elif not wants_x:
            warnings.append("本 run 没有 X 渠道：跳过 X 环境探针；"
                            "邮件通道请先 `mkt grow doctor` 确认 SMTP 配置")
        else:
            if probe is None:
                raise GrowError(
                    "启动预检需要环境探针（CDP 可达并能读到粉丝数）。"
                    "先 `mkt doctor` 修复，或确认只做离线准备时加 --skip-probe")
            try:
                probe_result = probe(spec) or {}
            except Exception as exc:  # noqa: BLE001 探针失败=启动失败
                raise GrowError(
                    f"环境探针失败：{exc}\n修好通道后重试，或加 --skip-probe 只建计划") from exc
            if not isinstance(probe_result, dict):
                probe_result = {}

        followers = probe_result.get("followers")
        if isinstance(followers, int):
            cls._record_reading(data_dir, spec, followers=followers,
                                impressions=probe_result.get("impressions"),
                                source="launch-probe", window=started)
            if spec["goal"].get("baseline") is None:
                spec["goal"]["baseline"] = followers
                target = spec["goal"].get("target")
                if spec["goal"].get("target_kind") == "delta" and isinstance(target, (int, float)):
                    spec["goal"]["target_text"] = (
                        f"从 {followers} 到 {followers + int(target)}（+{int(target)}）")
        elif spec["goal"].get("baseline") is None:
            warnings.append("facts 没给关注者基线，启动也没读到：首周新增粉丝会写「取不到」")
        readers = (spec.get("measurement") or {}).get("readers") or []
        if "x" in spec.get("channels", []) and not any(
                r.get("handle") for r in readers):
            warnings.append("没有 --handle：每日自动读数会跳过，结果单曝光/粉丝会写「取不到」")

        cls(path).save(spec)
        cls._write_briefs(data_dir, spec)
        return {"run": spec, "summary": cls._summary(spec),
                "missing_policy": [], "warnings": warnings}

    def status(self, data_dir, *, on: Optional[str] = None) -> Dict[str, Any]:
        on = on or _today()
        data = self.load()
        data_dir = Path(data_dir)
        ledger = Ledger(data_dir / "ledger.jsonl")
        committed = self._committed_today(ledger, data, on)
        committed_targets = self._committed_targets(ledger, data)
        data["supply_state"] = self._supply_state(data, data_dir, on, committed_targets)
        week_start = gs.week_start_of(on, data["started"])
        daily = gs.split_week(int(data["quota"]["actions_per_week"]), week_start,
                              data["quota"].get("action_weights"))
        pending = [str(p) for p in self._discover_queues(data_dir, data["id"])]
        try:
            from core.grow_ops import heartbeat_state
            heartbeat = heartbeat_state(data)
        except Exception:  # noqa: BLE001
            heartbeat = data.get("heartbeat") or {}
        decisions = [d for d in data.get("decisions") or [] if d.get("on") == on]
        return {
            "run": data["id"], "status": data["status"], "go": data.get("go"),
            "started": data["started"],
            "week": (result_card.week_bounds(data["started"], on) or [(0, "", "")])[-1][0],
            "goal": self._goal_progress(data, data_dir),
            "plan_actions_per_week": int(data["quota"]["actions_per_week"]),
            "today_quota": daily.get(on, {}),
            "committed_today": len(committed),
            "supply": data.get("supply_state") or {},
            "heartbeat": heartbeat,
            "readings": (data.get("telemetry", {}).get("days", {})
                         .get(on, {}).get("readings") or {}),
            "measurement": self._measurement_projection(data),
            "pending_decision": not decisions,
            "queues": len(pending),
            "result_cards": data.get("result_cards") or [],
            "daily_cards": len(data.get("daily_cards") or []),
            "adjustments": len(data.get("adjustments") or []),
            "policy_scope": self.policy_scope(data_dir),
            "automation": data.get("automation") or {},
        }

    def policy_scope(self, data_dir) -> Dict[str, Any]:
        """授权范围 vs 本 run 需要的动作：暴露过宽授权，便于收窄。"""
        from core.execution_policy import get_policy
        data = self.load()
        policy = get_policy(Path(data_dir)) or {}
        allowed = [str(a) for a in (policy.get("allow_actions")
                                    or policy.get("actions") or [])]
        needed = set(str(a) for a in data.get("actions") or [])
        extra = sorted(a for a in allowed if a not in needed)
        return {"allowed": sorted(allowed), "needed": sorted(needed),
                "extra": extra, "broad": bool(extra),
                "enabled": bool(policy.get("enabled", True)),
                "expires_at": policy.get("expires_at")}

    def write_loop_script(self, data_dir, *, interval_minutes: int = 30,
                          deliver: bool = True) -> Path:
        """生成前台常驻脚本（launchd 被 TCC 拦住时的替代方案）。"""
        data = self.load()
        data_dir = Path(data_dir).resolve()
        root = Path(__file__).resolve().parents[3]
        log_path = data_dir / "grow" / data["id"] / "tick.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        flag = " --deliver" if deliver else ""
        script = f"""#!/usr/bin/env bash
# 由 mkt grow install 生成：前台常驻 tick（Ctrl-C 停止）。
set -u
cd {shlex.quote(str(root))}
export MKT_HOME={shlex.quote(str(data_dir.resolve()))}
while true; do
  {shlex.quote(sys.executable)} {shlex.quote(str(root / "mkt.py"))} grow tick {shlex.quote(data['id'])}{flag} >> {shlex.quote(str(log_path))} 2>&1
  sleep {max(1, int(interval_minutes)) * 60}
done
"""
        path = data_dir / "grow" / data["id"] / "run-loop.command"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(script, encoding="utf-8")
        path.chmod(0o755)
        return path

    def daemon(self, data_dir, **kwargs):
        data = self.load()
        with run_lock(Path(data_dir) / "grow" / data["id"] / "daemon-instance"):
            return self._daemon(data_dir, **kwargs)

    def _daemon(self, data_dir, *, interval_minutes: int = 30, deliver: bool = True,
               once: bool = False, tick_fn=None, sleep=time.sleep, log=print) -> None:
        """前台常驻：单实例锁 + 定时 tick；Ctrl-C 退出。"""
        data = self.load()
        data_dir = Path(data_dir)
        lock = data_dir / "grow" / data["id"] / "daemon.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        if lock.exists():
            try:
                pid = int(lock.read_text(encoding="utf-8").strip() or 0)
            except ValueError:
                pid = 0
            if pid and pid != os.getpid():
                try:
                    os.kill(pid, 0)
                    raise GrowError(f"已有 daemon 在跑（pid={pid}）；先停掉再启动")
                except ProcessLookupError:
                    lock.unlink(missing_ok=True)
        lock.write_text(str(os.getpid()), encoding="utf-8")
        tick = tick_fn or (lambda: self.tick(data_dir, deliver=deliver, log=log))
        try:
            while True:
                try:
                    outcome = tick()
                    if isinstance(outcome, dict):
                        log(f"[grow] tick 完成：status={outcome.get('status') or outcome.get('skipped')}，"
                            f"队列={len(outcome.get('ran') or [])}")
                    if self.load().get("status") == "completed":
                        return
                except Exception as exc:
                    log(f"[grow] 本轮异常，暂停执行等待检查：{type(exc).__name__}: {exc}")
                    with run_lock(self.path):
                        latest = self.load()
                        latest["status"] = "needs_attention"
                        latest["last_error"] = {"at": _now_utc().isoformat(),
                                                "detail": str(exc)[:400]}
                        self.save(latest)
                if once:
                    return
                sleep(max(1, int(interval_minutes)) * 60)
        except KeyboardInterrupt:
            log("[grow] daemon 已停止")
        finally:
            lock.unlink(missing_ok=True)

    def doctor(self, data_dir, *, now: Optional[datetime] = None) -> Dict[str, Any]:
        data = self.load()
        try:
            from core.grow_ops import doctor as _doctor
            return _doctor(Path(data_dir), data, now=now)
        except Exception as exc:  # noqa: BLE001 运维模块缺失时给最小体检
            return {"ok": False, "checks": [
                {"name": "grow_ops", "ok": False, "level": "warn",
                 "detail": f"体检模块不可用：{exc}", "fix": "检查 core/grow_ops.py"}]}

    def install(self, data_dir, *, interval_minutes: int = 30,
                load: bool = False) -> Dict[str, Any]:
        data = self.load()
        data_dir = Path(data_dir).resolve()
        try:
            from core.grow_ops import crontab_line, launchd_plist
        except Exception as exc:  # noqa: BLE001
            raise GrowError(f"安装模块不可用：{exc}") from exc
        root = Path(__file__).resolve().parents[3]
        out_dir = data_dir / "grow" / data["id"]
        log_path = str(out_dir / "tick.log")
        plist = launchd_plist(
            label=f"com.growovo.{data['id']}",
            python=sys.executable, mkt_path=str(root / "mkt.py"),
            run_id=data["id"], interval_minutes=interval_minutes,
            log_path=log_path, cwd=str(root), workspace=str(data_dir.resolve()))
        plist_path = out_dir / f"com.growovo.{data['id']}.plist"
        result = {"plist": plist, "path": str(plist_path),
                  "command": crontab_line(python=sys.executable,
                                          mkt_path=str(root / "mkt.py"),
                                          run_id=data["id"],
                                          interval_minutes=interval_minutes,
                                          log_path=log_path, cwd=str(root), workspace=str(data_dir.resolve()))}
        _write_text(plist_path, plist)
        result["fallback"] = str(self.write_loop_script(
            data_dir, interval_minutes=interval_minutes))
        if load:
            try:
                from core.grow_ops import install_launchd
                result["installed"] = install_launchd(
                    out_path=Path.home() / "Library" / "LaunchAgents"
                    / f"com.growovo.{data['id']}.plist",
                    plist=plist, load=True)
            except Exception as exc:  # noqa: BLE001
                result["error"] = str(exc)[:200]
            time.sleep(2)
            log_path = Path(result.get("log") or log_path)
            tail = ""
            if log_path.is_file():
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
            permission_denied = ("Operation not permitted" in tail
                                 or "Full Disk Access" in tail)
            installed = result.get("installed") or {}
            result["verified"] = False
            result["ok"] = bool(installed.get("loaded")) and not permission_denied
            result["note"] = "注册状态不代表成功运行；需检查新一轮 heartbeat 和 tick.log"
            if permission_denied:
                result["reason"] = ("launchd 读不到工作区（macOS 文档目录保护）："
                                    "给 python3 完全磁盘访问权限后重装，"
                                    f"或直接双击 {result['fallback']}")
        return result
