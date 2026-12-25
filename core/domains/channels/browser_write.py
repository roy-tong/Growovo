"""browser-attach 传输适配器；由 core.action_runner 统一调用。

每次写都按同一顺序过门：暂停总闸 → DNC → owner-attested 授权 → 页面内身份观测
→ 频道日预算 → 执行 → 回读命中 → 账本。回读不命中记 indeterminate，绝不记成功。
遇到验证码/限流/风控关键词立刻抛 StopChannel，由上层停该渠道。这里只写一次账本；
action_runner 负责规范回执、任务结果与统一操作日志，不重复记账或预留额度。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from core.browser_attach import (BridgeError, BrowserAttach,
                             observe_identity_with_retry)
from core.bridge import discord_engine, gh_post, x_engine
from core.protected_content import is_target_suppressed, mark_protected
from core.ledger import Ledger, TARGET_BLOCKED
from core.platform_compliance import (
    ComplianceError, load_owner_attested, require_owner_attested_browser_write,
)
from core.safety import is_paused

from .browser_write_signals import (
    ActionBlocked,
    CHANNEL_STOP_DISTINCT,
    FAIL_WINDOW_SEC,
    PLATFORM_SIGNALS,
    PRE_DISPATCH_RETRYABLE_ERRORS,
    STOP_WORDS,
    StopChannel,
    TARGET_FAIL_WORDS,
    _hit_stop_word,
    _now,
    reset_hint,
    write_session,
)


# 风控词只许在「页面信号」字段里找。引擎结果同时带回读到的正文（`content`、
# `readback.lastText`、`text`、`permalink` 等），若整包扫一遍，被回复的那条
# 消息里写了 "verification" 或有人在吐槽 "rate limit"，一次普通的回读未命中
# 就会把整条渠道停掉——2026-11-29 的 Discord 停手记录就是这么误判出来的，
# 当时只能手工删掉 stop 记录才能继续跑。
SIGNAL_KEYS = frozenset({
    "err", "error", "reason", "detail", "signal", "hits", "banner", "toast",
    "stop", "blocked", "code",
})


def _signal_text(value, signal: bool = False) -> str:
    """只取引擎结果里信号字段下的文本；回读到的正文一律不进风控词判定。"""
    if isinstance(value, dict):
        parts = (_signal_text(item, signal or str(key) in SIGNAL_KEYS)
                 for key, item in value.items())
        return "\n".join(part for part in parts if part)
    if isinstance(value, (list, tuple, set)):
        parts = (_signal_text(item, signal) for item in value)
        return "\n".join(part for part in parts if part)
    return str(value) if signal and value not in (None, "") else ""


def _github_issue_ref(target: str):
    """从 Issue URL 或 owner/repo#123 提取 (repo, number)。"""
    text = str(target or "").strip()
    match = re.search(r"github\.com/([^/\s]+)/([^/\s]+)/issues/(\d+)", text, re.I)
    if match:
        return "%s/%s" % (match.group(1), match.group(2)), match.group(3)
    match = re.match(r"^([^/\s#]+)/([^#\s]+)#(\d+)$", text)
    if match:
        return "%s/%s" % (match.group(1), match.group(2)), match.group(3)
    return None


def _github_issue_unavailable(target: str):
    """403 出现时回查目标：True=锁定/关闭，False=开放，None=查不到。

    锁定或关闭的 Issue 返回 403 是目标级失败，不应停掉整条 GitHub 渠道；
    开放目标仍返回 403，或状态查不到时，保守按渠道级风控处理。
    """
    ref = _github_issue_ref(target)
    if not ref:
        return None
    try:
        info = gh_post.issue(ref[0], ref[1])
    except Exception:
        return None
    if not info.get("ok"):
        return None
    if info.get("locked"):
        return True
    return str(info.get("state") or "").lower() != "open"


def _suppressed(data_dir, target: str) -> bool:
    return is_target_suppressed(data_dir, target)


def _ledger(data_dir) -> Ledger:
    return Ledger(Path(data_dir) / "ledger.jsonl")


