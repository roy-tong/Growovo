#!/usr/bin/env python3
"""CDP 会话助手 —— 自 x-ops-automation 提炼的 PROVEN 模式（架构文档 §2.2）。

约定：先跑仓库根的 launch.command 启动带调试端口的真实 Chrome；
本模块只连接调试端口，不做任何登录、不碰任何凭据。它**不会**创建
WebBridge 受管标签页：调试浏览器和操作者日常浏览器是两个不同的进程，
在一个里面建标签再连另一个执行，会让身份探测与执行落在不同浏览器。
需要操作者已登录浏览器时走 `browser-attach` 传输。
"""
import os
import time

CDP_URL = os.environ.get("MKT_CDP_URL", "http://127.0.0.1:9222")
SITE_PREFIXES = {
    "x": ("https://x.com/", "https://twitter.com/"),
    "gmail": ("https://mail.google.com/",),
    "reddit": ("https://old.reddit.com/", "https://www.reddit.com/"),
    "hn": ("https://news.ycombinator.com/",),
    "linkedin": ("https://www.linkedin.com/",),
}
GOTO_TIMEOUT_MS = int(os.environ.get("MKT_GOTO_TIMEOUT_MS", "20000"))
# 这些是导航被中断（上一次跳转未完成、连接抖动），重试有意义；
# 导航超时（Playwright 自身或 net::ERR_TIMED_OUT）说明页面/线路卡住了，
# 重试只会再赔一遍同样的等待，直接返回 False 交给调用方决定。
_RETRYABLE_NAV = ("ERR_ABORTED", "ERR_CONNECTION", "ERR_NETWORK_CHANGED")
_PLAYWRIGHT = None


def _playwright():
    """进程内复用同一个 Playwright 实例。

    每次 connect 都 sync_playwright().start() 会在同进程第二次调用时报
    「Sync API inside the asyncio loop」；prospects 需要连续读多个主页。
    """
    global _PLAYWRIGHT
    if _PLAYWRIGHT is None:
        from playwright.sync_api import sync_playwright
        _PLAYWRIGHT = sync_playwright().start()
    return _PLAYWRIGHT


def connect(cdp_url=None, site="x", data_dir=None, managed_url=None):
    """连接调试 Chrome，返回 (browser, page)。playwright 延迟导入以便离线测试 core。

    data_dir/managed_url 仅为旧调用签名保留；CDP 路径不会创建 WebBridge 标签页。
    身份探测与执行必须使用同一个 CDP 端点。X 的 CDP 只在显式
    `MKT_X_LEGACY_CDP=1` 时允许，默认 X 任务走 browser-attach。
    """
    if site == "x" and os.environ.get("MKT_X_LEGACY_CDP") != "1":
        raise RuntimeError(
            "x_legacy_cdp_required: 默认 X 任务不走调试浏览器；"
            "请用 browser-attach，或显式 MKT_X_LEGACY_CDP=1 / --legacy-cdp")
    from channels.x.vendor.session_page import connect_browser
    pw = _playwright()
    browser = connect_browser(pw.chromium, cdp_url or CDP_URL)
    ctx = browser.contexts[0] if browser.contexts else browser.new_context()
    page = _reuse_page(ctx, SITE_PREFIXES.get(site, SITE_PREFIXES["x"]))
    return browser, page


def _reuse_page(ctx, url_prefixes=None):
    from channels.x.vendor.session_page import automation_page

    return automation_page(ctx, url_prefixes)


def runtime_module(name: str):
    """Load ``ovo_runtime.<name>`` from installed wheel, OVO_LAB_HOME or sibling checkout."""
    import importlib
    import sys
    from pathlib import Path

    target = f"ovo_runtime.{name}"
    try:
        return importlib.import_module(target)
    except ImportError:
        pass
    env_home = os.environ.get("OVO_LAB_HOME") or os.environ.get("OVO_ACCEPTANCE_HOME")
    candidates = [Path(env_home)] if env_home else []
    for parent in Path(__file__).resolve().parents:
        candidates.append(parent / "ovo-lab")
        candidates.append(parent / "ovo-acceptance")
    for candidate in candidates:
        if (candidate / "ovo_runtime" / f"{name}.py").is_file():
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
            return importlib.import_module(target)
    raise ImportError(f"shared runtime requires ovo-lab ({target})")


def _shared_browser():
    return runtime_module("browser")


