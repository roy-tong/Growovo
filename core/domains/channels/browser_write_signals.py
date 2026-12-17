"""Stop-word tables, platform reset hints, and write session helpers for browser_write."""
from __future__ import annotations

import datetime as _dt
import re
from typing import Optional

STOP_WORDS = {
    "x": ("captcha", "verification", "automation", "rate limit", "429", "suspended",
          "verify your identity", "unusual activity"),
    "github": ("403", "429", "abuse", "rate limit", "422"),
    "discord": ("captcha", "rate limit", "429", "verification", "slowmode"),
}

# TARGET_BLOCKED（目标级永久失败）定义在 ledger：记进账本后由 ledger.no_retry
# 与计划阶段统一拦截，避免同一目标反复重试。
TARGET_FAIL_WORDS = {
    "x": ("article not rendered", "not rendered", "post gone", "post unavailable",
          "this post is unavailable", "tweet unavailable"),
}
# 渠道级退避条件：窗口内不同目标连续失败到该数量，才判定平台在拒绝整批写。
# 平台级信号：一旦出现在页面信号字段里，说明平台在拒绝整个渠道（限流、封控），
# 不需要别的目标佐证，立刻停渠道。其余风控词（verification、automation、
# unusual activity、slowmode）可以是这一条目标自己的问题，要多个不同目标都
# 命中才升级成渠道停止，见 execute() 的 stop-word 分支。
PLATFORM_SIGNALS = {
    "x": ("429", "rate limit", "captcha", "suspended", "verify your identity"),
    # 403 在开放目标上出现过，就是账号层被拒（无权评论 / 被风控），不是目标问题；
    # 锁定或关闭的目标已经在前面按目标级隔离，走不到这里。
    "github": ("429", "rate limit", "abuse", "403"),
    "discord": ("429", "rate limit", "captcha"),
}

CHANNEL_STOP_DISTINCT = 3
FAIL_WINDOW_SEC = 900

#: Local pre-dispatch input/UI failures where NO send button was ever clicked.
#: Finishing the action claim as ``not_dispatched`` lets a subsequent retry
#: proceed cleanly instead of stranding the target under ``action_claim_exists``.
PRE_DISPATCH_RETRYABLE_ERRORS = frozenset({
    "fill did not land",
    "no composer box",
    "no composer after reopen",
    "nav failed",
    "stale modal",
    "media_upload_timeout",
    "media_dom_doc_failed",
    "media_file_input_not_found",
    "article_editor_unavailable",
    "article_dom_dirty",
    "article_lint_failed",
})


class ActionBlocked(RuntimeError):
    """门禁拒绝：不是技术故障，重试也不会变。"""

    def __init__(self, code: str, message: str):
        super().__init__("%s: %s" % (code, message))
        self.code = code


class StopChannel(RuntimeError):
    """平台风控信号：停该渠道，不重试、不绕行。

    `reset_at` 是平台自己说的时间（"try again in 15 minutes"、"retry after 900"），
    能读出来就带上：恢复该听平台的，而不是事后手改一个冷却常量。
    """

    def __init__(self, channel: str, reason: str, reset_at: str = ""):
        super().__init__("%s 停手：%s" % (channel, reason))
        self.channel = channel
        self.reason = reason
        self.reset_at = reset_at


_RESET_PATTERNS = (
    (re.compile(r"(?:try again|retry|please wait|wait)\D{0,20}?(\d+)\s*(?:seconds?|secs?|s)\b",
                re.I), 1),
    (re.compile(r"(?:try again|retry|please wait|wait)\D{0,20}?(\d+)\s*(?:minutes?|mins?|m)\b",
                re.I), 60),
    (re.compile(r"(?:try again|retry|please wait|wait)\D{0,20}?(\d+)\s*(?:hours?|hrs?|h)\b",
                re.I), 3600),
    (re.compile(r"retry[-_ ]after\W{0,4}(\d+)\b", re.I), 1),
)


def reset_hint(text: str, *, now: Optional[_dt.datetime] = None) -> str:
    """从页面/接口信号里读出平台给的恢复时间；读不出就返回空串。

    只认「多久之后可以再来」这种明确表述。X 的日限额页只写"try again later"，
    没有数字，那就返回空——猜一个时间等于把常量换个地方藏。
    """
    low = str(text or "")
    for pattern, unit in _RESET_PATTERNS:
        match = pattern.search(low)
        if not match:
            continue
        try:
            seconds = int(match.group(1)) * unit
        except (TypeError, ValueError):
            continue
        if seconds <= 0 or seconds > 7 * 24 * 3600:
            continue
        moment = (now or _dt.datetime.now().astimezone()) + _dt.timedelta(seconds=seconds)
        return moment.isoformat(timespec="seconds")
    return ""


def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _hit_stop_word(channel: str, text: str) -> str:
    low = str(text or "").lower()
    for word in STOP_WORDS.get(channel, ()):
        if word in low:
            return word
    try:
        from core.bridge import wb as _wb
        shared = _wb._runtime_browser()
        if shared is not None:
            marker = shared.detect_botwall(low)
            if marker:
                return str(marker)
    except Exception:  # noqa: BLE001
        pass
    return ""


def write_session(*, site: str, authorization_token: str, audit=None):
    """Build a shared ``SCOPE_WRITE_AUTHORIZED`` WebBridge session for authorized writes."""
    from core.bridge import wb as _wb

    return _wb.session_for(
        scope="write_authorized",
        site=site,
        authorization_token=authorization_token,
        audit=audit,
    )
