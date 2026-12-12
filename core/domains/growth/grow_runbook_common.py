"""Shared constants and helpers for the grow runbook."""
from __future__ import annotations

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

#: C-01 错误码注册表：机器语义，不是自然语言同义词。
C01_ERROR_CODES = frozenset({
    "INPUT_REQUIRED", "AUTH_REQUIRED", "REVIEW_REQUIRED", "UNSUPPORTED_SCOPE",
    "POLICY_DENIED", "RATE_LIMITED", "STALE_SOURCE",
    "INDETERMINATE_EXTERNAL_ACTION", "ARTIFACT_PARTIAL", "INTERNAL_ERROR",
})

#: 九步向导（字段顺序即 PRD 顺序）。
START_STEPS: Tuple[Tuple[str, str], ...] = (
    ("doctor", "环境与凭据体检"),
    ("credentials", "缺凭据/登录态/权限清单"),
    ("identity", "账号身份证明"),
    ("goal", "确认目标与指标来源"),
    ("preview", "首批 3 条候选预览"),
    ("risk", "确认风险与配额"),
    ("arm", "显式开闸（必须人工）"),
    ("schedule", "前台或计划任务模式"),
    ("delivery", "日报订阅（默认本地文件）"),
)

STEP_STATES = ("ok", "needs_input", "needs_review", "blocked", "pending_human")

#: `ovo.task-result/1` 的六个业务态。正本是
#: ovo-lab/contracts/task-result.schema.json 的 `properties.status.enum`。
#: Growovo 可以单独安装，运行时读不到那个兄弟目录，所以这里声明同一份取值，
#: 由 ovo-lab/tests/test_schema_registry_coverage.py 静态比对。
#: 以前这六个值只出现在 `task_result_block` 的 if/elif 链和三张内联文案表里，
#: 没有一处声明合法取值，也没有任何断言保证三处对齐。
TASK_RESULT_STATUSES = (
    "running", "waiting_external", "needs_decision",
    "partial_result", "completed", "unable_to_complete",
)

#: `render_status` 的两张按状态取值的文案表。提出函数体外，好让
#: tests/test_grow_delegation_contract.py 断言它们的键正好是上面六个。
TASK_RESULT_HEADLINES = {
    "completed": "本次增长委托已完成执行，业务效果按实际观测单独判断。",
    "partial_result": "已有运营成果可以查看，未覆盖的业务指标单独保留。",
    "running": "增长工作可以按现有计划继续推进。",
    "waiting_external": "需要补充账号、授权或业务材料，已有进度已保留。",
    "needs_decision": "需要你确认一项经营决策，其他工作不受影响。",
    "unable_to_complete": "当前无法完成全部运营工作，已保留成果和恢复点。",
}

TASK_RESULT_NEXT_STEPS = {
    "completed": "查看实际互动、激活和留存结果，决定下一轮增长投入。",
    "partial_result": "先查看已确认成果；未覆盖指标保留在同一委托中。",
    "running": "按现有计划推进下一轮运营，无需你处理内部技术状态。",
    "waiting_external": "只需补充上述资源或授权，之后可从现有进度恢复。",
    "needs_decision": "处理上述经营决策后即可恢复；不需要你修复执行环境。",
    "unable_to_complete": "先查看已有成果，只恢复受影响的工作，不重复已确认动作。",
}