def _parse_gh_target(target: str):
    """接受 'issue:owner/repo#123'、'owner/repo#123' 或 issue/PR 的网页 URL。"""
    text = str(target or "").strip()
    if text.startswith("issue:"):
        text = text[len("issue:"):]
    m = re.match(r"^([\w.-]+/[\w.-]+)#(\d+)$", text)
    if m:
        return m.group(1), int(m.group(2))
    m = re.search(r"github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/(\d+)", text)
    if m:
        return m.group(1), int(m.group(2))
    raise ActionBlocked("target_invalid", "GitHub 目标需为 owner/repo#123 或 issue/PR 链接：%r" % text)


def _write_body(data_dir, channel: str, text: str) -> Path:
    outbox = Path(data_dir) / "state" / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    path = outbox / ("%s-%s.md" % (channel, uuid.uuid4().hex[:10]))
    path.write_text(text, encoding="utf-8")
    return path


def _fail_state(data_dir, channel: str) -> Path:
    return Path(data_dir) / "state" / ("fail-%s.json" % channel)


def _bump_fail(data_dir, channel: str, target: str = "") -> Dict[str, int]:
    """记一次渠道内失败，返回窗口内的失败总量与不同目标数。

    只按总次数计数会把"同一目标反复失败"误判成平台在拒绝整批写，
    所以额外记录目标集合：只有窗口内多个不同目标都失败，才允许停渠道。
    """
    path = _fail_state(data_dir, channel)
    now = _dt.datetime.now().timestamp()
    data: Dict[str, Any] = {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except Exception:
        data = {}
    try:
        count = int(data.get("count") or 0)
    except (TypeError, ValueError):
        count = 0
    raw_targets = data.get("targets") if isinstance(data.get("targets"), dict) else {}
    fresh: Dict[str, float] = {}
    for key, stamp in raw_targets.items():
        try:
            if now - float(stamp) <= FAIL_WINDOW_SEC:
                fresh[str(key)] = float(stamp)
        except (TypeError, ValueError):
            continue
    if target:
        fresh[str(target)] = now
    count += 1
    distinct = len(fresh) if target else 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"count": count, "distinct": distinct, "targets": fresh,
                                "at": _now()}, ensure_ascii=False), encoding="utf-8")
    return {"count": count, "distinct": distinct}


def _clear_fail(data_dir, channel: str) -> None:
    path = _fail_state(data_dir, channel)
    if path.exists():
        try:
            path.unlink()
        except OSError:
            pass


def _send_attempted(channel: str, engine: Dict[str, Any]) -> bool:
    """发送控件已被触发，但后续客户端确认或回读可能失败。"""
    if not isinstance(engine, dict):
        return False
    if channel == "discord":
        return bool((engine.get("enter") or {}).get("ok"))
    if channel == "x":
        attempts = [engine, engine.get("send"), engine.get("sent")]
        return any(isinstance(item, dict) and (
            bool(item.get("ok")) or bool(item.get("clickedAt"))
            or item.get("clickMs") is not None) for item in attempts[1:])
    return False


def preconnect_write_guard(channel: str, action: str, data_dir) -> None:
    """Pre-connect authorization & account-quota policy check before BrowserAttach."""
    from core import platform_compliance as _pc
    try:
        _pc.check_owner_attested_preconnect(channel, action, data_dir, actual_transport="browser-attach")
    except ComplianceError as exc:
        raise ActionBlocked(exc.code, str(exc)) from exc
    from core.throttle import Throttle, ThrottleError
    try:
        Throttle(Path(data_dir) / "state", strict=True).check_account_policy_config(channel)
    except ThrottleError as exc:
        raise ActionBlocked("account_policy_invalid", str(exc)) from exc


