"""Persist an operator's reviewed schedule separately from consumable queue state."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from core import approval, policy_source
from core.run_manifest import source_fingerprint
from core.storage import atomic_write_text
from core.throttle import Throttle, ThrottleError, utc_date

_active = ContextVar("scheduled_wave_scope", default=None)


class ScopeError(ValueError):
    pass


class _ProjectionLedger:
    def __init__(self, rows):
        self.rows = list(rows)

    def all(self):
        return list(self.rows)


class _ProjectionThrottle(Throttle):
    def __init__(self, *args, projected=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.projected = projected if projected is not None else Counter()

    def daily_used(self, channel, action):
        day = self._day_key()
        extra = sum(self.projected.get((day, self.account, channel, item), 0)
                    for item in self.quota_actions(channel, action))
        return super().daily_used(channel, action) + extra


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _record(data, config):
    return Path(data) / "approvals" / ("schedule-" + digest(str(Path(config).resolve())) + ".json")


def job_spec(job):
    return {k: v for k, v in job.items() if k not in {"status", "state", "business_result"}}


def _queue(config, job):
    if not job.get("queue"):
        raise ScopeError("scheduled_queue_required")
    path = (Path(config).parent / job["queue"]).resolve()
    if not path.is_file():
        raise ScopeError("scheduled_queue_missing")
    return path


def _signature(row):
    from core.engagement_cycle import _normalize
    item = _normalize(row)
    return digest([item[k] for k in ("id", "channel", "action", "target", "text", "actor")])


# 内容授权 = 发什么（items）、以谁的身份发（accounts）、什么时候发（窗口）、
# 按什么例外发（policy_overrides）、依据哪份计划（plan_*）与策略（strategy_*）。
# 构建与源码指纹不在其中：代码变了不等于这批内容被重新批准过。
CONTENT_KEYS = ("job", "queue", "items", "accounts", "start", "end",
                "policy_overrides", "plan_id", "plan_sha256", "plan_spec", "strategy_sha256")


def content_sha256(scope):
    """只对内容授权取指纹，用于「代码变了但内容没变」的判定。"""
    payload = {key: (scope or {}).get(key) for key in CONTENT_KEYS}
    return digest(payload)


def _strategy_item_id(row):
    return str(row.get("strategy_item_id") or row.get("id") or "")


def strategy_binding(config, job):
    if not job.get("strategy"):
        return None
    from core import output_strategy
    path = (Path(config).parent / job["strategy"]).resolve()
    if not path.is_file():
        raise ScopeError("strategy_missing")
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema") != output_strategy.SCHEMA:
        raise ScopeError("strategy_invalid")
    actual = output_strategy.strategy_digest({key: value for key, value in document.items()
                                               if key != "strategy_sha256"})
    if actual != job.get("strategy_sha256"):
        raise ScopeError("strategy_changed")
    wave_id = str(job.get("wave") or job.get("id") or "")
    item_ids = [str(item.get("id")) for item in document.get("items") or []
                if str(item.get("wave_id") or "") == wave_id]
    if job.get("strategy_item_ids") is not None:
        requested = [str(value) for value in job["strategy_item_ids"]]
        if set(requested) != set(item_ids):
            raise ScopeError("strategy_item_scope_changed")
        item_ids = requested
    return {"path": str(path), "sha256": actual, "item_ids": item_ids}


def _handle(value):
    return str(value or "").strip().lstrip("@").casefold()


_ALLOWED_POLICY_OVERRIDES = {"window", "platforms", "interleave", "queue", "inbox", "content_rules"}


def _policy_overrides(job, *, start=None, end=None):
    value = job.get("policy_overrides") or {}
    if not isinstance(value, dict) or any(key not in _ALLOWED_POLICY_OVERRIDES for key in value):
        raise ScopeError("unknown_policy_override")
    if any(not isinstance(item, dict) for item in value.values()):
        raise ScopeError("invalid_policy_override")
    if "content_rules" in (value.get("platforms") or {}):
        raise ScopeError("invalid_policy_override:content_rules_must_be_top_level")
    window = value.get("window") or {}
    if window.get("start_at") or window.get("end_at"):
        try:
            explicit_start = datetime.fromisoformat(str(window["start_at"]).replace("Z", "+00:00"))
            explicit_end = datetime.fromisoformat(str(window["end_at"]).replace("Z", "+00:00"))
        except (KeyError, ValueError) as exc:
            raise ScopeError("invalid_explicit_window") from exc
        if (explicit_start.tzinfo is None or explicit_end.tzinfo is None
                or explicit_end <= explicit_start):
            raise ScopeError("invalid_explicit_window")
        if start is not None and end is not None and (start < explicit_start or end > explicit_end):
            raise ScopeError("execution_window_mismatch")
    return value


def _requested_targets(job):
    ovo = job.get("ovo")
    if ovo is not None and not isinstance(ovo, dict):
        raise ScopeError("INDETERMINATE: invalid_scheduled_targets")
    requested = (ovo or {}).get("business_targets") or job.get("targets") or {}
    if (not isinstance(requested, dict) or any(
            not isinstance(value, int) or isinstance(value, bool) or value < 0
            for value in requested.values())):
        raise ScopeError("INDETERMINATE: invalid_scheduled_targets")
    return requested


def effective_policy(data, job=None):
    from core.engagement_cycle import load_policy
    policy = load_policy(data)
    scope = _active.get()
    overrides = _policy_overrides(job) if job is not None else (
        (scope or {}).get("policy_overrides") or {})

    def merge(target, extra):
        for key, value in extra.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                merge(target[key], value)
            else:
                target[key] = value

    merge(policy, overrides)
    # 旧 override 里的任务参数翻译到 plan；它们不是策略，不能留在 policy 里。
    interleave_override = overrides.get("interleave") or {}
    if "max_actions_per_wave" in interleave_override:
        policy.setdefault("plan", {})["max_actions_per_wave"] = interleave_override["max_actions_per_wave"]
    window_override = overrides.get("window") or {}
    if "waves_per_night" in window_override:
        policy.setdefault("plan", {})["waves_per_night"] = window_override["waves_per_night"]
    # `policy_overrides` 故意不过事故下限：它是 Owner 对单个作业签下的例外
    # （见 tests/test_scheduled_stability.py 的 signed immediate window），
    # 已随队列内容、账号、窗口一起绑进审批记录。下限守的是长期策略文件的漂移。
    return policy


def approve(data, config, *, by="", preview=False):
    from core.cycle_scheduler import _load_config
    from core.engagement_cycle import load_queue, _normalize
    data = Path(data).resolve()
    if not preview and not str(by).strip():
        raise ScopeError("schedule_approver_required")
    settings = _load_config(config)
    if str(settings.get("plan_status", "")).startswith("STOPPED"):
        raise ScopeError("schedule_stopped")
    previous_path = _record(data, config)
    previous = json.loads(previous_path.read_text())["jobs"] if previous_path.exists() else {}
    scopes = {}
    capacities = {}
    prior_items = {}
    projection_usage = Counter()
    projection_records = []
    from core.ledger import Ledger
    projected_ledger = _ProjectionLedger(Ledger(data / "ledger.jsonl").all())
    for job in sorted(settings["jobs"], key=lambda row: datetime.fromisoformat(row["at"].replace("Z", "+00:00"))):
        if job.get("kind") != "wave":
            continue
        path = _queue(config, job)
        rows = [_normalize(row) for row in load_queue(path)]
        from core.engagement_cycle import queue_text_errors
        missing = queue_text_errors(rows)
        if missing:
            raise ScopeError("queue_text_missing: %d 行缺少正文（%s）" % (
                len(missing), ", ".join(str(row.get("id") or "") for row in missing[:5])))
        binding = strategy_binding(config, job)
        if any(row["channel"] == "github" for row in rows):
            import os
            import shutil
            from core.bridge import gh_post
            command = str(gh_post.GH or "")
            available = (os.access(command, os.X_OK) if Path(command).is_absolute()
                         else bool(shutil.which(command)))
            if not available:
                raise ScopeError("scheduled_dependency_missing:gh")
        names = job.get("accounts", {})
        if not isinstance(names, dict):
            raise ScopeError("accounts must map each channel to its account handle")
        try:
            accounts = {k: Throttle(data / "state", account=v).canonical_handle(k)
                        for k, v in names.items()}
        except ThrottleError as exc:
            raise ScopeError("INDETERMINATE: %s" % exc) from exc
        plan_fp = None
        plan_spec = None
        if job.get("plan_id"):
            plan, _ = approval.find_plan(data, job["plan_id"])
            review = approval.verify_approval(plan, data_dir=data, workspace=str(data))
            bound = approval._queue_payloads(plan, data_dir=data)
            if review["legacy"] or str(path) not in {item["path"] for item in bound}:
                raise ScopeError("queue_outside_approved_plan")
            plan_fp = review["plan_sha256"]
            plan_spec = approval.fingerprint(plan)
            for row in rows:
                account = _handle(review["account"])
                if accounts.setdefault(row["channel"], account) != account:
                    raise ScopeError("account_outside_approved_plan")
        allowed = job.get("allowed_channels", list(accounts))
        if not isinstance(allowed, list) or any(channel not in accounts for channel in allowed):
            raise ScopeError("invalid_scheduled_channels")
        if any(row["channel"] not in allowed or accounts.get(row["channel"]) in ("", "default", None)
               for row in rows):
            raise ScopeError("scheduled_account_or_channel_missing")
        items = {row["id"]: _signature(row) for row in rows}
        if len(items) != len(rows):
            raise ScopeError("duplicate_queue_item_id")
        if binding and {_strategy_item_id(row) for row in rows} != set(binding["item_ids"]):
            raise ScopeError("strategy_item_mismatch")
        if int(job.get("expire_after_sec", job.get("budget_sec", 3000))) <= 0:
            raise ScopeError("positive_window_required")
        from core import engagement_cycle as cycle
        when = datetime.fromisoformat(job["at"].replace("Z", "+00:00"))
        end = when + timedelta(seconds=int(job.get("expire_after_sec", job.get("budget_sec", 3000))))
        if job.get("retry_of"):
            parent = scopes.get(job["retry_of"]) or previous.get(job["retry_of"])
            if not parent or parent.get("accounts") != accounts or any(
                    parent["items"].get(key) != value for key, value in items.items()):
                raise ScopeError("recovery_outside_original_scope")
            if when < datetime.fromisoformat(parent["start"]) or end > datetime.fromisoformat(parent["end"]):
                raise ScopeError("recovery_outside_original_window")
        overrides = _policy_overrides(job, start=when, end=end)
        policy = effective_policy(data, job)
        approved_policy_sha256 = policy_source.canonical_sha256(policy)
        requested = _requested_targets(job)
        if requested:
            if any(not requested.get(row["channel"] + "/" + row["action"]) for row in rows):
                raise ScopeError("action_outside_scheduled_targets")
            policy.setdefault("plan", {})["wave_targets"] = requested
        # Simulate competing jobs without reserving real quota or writing a ledger.
        projected_rows = []
        for row in rows:
            identity = (row["channel"], accounts[row["channel"]], cycle._candidate_key(row))
            if identity not in prior_items:
                projected_rows.append(row)
        account_throttles = {}
        for row in rows:
            channel = row["channel"]
            account = accounts[channel]
            if channel not in account_throttles:
                account_throttles[channel] = _ProjectionThrottle(
                    data / "state", account=account, strict=True, now=when,
                    projected=projection_usage)
            try:
                account_throttles[channel].validate_identity(channel, row["action"])
                account_throttles[channel].remaining(channel, row["action"])
            except ThrottleError as exc:
                raise ScopeError("INDETERMINATE: %s" % exc) from exc
        projection = cycle.plan(projected_rows, policy, ledger=projected_ledger,
                                now=when, budget_sec=min(int(job.get("budget_sec", 3000)),
                                                         int(job.get("expire_after_sec", 3000))),
                                throttle=_ProjectionThrottle(data / "state", now=when),
                                data_dir=data, accounts=accounts, runtime_gates=True,
                                account_throttles=account_throttles)
        targets = requested
        if not targets:
            for row in rows:
                action = row["channel"] + "/" + row["action"]
                targets[action] = targets.get(action, 0) + 1
        eligible = Counter()
        blockers = Counter(row["reason"] for row in projection["skipped"])
        if len(rows) != len(projected_rows):
            blockers["reserved_by_earlier_job"] = len(rows) - len(projected_rows)
        for row in projection["scheduled"]:
            channel, action = row["channel"], row["action"]
            account = accounts[channel]
            scheduled_at = datetime.fromisoformat(row["scheduled_at"])
            day = utc_date(scheduled_at).isoformat()
            projection_usage[(day, account, channel, action)] += 1
            projected_ledger.rows.append(dict(
                row, ts=row["scheduled_at"], result="committed",
                transport="read-only-projection", account=account))
            eligible[channel + "/" + action] += 1
            prior_items[(channel, account, cycle._candidate_key(row))] = job["id"]
        gaps = {key: value - eligible[key] for key, value in targets.items() if value > eligible[key]}
        capacities[job["id"]] = dict(targets=targets, eligible=dict(eligible), blockers=dict(blockers),
                                     preparation={"shortfall": gaps, "due_at": job["at"],
                                                  "owner": job.get("owner") or by or None} if gaps else None)
        scope = dict(job=digest(job_spec(job)), queue=str(path), items=items,
                     accounts=accounts, plan_id=job.get("plan_id"), plan_sha256=plan_fp,
                     capacity=capacities[job["id"]], plan_spec=plan_spec,
                     policy_overrides=overrides,
                     policy_sha256=approved_policy_sha256,
                     strategy_sha256=(binding or {}).get("sha256"),
                     start=when.isoformat(), end=end.isoformat())
        scope["content_sha256"] = content_sha256(scope)
        scopes[job["id"]] = scope
        projection_records.append({
            "job_id": job["id"], "queue": str(path), "items": items,
            "queued": len(projected_rows), "policy_sha256": scope["policy_sha256"],
            "scheduled": projection["scheduled"], "skipped": projection["skipped"],
            "capacity": {key: capacities[job["id"]].get(key)
                         for key in ("targets", "eligible", "blockers")},
        })
    projection_sha256 = digest(projection_records)
    for scope in scopes.values():
        scope["projection_sha256"] = projection_sha256
    if preview:
        return {"ok": True, "writes": 0, "capacity": capacities,
                "projection_sha256": projection_sha256,
                "projection": projection_records}
    from core import cycle_feasibility
    large = len(scopes) >= cycle_feasibility.LARGE_WAVES or sum(
        len(scope["items"]) for scope in scopes.values()) >= cycle_feasibility.LARGE_ACTIONS
    if large:
        receipt_file = cycle_feasibility.receipt_path(data, config)
        if not receipt_file.is_file():
            raise ScopeError("feasibility_required")
        reviewed = json.loads(receipt_file.read_text(encoding="utf-8"))
        if reviewed.get("projection_sha256") != projection_sha256:
            raise ScopeError("feasibility_projection_changed")
        if reviewed.get("status") == "INDETERMINATE":
            raise ScopeError("INDETERMINATE: feasibility_indeterminate")
        if reviewed.get("status") != "FEASIBLE":
            raise ScopeError("INFEASIBLE: feasibility_infeasible")
    from core import scheduled_build
    record = dict(by=by, workspace=str(data), jobs=scopes, schedule=digest(settings["jobs"]),
                  projection_sha256=projection_sha256,
                  build=scheduled_build.freeze(data),
                  approved_at=datetime.now().astimezone().isoformat(),
                  source=source_fingerprint(Path(__file__).resolve().parents[3])["sha256"])
    atomic_write_text(_record(data, config), json.dumps(record, ensure_ascii=False, sort_keys=True))
    return {"ok": True, "approved_jobs": len(scopes), "source_sha256": record["source"],
            "projection_sha256": projection_sha256, "capacity": capacities}


def rebind(data, config, *, by="", now=None):
    """只重签「构建 + 源码」这一半，内容授权原样不动。

    审批记录原来是同一个指纹既管内容又管代码：工作树被后续迭代改了两行，
    十几个已经审过的作业全部作废，只能重新审一遍内容——而内容一个字都没变。
    拆开以后这件事变成「换一份可执行的构建，重放同一份内容授权」：这里逐条
    核对行的签名、账号、窗口和 policy_overrides 仍是原样，只有 `build` 与
    `source` 被换掉，并留下是谁、什么时候重签的痕迹。内容有任何变化就拒绝，
    那种情况必须重新审批（`approve`），不能靠重签混过去。

    仍然要人给 `--by`：这不是自动动作，也不会由调度器自己触发。
    """
    from core.cycle_scheduler import _load_config
    from core.engagement_cycle import _normalize, load_queue
    from core import scheduled_build
    data = Path(data).resolve()
    if not str(by).strip():
        raise ScopeError("schedule_approver_required")
    path = _record(data, config)
    if not path.is_file():
        raise ScopeError("schedule_approval_required")
    record = json.loads(path.read_text())
    if record.get("workspace") != str(data):
        raise ScopeError("scheduled_workspace_changed")
    settings = _load_config(config)
    if digest(settings["jobs"]) != record.get("schedule"):
        raise ScopeError("scheduled_job_changed")
    checked = []
    for job in settings["jobs"]:
        if job.get("kind") != "wave":
            continue
        scope = (record.get("jobs") or {}).get(job["id"])
        if not scope:
            raise ScopeError("scheduled_job_missing:%s" % job["id"])
        queue = _queue(config, job)
        if str(scope.get("queue")) != str(queue):
            raise ScopeError("content_changed:queue:%s" % job["id"])
        items = {}
        for row in load_queue(queue):
            row = _normalize(row)
            items[str(row["id"])] = _signature(row)
        if items != (scope.get("items") or {}):
            # 内容变了：行的签名不同就是另一批工作，必须重新审批。
            raise ScopeError("content_changed:items:%s" % job["id"])
        recorded = scope.get("content_sha256")
        if recorded and recorded != content_sha256(scope):
            # 记录自己被改过（账号、窗口、覆盖项）：不是同一次授权。
            raise ScopeError("content_changed:scope:%s" % job["id"])
        checked.append(job["id"])
    current = source_fingerprint(Path(__file__).resolve().parents[3])["sha256"]
    history = list(record.get("rebinds") or [])
    history.append({"by": by, "at": (now or datetime.now().astimezone()).isoformat(),
                    "from_source": record.get("source"), "from_build": record.get("build"),
                    "to_source": current})
    record.update(build=scheduled_build.freeze(data), source=current, rebinds=history)
    atomic_write_text(path, json.dumps(record, ensure_ascii=False, sort_keys=True))
    return {"ok": True, "rebound_jobs": checked, "source_sha256": current,
            "build": record["build"], "content_unchanged": True,
            "approved_by": record.get("by"), "rebound_by": by}


def _frozen_build_matches(data, record):
    from core import scheduled_build
    current_root = Path(__file__).resolve().parents[3]
    expected_root = (Path(data).resolve() / "state" / "scheduled-builds" / record["build"]).resolve()
    return current_root == expected_root and scheduled_build.fingerprint(current_root) == record["build"]


def _check_policy(data, job, scope):
    expected = str(scope.get("policy_sha256") or "")
    if expected and policy_source.canonical_sha256(effective_policy(data, job)) != expected:
        raise ScopeError("scheduled_policy_changed")


@contextmanager
def activate(data, config, job):
    path = _queue(config, job)
    approval_path = _record(data, config)
    if not approval_path.is_file():
        raise ScopeError("schedule_approval_required")
    settings = json.loads(Path(config).read_text())
    if str(settings.get("plan_status", "")).startswith("STOPPED"):
        raise ScopeError("schedule_stopped")
    record = json.loads(approval_path.read_text())
    scope = record["jobs"].get(job["id"])
    if not scope or scope["job"] != digest(job_spec(job)) or scope["queue"] != str(path):
        raise ScopeError("scheduled_job_changed")
    binding = strategy_binding(config, job)
    if binding and scope.get("strategy_sha256") != binding["sha256"]:
        raise ScopeError("strategy_changed")
    if record["workspace"] != str(Path(data).resolve()):
        raise ScopeError("scheduled_workspace_changed")
    _check_policy(data, job, scope)
    if source_fingerprint(Path(__file__).resolve().parents[3])["sha256"] != record["source"]:
        from core import scheduled_build
        if not _frozen_build_matches(data, record):
            raise ScopeError("source_version_changed")
        scheduled_build.verify(data, record["build"])
    from core.engagement_cycle import load_queue
    rows = load_queue(path)
    items = {row["id"]: _signature(row) for row in rows}
    # 少了的行只能由「已登记的出队事件」解释：早前批准的波次正常出队是进度，
    # 直接把快照改小才是篡改。旧实现一律当成 scheduled_item_changed，同一队列
    # 被多个波次共用时第二波就发不出去。正文被替换或出现未批准的新行仍然拒绝。
    from core.queue_store import QueueStore
    consumed = {str(event.get("queue_item_id") or "")
                for event in QueueStore(path).journal.all() if event.get("kind") == "consume"}
    missing = set(scope["items"]) - set(items)
    if len(items) != len(rows) or missing - consumed or any(
            scope["items"].get(key) != value for key, value in items.items()):
        raise ScopeError("scheduled_item_changed")
    if binding and {_strategy_item_id(row) for row in rows} != set(binding["item_ids"]):
        raise ScopeError("strategy_item_mismatch")
    start = datetime.fromisoformat(job["at"].replace("Z", "+00:00"))
    end = start + timedelta(seconds=int(job.get("expire_after_sec", job.get("budget_sec", 3000))))
    token = _active.set(dict(scope, job_id=job["id"], job_specification=job,
                             start=start, end=end, data=data, config=config, record=approval_path,
                             approval_digest=digest(record), source_sha256=str(record.get("source") or "")))
    try:
        check_window()
        yield path, scope["capacity"]
    finally:
        _active.reset(token)


def check_window():
    scope = _active.get()
    if not scope:
        return
    now = datetime.now().astimezone()
    if not scope["start"] <= now < scope["end"]:
        raise ScopeError("outside_approved_window")
    from core.cycle_scheduler import _load_config
    settings = _load_config(scope["config"])
    if str(settings.get("plan_status", "")).startswith("STOPPED"):
        raise ScopeError("schedule_stopped")
    if not any(digest(job_spec(job)) == scope["job"] for job in settings["jobs"]):
        raise ScopeError("scheduled_job_changed")
    if digest(json.loads(scope["record"].read_text())) != scope["approval_digest"]:
        raise ScopeError("schedule_approval_changed")
    _check_policy(scope["data"], scope["job_specification"], scope)
    if scope["plan_id"]:
        plan, _ = approval.find_plan(scope["data"], scope["plan_id"])
        review = (plan or {}).get("review") or {}
        if (not review.get("human_approved") or review.get("plan_sha256") != scope["plan_sha256"]
                or approval.fingerprint(plan) != scope["plan_spec"]):
            raise ScopeError("schedule_plan_approval_changed")
        if review.get("expires_at") and now >= datetime.fromisoformat(review["expires_at"]).astimezone():
            raise ScopeError("schedule_plan_approval_expired")


def check_item(row):
    scope = _active.get()
    if scope:
        check_window()
        if scope["items"].get(row["id"]) != _signature(row):
            raise ScopeError("scheduled_item_changed")


def check_identity(channel, handle):
    scope = _active.get()
    if scope:
        check_window()
        if not _handle(handle) or scope["accounts"].get(channel) != _handle(handle):
            raise ScopeError("scheduled_account_mismatch")


def job_id():
    scope = _active.get()
    return scope["job_id"] if scope else None


def approved_source_sha256():
    scope = _active.get() or {}
    return str(scope.get("source_sha256") or "")


def business_targets():
    job = (_active.get() or {}).get("job_specification") or {}
    return (job.get("ovo") or {}).get("business_targets") or job.get("business_targets")


def targets():
    scope = _active.get()
    return scope["capacity"]["targets"] if scope else {}


def account(channel):
    scope = _active.get()
    return scope["accounts"].get(channel, "") if scope else ""

def pinned_build(data, config):
    path = _record(data, config)
    if path.is_file():
        return json.loads(path.read_text()).get("build")
    return None

def has_approval(data, config, job):
    return approval_state(data, config, job)["status"] == "valid"


def _content_unchanged(config, job, scope):
    """内容授权是否仍是审批时那一份（行签名、队列位置、记录内指纹）。"""
    try:
        from core.engagement_cycle import _normalize, load_queue
        queue = _queue(config, job)
        if str(scope.get("queue")) != str(queue):
            return False
        items = {}
        for row in load_queue(queue):
            row = _normalize(row)
            items[str(row["id"])] = _signature(row)
        if items != (scope.get("items") or {}):
            return False
        recorded = scope.get("content_sha256")
        return not recorded or recorded == content_sha256(scope)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def approval_state(data, config, job):
    """Readable approval/build state; never approves or mutates."""
    base = {"id": str(job.get("id") or ""), "status": "missing", "approved_by": None,
            "approved_at": None, "start": None, "end": None, "build": None,
            "source_sha256": None, "current_source_sha256": None, "queue": None,
            "live_source_changed": None, "execution_mode": None,
            "content_unchanged": None, "rebind_available": None}
    try:
        approval_path = _record(data, config)
        if not approval_path.is_file():
            return base
        path = _queue(config, job)
        record = json.loads(approval_path.read_text())
        scope = record.get("jobs", {}).get(job.get("id")) or {}
        if not scope:
            return dict(base, status="missing")
        current_source = source_fingerprint(Path(__file__).resolve().parents[3])["sha256"]
        base.update(approved_by=record.get("by"), approved_at=record.get("approved_at"),
                    start=scope.get("start"), end=scope.get("end"),
                    build=record.get("build"), source_sha256=record.get("source"),
                    current_source_sha256=current_source, queue=str(path))
        if record.get("workspace") != str(Path(data).resolve()):
            return dict(base, status="workspace_changed")
        if scope.get("job") != digest(job_spec(job)):
            return dict(base, status="job_changed")
        if scope.get("queue") != str(path):
            return dict(base, status="queue_changed")
        build = str(record.get("build") or "")
        build_ok = False
        if build:
            try:
                from core import scheduled_build
                scheduled_build.verify(data, build)
                build_ok = True
            except (ValueError, OSError):
                build_ok = False
        if record.get("source") != current_source:
            # 审批绑的是冻结构建；工作树被后续迭代改动不代表审批失效。
            # 只有构建也验不过时才判 source_changed，否则按冻结构建执行。
            base["live_source_changed"] = True
            if not build_ok:
                # 代码变了、构建也不可用：内容授权仍然可能是有效的。分开报，
                # 让人看到「内容没变，重签构建即可」而不是「重新审一遍内容」。
                unchanged = _content_unchanged(config, job, scope)
                base["content_unchanged"] = unchanged
                base["rebind_available"] = unchanged
                return dict(base, status="source_changed")
            base["execution_mode"] = "frozen_build"
        else:
            base["live_source_changed"] = False
            base["execution_mode"] = "live_tree"
        if not build_ok:
            unchanged = _content_unchanged(config, job, scope)
            base["content_unchanged"] = unchanged
            base["rebind_available"] = unchanged
            return dict(base, status="build_missing")
        return dict(base, status="valid")
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return dict(base, status="invalid")


def schedule_issue(data, config, settings):
    path = _record(data, config)
    if path.is_file() and json.loads(path.read_text()).get("schedule") != digest(settings["jobs"]):
        return "scheduled_job_changed"
    return ""

def _approved_records(data):
    """所有审批记录；读不出来的跳过（读坏不等于没有审批）。"""
    out = []
    for path in sorted((Path(data) / "approvals").glob("schedule-*.json")):
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for job_id, scope in (record.get("jobs") or {}).items():
            items = scope.get("items") or {}
            if isinstance(items, dict) and items:
                out.append((str(job_id), items, str(scope.get("queue") or "")))
    return out


def _row_signatures(queue):
    """队列文件里每一行的签名（id → signature）；读不出来时返回 None。"""
    from core.engagement_cycle import load_queue
    try:
        rows = load_queue(queue)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    out = {}
    for row in rows:
        try:
            out[str(row["id"])] = _signature(row)
        except (KeyError, TypeError, ValueError):
            return None
    return out


def approval_binding(data, queue):
    """这份队列内容归哪个已批准作业管；不属于任何审批时返回空串。

    授权原来只比路径（`str(Path(queue).resolve())` 有没有出现在审批记录里），
    所以把已批准的队列复制到 `/tmp` 再 `cycle run --queue` 就能整批走无范围
    路径：账号、窗口、`policy_overrides`、源码与冻结构建绑定全部跳过，审批
    形同虚设（2026-11-29 的 drive.py 正是这么跑的）。

    授权要绑的是内容：行的 id 与正文签名没变，换到哪个路径都还是同一个已批准
    作业的工作，不能因为"路径没出现在审批里"就降级成无范围派发。
    """
    if _active.get():
        return ""
    target = str(Path(queue).resolve())
    signatures = _row_signatures(queue)
    if not signatures:
        return ""
    for job_id, items, bound_queue in _approved_records(data):
        if bound_queue and bound_queue == target:
            return job_id
        if all(items.get(key) == value for key, value in signatures.items()):
            return job_id
    return ""


def bound_items(data):
    """所有已批准作业绑定过的行签名（id → signature）。

    在审批范围内执行时返回空：本作业的行本来就在自己名下，不必再拦。
    """
    if _active.get():
        return {}
    out = {}
    for _job_id, items, _queue_path in _approved_records(data):
        out.update(items)
    return out


def requires_job(data, queue):
    """A previously bound queue cannot be dispatched by the legacy unscoped wave path."""
    return bool(approval_binding(data, queue))