#: 八行故障矩阵（PRD G-05 表格）：处理方式 + 恢复前提 + C-01 错误码。
FAULT_MATRIX: Tuple[Dict[str, str], ...] = (
    {"code": "browser_unavailable",
     "title": "调试浏览器崩溃/连接丢失",
     "handling": "暂停写入，读数标记降级，不伪造 0",
     "recovery": "重启调试 Chrome，重新做账号身份证明后再恢复",
     "error_code": "AUTH_REQUIRED"},
    {"code": "account_or_policy",
     "title": "账号切换/授权过期",
     "handling": "全部真实写停机",
     "recovery": "重新确认授权账号与身份后重新授权（mkt policy enable）",
     "error_code": "AUTH_REQUIRED"},
    {"code": "indeterminate_external_action",
     "title": "点击成功但未知是否发布",
     "handling": "标 indeterminate，保留 target/idempotency，禁止自动重试",
     "recovery": "人工到平台后台核对，用 mkt ledger resolve 记回，再 mkt grow resume --after-reconciliation",
     "error_code": "INDETERMINATE_EXTERNAL_ACTION"},
    {"code": "ledger_or_suppression_corrupt",
     "title": "账本/抑制表损坏",
     "handling": "fail closed，隔离坏数据，不把坏行当成没有",
     "recovery": "修复或恢复账本/抑制表并证明完整性后再恢复",
     "error_code": "INTERNAL_ERROR"},
    {"code": "readings_degraded",
     "title": "网络中断/读数失败",
     "handling": "不伪造 0；按策略停止写或只做不受读数约束的低风险活动",
     "recovery": "恢复读数后核对；读数失败时缺数写取不到，不伪造 0",
     "error_code": "STALE_SOURCE"},
    {"code": "duplicate_instance",
     "title": "运行重复启动",
     "handling": "单实例锁；另实例不执行",
     "recovery": "确认当前实例可被识别；要接管先 mkt grow pause 再 resume",
     "error_code": "INTERNAL_ERROR"},
    {"code": "supply_shortage",
     "title": "内容供给不足/已过期",
     "handling": "标 supply gap，不用旧文案填补",
     "recovery": "按需求单生产新内容，过审后 mkt grow stage 入队",
     "error_code": "INPUT_REQUIRED"},
    {"code": "timezone_switch",
     "title": "两个日期时区切换",
     "handling": "以 RunSpec IANA 时区计算窗口",
     "recovery": "校验时间戳与日配额后再恢复；不要用本机时区顶替",
     "error_code": "REVIEW_REQUIRED"},
)

_MATRIX_BY_CODE = {row["code"]: row for row in FAULT_MATRIX}

#: 首次 live 的默认：一个已验证平台、一种动作、最小配额、无自动扩量。
DEFAULT_ACTIONS_PER_WEEK = 7
DEFAULT_TARGET = None