def session_for(page, *, scope="write_authorized", site="x", product="growovo",
                authorization_token="", audit=None, lane_lock=None,
                read_scripts=(), ttl_seconds=3600):
    """Wrap one Playwright page in the shared scoped session.

    ``write_authorized`` requires an explicit :class:`AuthorizationGrant`; a
    campaign name is turned into a bounded grant for this site. Read-only
    sessions may execute only the scripts pinned in ``read_scripts``.
    """
    shared = _shared_browser()
    BrowserSession = shared.BrowserSession
    PlaywrightPageTransport = shared.PlaywrightPageTransport

    token = authorization_token or os.environ.get("MKT_WRITE_AUTHORIZATION", "")
    grant = None
    if scope == "write_authorized":
        if not str(token or "").strip():
            raise shared.ScopeViolationError("Growovo write session requires an authorization grant")
        grant = shared.AuthorizationGrant.issue(
            grant_id="growovo:%s" % token,
            issuer="growovo",
            product=product,
            site=site,
            allowed_actions=("tabs", "navigate", "wait_for", "scroll", "read",
                             "download", "screenshot", "fill", "click", "keys",
                             "submit", "evaluate", "query", "cdp_call"),
            allowed_script_hashes=tuple(shared.script_sha256(script)
                                        for script in read_scripts),
            allowed_cdp_methods=("*",),
            ttl_seconds=ttl_seconds,
        )
    catalog = shared.ReadScriptCatalog(read_scripts) if read_scripts else None
    return BrowserSession(
        PlaywrightPageTransport(page), product=product, scope=scope, site=site,
        authorization_grant=grant, read_script_catalog=catalog,
        audit=audit, lane_lock=lane_lock,
    )


def guarded_goto(session, url, *, timeout_ms=None):
    """Navigate through the scoped session (audit + botwall hard stop)."""
    return session.navigate(url, **({"timeout_ms": timeout_ms} if timeout_ms else {}))


def guarded_read(session, *, max_chars=8000):
    return session.read(max_chars=max_chars)


def guarded_evaluate(session, script, *, mutating=False):
    return session.evaluate(script, mutating=mutating).get("value")


def guarded_scroll(session, delta_y):
    return session.scroll(delta_y)


def guarded_screenshot(session, path):
    return session.screenshot(str(path))


def guarded_fill(session, selector, text):
    return session.fill(selector, text)


def guarded_click(session, selector, *, first=False):
    return session.click(selector, first=first)


def emulate_background_focus(page, enabled: bool = True) -> bool:
    """用 CDP 焦点模拟解除后台标签渲染节流，不激活标签、不抢前台焦点。"""
    if hasattr(page, "set_background_focus"):
        try:
            return bool(page.set_background_focus(enabled))
        except Exception:
            return False
    from channels.x.vendor.session_page import emulate_background_focus as _emulate
    return _emulate(page, enabled=enabled)


def release_page(page):
    if hasattr(page, "release_background_focus"):
        try:
            page.release_background_focus()
        except Exception:
            pass
    elif getattr(page, "_ovo_focus_cdp", None) is not None:
        emulate_background_focus(page, False)
    return None


def assert_x_ready(page):
    """调试浏览器若停在 X 登录页，立即给出可行动错误，不把空结果当“没有数据”。"""
    url = str(getattr(page, "url", "") or "").strip()
    low = url.lower()
    if "/login" in low or "i/flow/login" in low:
        raise RuntimeError(
            "x_login_required: 调试浏览器停在 X 登录页；请登录该浏览器，"
            "或改用 browser-attach（如 mkt cycle attach / mkt x stats）")


def safe_goto(page, url, attempts=3, log=None, timeout_ms=None):
    """goto 带重试：只重试可恢复的中断；导航超时直接返回 False，不再重试。"""
    budget = GOTO_TIMEOUT_MS if timeout_ms is None else int(timeout_ms)
    for attempt in range(1, attempts + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=budget)
            return True
        except Exception as exc:
            message = str(exc)
            retryable = any(marker in message for marker in _RETRYABLE_NAV)
            if log:
                label = "，不重试" if not retryable else ""
                log(f"goto 失败({attempt}/{attempts}{label}): {message[:120]}", "WARN")
            if not retryable or attempt >= attempts:
                return False
            time.sleep(3)
    return False


def type_slow(locator, text, delay=0.012, post_wait=0.8):
    """逐字符输入（事件完整、人类节奏）——所有 CDP 写路径统一用这个。"""
    locator.click()
    time.sleep(0.3)
    locator.press_sequentially(text, delay=int(delay * 1000), timeout=60000)
    time.sleep(post_wait)


def read_back(locator):
    """回读编辑器文本（contenteditable 用 inner_text，textarea 用 input_value）。"""
    try:
        tag = locator.evaluate("el => el.tagName.toLowerCase()")
    except Exception:
        tag = ""
    if tag == "textarea" or tag == "input":
        return locator.input_value()
    return locator.inner_text()