def execute(channel: str, action: str, data_dir, *, text: str, target: Optional[str] = None,
            go: bool = False, campaign: str = "", actor: str = "",
            media=None, title: str = "", log=print) -> Dict[str, Any]:
    """跑一条 browser-attach 写；返回含 ok / result / evidence 的结果字典。

    actor 是这条动作针对的外部对象（GitHub 作者、X handle、Discord 用户名），
    用于每夜每对象动作上限；target 是投递位置（issue、推文 URL、频道 ID）。
    """
    channel = str(channel).lower()
    action = str(action).lower()
    text = str(text or "").strip()
    title = str(title or "").strip()
    media_list = ([str(media)] if isinstance(media, (str, Path))
                  else [str(m) for m in (media or ()) if str(m).strip()])
    if (channel, action) not in {
            ("x", "reply"), ("x", "publish"), ("x", "engage"), ("x", "quote"), ("x", "article"),
            ("github", "reply"),
            ("discord", "publish"), ("discord", "reply")}:
        raise ActionBlocked("unsupported", "browser-attach 不支持 %s/%s" % (channel, action))
    if action != "engage" and not text:
        raise ActionBlocked("text_empty", "正文为空，拒绝发送")
    if action == "article" and not title:
        raise ActionBlocked("title_required", "X Article 发布必须给出非空标题（title）")
    if action in ("reply", "engage", "quote") and not target:
        raise ActionBlocked("target_required", "回复、引用或互动必须给出目标")
    if media_list and channel == "x":
        try:
            media_list = x_engine.validate_media_paths(media_list)
        except ValueError as exc:
            raise ActionBlocked("media_invalid", str(exc)) from exc
    if is_paused(data_dir):
        raise ActionBlocked("paused", "全局暂停中（mkt pause --off 恢复）——写操作拒跑")
    if target and _suppressed(data_dir, target):
        raise ActionBlocked("suppressed", "目标在抑制名单（DNC/bounced/suppressed）: %s" % target)

    ledger = _ledger(data_dir)
    ref = "ba:%s:%s:%s" % (channel, action, uuid.uuid4().hex[:10])
    done_states = ("committed",)
    content_key = hashlib.sha1((title + "\n" + text)[:200].encode("utf-8")).hexdigest()[:12] \
        if action in ("publish", "article") else ""
    if action in ("reply", "quote") and target and ledger.already(channel=channel, target=str(target),
                                                       ok=done_states):
        return {"ok": True, "skipped": True, "reason": "already_done", "target": target, "ref": ref}
    if action in ("reply", "quote") and target and ledger.already(
            channel=channel, target=str(target), ok=("unavailable_or_unrenderable",)):
        return {"ok": False, "skipped": True, "result": "target_rejected",
                "target": target, "ref": ref, "reason": "target_isolated"}
    if action in ("reply", "quote") and target and ledger.already(channel=channel, target=str(target),
                                                       ok=TARGET_BLOCKED):
        # 目标级永久失败：换正文、换波次都不会成功，别再打同一个目标。
        return {"ok": True, "skipped": True, "reason": "target_isolated",
                "target": target, "ref": ref, "result": "target_rejected",
                "error": "不重试名单拦截（indeterminate/no-dm/bounced/suppressed）: " + str(target)}
    if action in ("publish", "article"):
        for row in ledger.results(channel=channel, action=action):
            if row.get("result") not in done_states:
                continue
            if row.get("content_key") and row.get("content_key") == content_key:
                return {"ok": True, "skipped": True, "reason": "already_done_content",
                        "target": target, "content_key": content_key, "ref": ref}
    if not go:
        preview_extra: Dict[str, Any] = {}
        if channel == "x" and action == "article":
            from core.domains.channels import x_article
            lint = x_article.lint_article(
                title, text,
                cover_image=(media_list[0] if media_list else ""),
                inline_images=media_list[1:],
            )
            preview_extra["lint"] = lint
            if not lint["ok"]:
                raise ActionBlocked("article_lint_failed",
                                    "X Article 预检未通过：%s" % json.dumps(lint["errors"], ensure_ascii=False))
        ledger.append(channel=channel, transport="browser-attach", action=action,
                      campaign=campaign, target=target or "", result="dry-run", ref=ref,
                      detail="dry-run preview; no external write")
        return {"ok": True, "dry": True, "channel": channel, "action": action,
                "target": target, "text_len": len(text), "media_count": len(media_list),
                "ref": ref, **preview_extra}

    preconnect_write_guard(channel, action, data_dir)

    attach = BrowserAttach()
    tab = attach.ensure_managed_tab(
        data_dir, channel,
        {"x": "https://x.com/home", "github": "https://github.com/notifications",
         "discord": "https://discord.com/channels/@me"}[channel],
        group_title="OVO engagement cycle",
        prefer_visible=False)
    focus = {"used": False, "before": "", "after": ""}
    if channel == "x":
        visibility = attach.probe_visibility(tab)
        focus["before"] = visibility
        if visibility != "visible":
            # 后台标签页不渲染时间线；先用 CDP 焦点模拟恢复，不激活标签页。
            attempt = attach.focus_emulation(tab, True)
            recovered = attach.probe_visibility(tab) if attempt.get("ok") else ""
            focus["after"] = recovered
            if not (attempt.get("ok") and recovered == "visible"):
                if attempt.get("ok"):
                    attach.focus_emulation(tab, False)
                raise ActionBlocked(
                    "tab_hidden",
                    "X 标签页 visibilityState=%r（后台或屏幕锁定），焦点模拟不可用："
                    "本条不发送、不占额度" % visibility)
            focus["used"] = True
    identity = observe_identity_with_retry(attach, channel, tab, log=log)
    from core import scheduled_scope
    try:
        scheduled_scope.check_identity(channel, identity.get("handle"))
    except scheduled_scope.ScopeError as exc:
        raise ActionBlocked(str(exc), str(exc)) from exc
    try:
        permit = require_owner_attested_browser_write(
            channel, action, data_dir, go=True,
            actual_transport="browser-attach", identity=identity)
    except ComplianceError as exc:
        raise ActionBlocked(exc.code, str(exc)) from exc
    from core.bridge import wb as _wb
    site_name = {"x": "x.com", "github": "github.com", "discord": "discord.com"}[channel]

    from core import action_claims
    claim_key = action_claims.stable_key(channel, action, target, text, identity["handle"])
    try:
        action_claims.claim(data_dir, key=claim_key)
    except action_claims.DuplicateAction as exc:
        return {"ok": False, "channel": channel, "action": action, "target": target,
                "ref": ref, "result": "rejected", "ledger_result": "rejected",
                "previous_claim_state": exc.state, "dispatched": False,
                "reason": "action_claim_exists", "claim_key": claim_key}

    from core.throttle import Throttle, ThrottleError
    try:
        Throttle(Path(data_dir) / "state",
                 account=identity.get("handle") or "", strict=True).reserve(channel, action, 1)
    except ThrottleError as exc:
        action_claims.finish(data_dir, key=claim_key, result="not_dispatched")
        raise ActionBlocked("quota_exhausted", str(exc)) from exc

    result: Dict[str, Any] = {"ok": False, "channel": channel, "action": action,
                              "target": target, "ref": ref, "identity": identity,
                              "identity_handle": identity["handle"],
                              "authorization": permit, "focus_emulation": focus}
    written = ""
    action_claims.phase(data_dir, key=claim_key, phase="dispatching")
    plan_sha256 = "sha256:" + hashlib.sha256(json.dumps({
        "channel": channel,
        "action": action,
        "target": target,
        "text": text,
        "ref": ref,
        "account": identity.get("handle") or "",
    }, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    allowed_targets = (target,) if str(target).startswith(("http://", "https://")) else ()
    needs_x_cdp = (channel == "x" and action in ("reply", "publish", "quote", "article"))
    write_actions = (
        _wb.WRITE_WINDOW_ACTIONS + ("cdp_call",)
        if (channel == "discord" or needs_x_cdp)
        else _wb.WRITE_WINDOW_ACTIONS
    )
    if channel == "discord":
        write_cdp_methods = ("Input.insertText",)
    elif needs_x_cdp:
        write_cdp_methods = (
            ("Input.insertText", "DOM.setFileInputFiles")
            if media_list
            else ("Input.insertText",)
        )
    else:
        write_cdp_methods = ()
    _write_ctx = _wb.write_window_session(
        site=site_name,
        account_ref=identity.get("handle") or "",
        task_id=ref,
        plan_sha256=plan_sha256,
        allowed_actions=write_actions,
        allowed_targets=allowed_targets,
        allowed_cdp_methods=write_cdp_methods,
        data_dir=data_dir,
    )
    try:
        _session = _write_ctx.__enter__()
    except Exception as exc:
        action_claims.finish(data_dir, key=claim_key, result="not_dispatched")
        code = "site_lease_busy" if "lease" in type(exc).__name__.lower() or "lease" in str(exc).lower() else "write_auth_denied"
        raise ActionBlocked(code, str(exc)) from exc
    if _session is not None:
        result["session_audit_id"] = _session.audit.session_id
        result["grant_id"] = _session._grant_id()
    try:
        if channel == "x" and action == "reply":
            out = (x_engine.reply_native(tab, str(target), text, media=media_list)
                   if media_list else x_engine.reply_native(tab, str(target), text))
            result["engine"] = out
            if out.get("ok"):
                status = out.get("status") or {}
                sid = str(status.get("id") or "")
                if sid.isdigit():
                    written = sid
                    result["status_binding"] = str(status.get("source") or "")
                    result["readback_ref"] = sid
                    try:
                        from core import telemetry as _telemetry
                        _telemetry.emit("capability.completed", status="completed",
                                        product_event="growth.action.readback",
                                        details={"stage_id": "readback",
                                                 "reason_code": "readback_ok"})
                    except Exception:
                        pass
                    result["ok"] = True
                else:
                    key = "k%d" % (abs(hash(target)) % 10 ** 8)
                    got = x_engine.readback(tab, identity["handle"],
                                            [{"key": key, "prefix": text[:40],
                                              "url": str(target)}]) or {}
                    written = str(got.get(key) or "")
                    result["status_binding"] = "readback" if written else ""
                    result["readback_ref"] = written
                    result["ok"] = bool(written)
        elif channel == "x" and action == "publish":
            out = (x_engine.original(tab, text, media=media_list)
                   if media_list else x_engine.original(tab, text))
            result["engine"] = out
            if out.get("ok"):
                status = out.get("status") or {}
                sid = str(status.get("id") or "")
                if sid.isdigit():
                    written = sid
                    result["status_binding"] = str(status.get("source") or "")
                    result["readback_ref"] = sid
                    result["ok"] = True
                else:
                    key = "k%d" % (abs(hash(text[:40])) % 10 ** 8)
                    got = x_engine.readback(tab, identity["handle"],
                                            [{"key": key, "prefix": text[:40]}]) or {}
                    written = str(got.get(key) or "")
                    result["status_binding"] = "readback" if written else ""
                    result["readback_ref"] = written
                    result["ok"] = bool(written)
        elif channel == "x" and action == "quote":
            out = (x_engine.quote_native(tab, str(target), text, media=media_list)
                   if media_list else x_engine.quote_native(tab, str(target), text))
            result["engine"] = out
            if out.get("ok"):
                status = out.get("status") or {}
                sid = str(status.get("id") or "")
                if sid.isdigit():
                    written = sid
                    result["status_binding"] = str(status.get("source") or "")
                    result["readback_ref"] = sid
                    result["ok"] = True
                else:
                    key = "k%d" % (abs(hash(text[:40])) % 10 ** 8)
                    got = x_engine.readback(tab, identity["handle"],
                                            [{"key": key, "prefix": text[:40]}]) or {}
                    written = str(got.get(key) or "")
                    result["status_binding"] = "readback" if written else ""
                    result["readback_ref"] = written
                    result["ok"] = bool(written)
        elif channel == "x" and action == "article":
            from core.domains.channels import x_article
            out = x_article.publish_article_native(
                tab, title, text,
                cover_image=(media_list[0] if media_list else ""),
                inline_images=media_list[1:],
            )
            result["engine"] = out
            if out.get("ok"):
                status = out.get("status") or {}
                sid = str(status.get("id") or "")
                if sid.isdigit():
                    written = sid
                    result["status_binding"] = str(status.get("source") or "article_publish")
                    result["readback_ref"] = sid
                    result["ok"] = True
        elif channel == "x" and action == "engage":
            raw_target = str(target or "").strip()
            if raw_target.startswith("follow:"):
                out = x_engine.follow_native(tab, raw_target[len("follow:"):])
            elif raw_target.startswith("like:"):
                out = x_engine.like_native(tab, raw_target[len("like:"):])
            elif raw_target.startswith("@"):
                out = x_engine.follow_native(tab, raw_target)
            elif raw_target.startswith(("https://x.com/", "https://twitter.com/")):
                out = x_engine.like_native(tab, raw_target)
            else:
                raise ActionBlocked(
                    "target_invalid",
                    "X engage 目标需为 follow:@handle、like:<tweet_url>、@handle 或推文 URL：%r" % raw_target)
            result["engine"] = out
            result["ok"] = bool(out.get("ok"))
            result["readback_ref"] = str(out.get("url") or out.get("target") or "")
            if result["ok"]:
                result["receipt"] = {"target": str(out.get("target") or raw_target), "kind": str(out.get("kind") or "engage")}
        elif channel == "github":
            repo, num = _parse_gh_target(str(target))
            body = _write_body(data_dir, "github", text)
            out = gh_post.post(repo, num, str(body))
            result["engine"] = out
            if out.get("ok"):
                check = gh_post.verify(repo, num, text[:60])
                result["readback_ref"] = check.get("url") or ""
                result["ok"] = bool(check.get("ok"))
                if result["ok"] and check.get("url"):
                    result["receipt"] = {"url": str(check["url"])}
        else:
            channel_id = str(target or "")
            if action == "reply":
                cid, sep, mid = channel_id.partition(":")
                if not (sep and cid.isdigit() and mid.isdigit()):
                    raise ActionBlocked(
                        "target_invalid",
                        "Discord 回复目标必须是 channel_id:message_id：%r" % channel_id)
                out = discord_engine.reply(tab, cid, mid, text)
                result["engine"] = out
                result["readback_ref"] = str(out.get("readback") or "")[:200]
                result["ok"] = bool(out.get("ok"))
                server_id = str(out.get("serverId") or "")
                if result["ok"] and server_id.isdigit():
                    result["receipt"] = {"id": server_id, "reply_to": mid}
            else:
                if not channel_id.isdigit():
                    raise ActionBlocked("target_invalid", "Discord 目标必须是频道 ID：%r" % channel_id)
                out = discord_engine.post(tab, channel_id, text)
                result["engine"] = out
                result["readback_ref"] = str(out.get("readback") or "")[:200]
                result["ok"] = bool(out.get("ok"))
                server_id = str(out.get("serverId") or "")
                if result["ok"] and server_id.isdigit():
                    # serverId 是回读到的消息 snowflake；没有完整证据时不编造 permalink。
                    result["receipt"] = {"id": server_id}
        action_claims.phase(data_dir, key=claim_key, phase="acknowledged")
        if channel == "discord" and result["ok"]:
            actual_author = str(out.get("author") or "").strip().lstrip("@").casefold()
            expected_author = str(identity["handle"] or "").strip().lstrip("@").casefold()
            readback = out.get("readback") or {}
            # TEXT_PRESENT 兜底已确认正文存在且状态为 confirmed 时，DOM 作者选择器可能失效；
            # 此时接受空 author，但保留 readback 证据供复核。
            text_confirmed = bool(readback.get("confirmed") and readback.get("text_present"))
            if not actual_author and text_confirmed:
                pass
            elif not actual_author or actual_author != expected_author:
                result["ok"] = False
                result.pop("receipt", None)
                result["error"] = ("readback_identity_mismatch" if actual_author
                                   else "readback_identity_missing")
        if channel == "x" and result["ok"] and written.isdigit():
            # readback 目前只证明前缀命中；ID/permalink 可落证，但不伪称全文哈希一致。
            result["receipt"] = {
                "id": written,
                "url": "https://x.com/%s/status/%s" % (identity["handle"], written),
            }
    except x_engine.Stop as exc:
        ledger.append(channel=channel, transport="browser-attach", action=action,
                      campaign=campaign, target=str(target or "-"), result="rejected",
                      ref=ref, detail="平台风控信号：%s" % exc,
                      identity_handle=identity["handle"], actor=actor)
        action_claims.finish(data_dir, key=claim_key, result="rejected")
        raise StopChannel(channel, str(exc), reset_at=reset_hint(str(exc))) from exc
    except _wb.IndeterminateWrite as exc:
        # Transport response lost after write submission: never auto-retry.
        result.update(
            error=str(exc),
            dispatch_unknown=True,
            operation_id=exc.operation_id or _wb.last_operation_id(),
        )
    except BridgeError as exc:
        # The adapter has been called. Losing its response cannot prove no write.
        result.update(
            error=str(exc),
            dispatch_unknown=True,
            operation_id=_wb.last_operation_id(),
        )
    except ActionBlocked:
        action_claims.finish(data_dir, key=claim_key, result="not_dispatched")
        raise
    except Exception as exc:  # 引擎内部异常：结果未知，记 indeterminate
        result.update(
            error="%s: %s" % (type(exc).__name__, str(exc)[:300]),
            dispatch_unknown=True,
            operation_id=getattr(exc, "operation_id", "") or _wb.last_operation_id(),
        )
    finally:
        _write_ctx.__exit__(None, None, None)
        if not result.get("operation_id"):
            op_id = _wb.last_operation_id()
            if op_id:
                result["operation_id"] = op_id
        if focus["used"]:
            attach.focus_emulation(tab, False)

    if channel == "x" and str((result.get("engine") or {}).get("err") or "") == "protected_account":
        mark_protected(data_dir, str(target), evidence="protected_account")
        action_claims.finish(data_dir, key=claim_key, result="skipped")
        return dict(result, ok=True, skipped=True, reason="protected_account",
                    result="skipped", ledger_result="skipped")

    engine_text = json.dumps(result.get("engine") or {}, ensure_ascii=False)
    # 风控词只看信号字段：回读到的正文里出现同样的词不代表平台在拦我们。
    stop_word = _hit_stop_word(channel, _signal_text(result.get("engine"))
                               if not result["ok"] else "")
    if stop_word and not result["ok"]:
        detail = "页面出现风控关键词 %r" % stop_word
        if channel == "github" and stop_word == "403" and \
                _github_issue_unavailable(target) is True:
            # 锁定或关闭的 Issue 返回 403 是目标级失败：隔离这个目标，继续下一个。
            # 开放目标仍 403，或状态查不到时，走下面的渠道级停手。
            ledger.append(channel=channel, transport="browser-attach", action=action,
                          campaign=campaign, target=str(target or "-"), result="target_rejected",
                          ref=ref, detail="GitHub 403：目标 Issue 已锁定或关闭",
                          identity_handle=identity["handle"], actor=actor)
            action_claims.finish(data_dir, key=claim_key, result="target_rejected")
            result["ledger_result"] = "target_rejected"
            result["result"] = "target_rejected"
            result["target_isolated"] = True
            result["error"] = "目标 Issue 已锁定或关闭，403 按目标级失败隔离，不再重试"
            log("[%s/%s] target_rejected %s" % (channel, action, result["error"]))
            return result
        if channel == "github" and stop_word == "422":
            # 422 多为该条正文/目标被拒（重复内容、已关闭、触发过滤），属目标级失败：
            # 隔离这个目标，不把整条 GitHub 渠道停掉。只有窗口内多个不同目标都 422，
            # 才说明平台在拒绝整批写，此时才停渠道。
            bump = _bump_fail(data_dir, channel, str(target or ""))
            ledger.append(channel=channel, transport="browser-attach", action=action,
                          campaign=campaign, target=str(target or "-"), result="target_rejected",
                          ref=ref, detail=detail,
                          identity_handle=identity["handle"], actor=actor)
            result["ledger_result"] = "target_rejected"
            result["result"] = "target_rejected"
            result["target_isolated"] = True
            result["error"] = ("本目标 GitHub 422（正文被拒或目标不可评论），当夜不再重试；"
                               "窗口内不同目标失败 %d 个" % bump["distinct"])
            log("[%s/%s] target_rejected %s" % (channel, action, result["error"]))
            action_claims.finish(data_dir, key=claim_key, result="target_rejected")
            if bump["distinct"] >= CHANNEL_STOP_DISTINCT:
                raise StopChannel(channel, "窗口内 %d 个不同目标连续 422，判定平台拒绝整批写"
                                  % bump["distinct"])
            return result
        # 到这里是「通用风控词」：它可能是平台在拒绝整批写，也可能只是这一条
        # 目标自己的问题。判据不能是一次读取——平台级信号（429、rate limit、
        # captcha、suspended）出现即停；其余风控词要窗口内多个不同目标都命中
        # 才停渠道，第一个目标先隔离。渠道停止是二值判决，输入不该是一次页面
        # 观察（根因 C：读侧被当成布尔事实）。
        bump = _bump_fail(data_dir, channel, str(target or ""))
        if stop_word not in PLATFORM_SIGNALS.get(channel, ()) \
                and bump["distinct"] < CHANNEL_STOP_DISTINCT:
            ledger.append(channel=channel, transport="browser-attach", action=action,
                          campaign=campaign, target=str(target or "-"),
                          result="target_rejected", ref=ref,
                          detail="%s（单目标，%d 个不同目标内未复现）" % (detail, bump["distinct"]),
                          identity_handle=identity["handle"], actor=actor)
            action_claims.finish(data_dir, key=claim_key, result="target_rejected")
            result["ledger_result"] = "target_rejected"
            result["result"] = "target_rejected"
            result["target_isolated"] = True
            result["error"] = ("本目标出现风控词 %r，窗口内不同目标仅 %d 个：先隔离这个目标，"
                               "不停渠道；再出现 %d 个不同目标才算平台级"
                               % (stop_word, bump["distinct"], CHANNEL_STOP_DISTINCT))
            log("[%s/%s] target_rejected %s" % (channel, action, result["error"]))
            return result
        ledger.append(channel=channel, transport="browser-attach", action=action,
                      campaign=campaign, target=str(target or "-"), result="rejected",
                      ref=ref, detail=detail,
                      identity_handle=identity["handle"], actor=actor)
        action_claims.finish(data_dir, key=claim_key, result="rejected")
        raise StopChannel(channel, "页面出现 %r" % stop_word,
                          reset_at=reset_hint(_signal_text(result.get("engine"))))

    engine = result.get("engine") or {}
    render_lost = (not result["ok"] and channel in TARGET_FAIL_WORDS
                   and any(word in engine_text.lower()
                           for word in TARGET_FAIL_WORDS[channel]))
    if result["ok"]:
        state = "committed"
        _clear_fail(data_dir, channel)
    elif result.get("dispatch_unknown") or written or engine.get("ok") or _send_attempted(channel, engine):
        state = "indeterminate"
    elif render_lost:
        # 目标本身打不开（推文已删/客户端渲染失败）：换正文也不会成功，当夜隔离。
        state = "unavailable_or_unrenderable"
        result["target_isolated"] = True
        result["gone"] = True
    else:
        state = "failed"
    detail = (result.get("error") or engine.get("err") or "") if not result["ok"] else ""
    if detail and engine:
        detail = "%s | %s" % (detail, json.dumps(engine, ensure_ascii=False)[:1200])
    ledger.append(channel=channel, transport="browser-attach", action=action,
                  campaign=campaign, target=str(target or "-"), result=state, ref=ref,
                  evidence=result.get("readback_ref") or "",
                  identity_handle=identity["handle"], actor=actor,
                  detail=str(detail)[:1200], content_key=content_key,
                  mode="owner_attested_session")
    claim_state = state
    err_code = str(engine.get("err") or "").strip().lower()
    if (
        state == "failed"
        and not result.get("dispatch_unknown")
        and not written
        and not _send_attempted(channel, engine)
        and err_code in PRE_DISPATCH_RETRYABLE_ERRORS
    ):
        claim_state = "not_dispatched"
        result["pre_dispatch_retryable"] = True
    action_claims.finish(data_dir, key=claim_key, result=claim_state)
    result["claim_key"] = claim_key
    result["claim_state"] = claim_state
    result["ledger_result"] = state
    result["result"] = "success" if state == "committed" else state
    log("[%s/%s] %s%s" % (channel, action, state,
                          "" if result["ok"] else " (%s)" % (detail or "回读未命中")))
    return result


def pending_authorization(data_dir) -> Dict[str, Any]:
    """给 CLI 展示用：三个平台当前授权窗口与停止条件（不触发任何动作）。"""
    out = {}
    for platform in ("x", "github", "discord"):
        auth = load_owner_attested(data_dir, platform)
        out[platform] = {
            "present": bool(auth),
            "route": auth.get("route"),
            "approved_by": auth.get("approved_by"),
            "window": [auth.get("window_start"), auth.get("window_end")],
            "scopes": auth.get("scopes") or [],
            "revoked": bool(auth.get("revoked")),
        }
    return out