class RunbookError(RuntimeError):
    """带 C-01 错误码的拒绝：调用方按码决定补资料/申请人审/终止。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code if code in C01_ERROR_CODES else "INTERNAL_ERROR"


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


def _text(value) -> str:
    return str(value if value is not None else "").strip()


def _belongs(campaign: str, run_id: str) -> bool:
    campaign = _text(campaign)
    return campaign == run_id or campaign.startswith(run_id + "-")


def _parse_day(value) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def run_path_for(data_dir, run_id: str) -> Path:
    return Path(data_dir) / "grow" / f"{_text(run_id)}.json"


def _incident_id(run_id: str, kind: str, key: str) -> str:
    """稳定且唯一：同一 run 的同一故障每次列出来都是同一个 ID。"""
    import hashlib
    seed = f"{_text(run_id)}|{_text(kind)}|{_text(key)}"
    return "INC-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]


def _matrix(code: str) -> Dict[str, str]:
    return _MATRIX_BY_CODE.get(code, FAULT_MATRIX[0])


def _load_run(data_dir, run_path=None, run_id: str = ""):
    from core.grow_v2 import GrowRunV2

    path = Path(run_path) if run_path else run_path_for(data_dir, run_id)
    run = GrowRunV2(path)
    return run, run.load()


# ---------------------------------------------------------------------------
# 第一步：读事实、授权、登录态、账号
# ---------------------------------------------------------------------------

def _facts_state(path) -> Dict[str, Any]:
    source = Path(str(path or "")).expanduser()
    if not source.is_file():
        return {"ok": False, "code": "INPUT_REQUIRED",
                "detail": f"找不到产品事实包：{source}",
                "fix": f"mkt grow start --facts {source} --goal <goal-id> "
                       "--dry-run"}
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "code": "INPUT_REQUIRED",
                "detail": f"事实包不是合法 JSON：{exc}",
                "fix": "修好 facts.json（product/icp/value_events）"}
    if not isinstance(payload, dict):
        return {"ok": False, "code": "INPUT_REQUIRED",
                "detail": "事实包必须是 JSON 对象"}
    product = payload.get("product") if isinstance(payload.get("product"), dict) else {}
    missing = [name for name in ("name", "what", "url") if not _text(product.get(name))]
    if missing:
        return {"ok": False, "code": "INPUT_REQUIRED",
                "detail": "产品事实缺字段：" + "、".join(missing),
                "fix": "补齐 product.name / product.what / product.url"}
    return {"ok": True, "facts": payload, "path": str(source.resolve()),
            "product": product,
            "icp": [row for row in (payload.get("icp") or []) if isinstance(row, dict)],
            "value_events": [row for row in (payload.get("value_events") or [])
                             if isinstance(row, dict)],
            "red_lines": [str(x) for x in
                          ((payload.get("constraints") or {}).get("red_lines") or [])]}


def _policy_state(data_dir, actions: Sequence[str],
                  account: str) -> Dict[str, Any]:
    """把常驻授权拆成「动作覆盖 / 账号范围 / 身份记录」三段判断。"""
    from core.execution_policy import get_policy

    try:
        policy = get_policy(Path(data_dir))
    except Exception as exc:  # noqa: BLE001 坏 policy 必须 fail closed
        return {"ok": False, "code": "POLICY_DENIED",
                "detail": f"常驻授权文件读不了：{exc}",
                "fix": "修复或重新生成 policies/routine-marketing.json"}
    if not isinstance(policy, dict) or not policy:
        actions_text = ",".join(sorted(actions)) or "x:reply"
        return {"ok": False, "code": "AUTH_REQUIRED",
                "detail": "还没有常驻授权：真实写会被执行门禁拒绝",
                "fix": f'mkt policy enable --by "$USER" --actions {actions_text} --days 30'}
    if policy.get("revoked"):
        return {"ok": False, "code": "AUTH_REQUIRED",
                "detail": "常驻授权已被撤销",
                "fix": "重新走人工授权（mkt policy enable），不要让 Agent 自签"}
    expires_at = _text(policy.get("expires_at"))
    if expires_at:
        try:
            expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            current = datetime.now(expiry.tzinfo) if expiry.tzinfo else datetime.now()
            if current >= expiry:
                return {"ok": False, "code": "AUTH_REQUIRED",
                        "detail": f"常驻授权已过期：{expires_at}",
                        "fix": "重新人工授权（mkt policy enable --days 30）"}
        except ValueError:
            return {"ok": False, "code": "POLICY_DENIED",
                    "detail": f"授权过期时间不是合法 ISO 时间：{expires_at!r}",
                    "fix": "重新生成授权"}
    allowed = [str(a) for a in (policy.get("allow_actions") or [])]
    missing = [str(a) for a in actions if str(a) not in allowed]
    if missing:
        return {"ok": False, "code": "AUTH_REQUIRED",
                "detail": "常驻授权未覆盖动作：" + "、".join(missing),
                "fix": ('mkt policy enable --by "$USER" --actions '
                        + ",".join(sorted(set(allowed) | set(actions)))
                        + " --days 30")}
    accounts = [str(a) for a in (policy.get("allow_accounts") or [])]
    if accounts and _text(account) not in accounts:
        return {"ok": False, "code": "AUTH_REQUIRED",
                "detail": f"账号 {account!r} 不在授权范围：{accounts}",
                "fix": ('mkt policy enable --by "$USER" --actions '
                        + ",".join(sorted(allowed)) + " --account " + _text(account))}
    if not accounts and _text(account) not in ("", "default"):
        return {"ok": False, "code": "AUTH_REQUIRED",
                "detail": "授权没有登记账号范围，但本次指定了具体账号",
                "fix": "重新授权并带上 --account/--identities"}
    records = ((policy.get("account_identities") or {}).get(_text(account)) or [])
    if policy.get("require_identity") and not records:
        return {"ok": True, "identity_ok": False, "code": "REVIEW_REQUIRED",
                "detail": "授权要求绑定平台身份，但这个账号没有身份记录",
                "fix": ('mkt policy enable --by "$USER" --actions '
                        + ",".join(sorted(allowed)) + " --identity "
                        + (_text(account) or "default") + "=x:<stable-user-id>"),
                "policy": policy, "records": [],
                "require_identity": True, "expires_at": expires_at or None}
    return {"ok": True, "identity_ok": True, "policy": policy,
            "records": records,
            "require_identity": bool(policy.get("require_identity")),
            "expires_at": expires_at or None}


def _login_state(channel: str,
                 login_probe: Optional[Callable[[str], Dict[str, Any]]]):
    from core import session_gate
    if not channel or channel not in session_gate.PROBES:
        return {"channel": channel, "status": "not_applicable", "error": "",
                "detail": "该渠道不用浏览器登录态（如 Email SMTP 凭据），"
                          "真实发送前按渠道自己的凭据检查"}
    probe = login_probe or session_gate.check_login
    try:
        state = probe(channel) or {}
    except Exception as exc:  # noqa: BLE001 探测失败按通道不可用处理
        state = {"channel": channel,
                 "status": session_gate.CDP_UNAVAILABLE,
                 "error": " ".join(str(exc).split())[:160]}
    return state


def _identity_state(data_dir, account: str, policy_state: Dict[str, Any]
                    ) -> Dict[str, Any]:
    if not _text(account):
        return {"ok": True, "code": None,
                "detail": "未指定账号：按 legacy 授权执行，不校验账号健康"}
    try:
        from core.accounts import AccountRegistry
        record = AccountRegistry().get(account)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": "REVIEW_REQUIRED",
                "detail": f"读不到账号 {account}：{exc}",
                "fix": "mkt account add 登记账号（或去掉 --account）"}
    status = _text(record.get("status"))
    score = float((record.get("health") or {}).get("score") or 0)
    if status != "eligible" or score < 60:
        return {"ok": False, "code": "REVIEW_REQUIRED",
                "detail": f"{account}: status={status}, health={score}",
                "fix": "先把账号修到 eligible（mkt account 系列命令），不要带病开闸"}
    return {"ok": True, "code": None,
            "detail": f"{account}: status={status}, health={score}"}


def _auto_channels() -> Dict[str, str]:
    try:
        from core import platform_caps
        return {str(row["platform"]): str(row["tier"])
                for row in platform_caps.matrix()}
    except Exception:  # noqa: BLE001
        return {"email": "auto"}


def _auto_hint() -> str:
    """可自主执行渠道的人话提示；取不到能力矩阵时按 Email 兜底。"""
    try:
        from core import platform_caps
        names = platform_caps.auto_channels()
    except Exception:  # noqa: BLE001
        names = []
    return "、".join(names) or "email"


def _channel_actions(channel: str) -> set:
    try:
        from channels import REGISTRY
        return set(REGISTRY.get(channel, {}).get("actions") or [])
    except Exception:  # noqa: BLE001
        return set()


# ---------------------------------------------------------------------------
# 首批 3 条候选预览（离线、确定、不可直接发）
# ---------------------------------------------------------------------------

_PREVIEW_FORMULAS = ("reply.agree_extend_ask", "reply.contrast_boundary",
                     "reply.koc_peer")
_PREVIEW_ANGLES = (
    "先复述对方的具体问题，再给一个可复算的细节",
    "指出一个常见做法的边界，再给出我们的取舍",
    "引用对方原话里的一句，补一个同类场景的做法",
)


def _preview_candidates(facts: Dict[str, Any], audience: str,
                        limit: int = 3) -> List[Dict[str, Any]]:
    product = (facts.get("product") or {}) if isinstance(facts, dict) else {}
    icp = [row for row in (facts.get("icp") or []) if isinstance(row, dict)]
    what = _text(product.get("what")) or "产品要说清的那件事"
    who = _text((icp[0] if icp else {}).get("hypothesis")) or "目标用户"
    queries: List[str] = []
    try:
        from core import grow_fit
        profile = grow_fit.product_profile(facts)
        queries = [str(q) for q in (grow_fit.auto_queries(profile) or [])]
    except Exception:  # noqa: BLE001 预览不依赖搜索能力
        queries = []
    while len(queries) < limit:
        queries.append(f"{who} 讨论 {what} 的帖子")
    rows = []
    for index in range(limit):
        rows.append({
            "index": index + 1,
            "kind": "reply",
            "formula": _PREVIEW_FORMULAS[index % len(_PREVIEW_FORMULAS)],
            "target_hint": f"讨论「{queries[index]}」的帖子（未读取，需人工确认）",
            "their_problem": f"{who} 在「{what}」上遇到的具体问题（待读原帖核实）",
            "why_we_help": f"{what}：先给可复算的细节，不先做承诺",
            "expected_action": "试用一次最小样例（例如一次对账）",
            "draft_angle": _PREVIEW_ANGLES[index % len(_PREVIEW_ANGLES)],
            "risk": "未读原帖、未核身份：只是预览，不能直接发",
            "needs_review": True,
            "is_sendable": False,
        })
    return rows


def _risk_block(facts: Dict[str, Any], channels: Sequence[str],
                actions: Sequence[str], actions_per_week: int,
                audience: str) -> Dict[str, Any]:
    tiers = _auto_channels()
    gated = [ch for ch in channels if tiers.get(ch) != "auto"]
    from core import grow_schedule as gs
    week = gs.week_start_of(_today(), _today())
    daily = gs.split_week(int(actions_per_week), week)
    return {
        "channels": list(channels),
        "actions": list(actions),
        "actions_per_week": int(actions_per_week),
        "daily_preview": {day: sum(bucket.values())
                          for day, bucket in daily.items()},
        "max_per_day": max([sum(b.values()) for b in daily.values()] or [0]),
        "auto_scale": False,
        "audience": audience,
        "red_lines": list(((facts.get("constraints") or {})
                          .get("red_lines") or [])),
        "gated_channels": gated,
        "note": ("首次 live 只用一个已验证平台、一种动作、最小配额、无自动扩量；"
                 "扩渠道/加量必须重新人审"),
    }


# ---------------------------------------------------------------------------
# 日报订阅：生成与发送是两件事
# ---------------------------------------------------------------------------

def delivery_plan(run_id: str, *, mode: str = "local", owner: str = "",
                  email_authorized: bool = False, env=None) -> Dict[str, Any]:
    import os
    env = os.environ if env is None else env
    mode = _text(mode or "local").lower()
    if mode not in ("local", "email"):
        raise RunbookError("INPUT_REQUIRED",
                           "delivery 只支持 local / email")
    base = {
        "mode": mode,
        "owner": _text(owner),
        "wizard_sends": False,
        "live_send": False,
        "card_dir": f"data/grow/{run_id}/cards",
        "outbox_dir": f"data/grow/{run_id}/outbox",
    }
    if mode == "local":
        return dict(base, email_authorized=False,
                    next_action=("日报默认只写本地文件（cards/ 与 outbox 的 dry-run .eml）；"
                                 "要发邮件需单独授权"))
    if not _text(owner):
        return dict(base, email_authorized=False,
                    next_action=("Email 发送需要收件人：加 --email-owner <邮箱>，"
                                 "并用 --authorize-email 单独授权"))
    missing_env = [key for key in ("MKT_EMAIL_USER", "MKT_EMAIL_APP_PASSWORD")
                   if not _text(env.get(key))]
    if not email_authorized:
        return dict(base, email_authorized=False, missing_env=missing_env,
                    next_action=("Email 发送需要单独授权：加 --authorize-email"
                                 "（并配置 MKT_EMAIL_USER / MKT_EMAIL_APP_PASSWORD）"))
    return dict(base, email_authorized=True,
                live_send=not missing_env, missing_env=missing_env,
                next_action=("发送仍由人执行 mkt grow tick <id> --deliver；"
                             "日报生成与邮件发送是两步，向导不会替你发"))


# ---------------------------------------------------------------------------
# 九步向导
# ---------------------------------------------------------------------------

def _step(name: str, state: str, detail: str, next_action: str,
          *, blocking: bool = False, code: Optional[str] = None,
          evidence: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    title = dict(START_STEPS).get(name, name)
    if state not in STEP_STATES:
        raise RunbookError("INTERNAL_ERROR", f"未知步骤状态：{state}")
    return {"name": name, "title": title, "state": state, "detail": detail,
            "next_action": next_action, "blocking": bool(blocking),
            "error_code": code, "evidence": evidence or {}}


def _slug(value: str) -> str:
    text = re.sub(r"[^a-z0-9-]+", "-", _text(value).lower()).strip("-")
    return text or "grow"


_DELEGATION_STATE = {
    "draft": "NEEDS_INPUT",
    "ready_to_arm": "READY",
    "active": "READY",
    "needs_attention": "NEEDS_REVIEW",
    "paused": "BLOCKED",
    "completed": "DELIVERED",
    "cancelled": "BLOCKED",
}

_STATE_LABELS = {"ok": "就绪", "needs_input": "缺输入",
                  "needs_review": "待复核", "blocked": "阻塞",
                  "pending_human": "待人工"}
