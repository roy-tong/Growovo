"""WebBridge-backed background page adapter for non-intrusive channel execution.

Runs channel read/write operations inside a dedicated WebBridge managed tab
without launching debug Chrome (9222), without stealing foreground focus, and
without hijacking the user's active browser tab.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import re
import time
from typing import Any, Dict, Iterable, Optional, Tuple

from core.browser_attach import BrowserAttach
from core.bridge import wb

LEGACY_CDP_ENV = "MKT_LEGACY_CDP"

_JS_LOCATION_HREF = "location.href"
_JS_DOCUMENT_TITLE = "document.title || ''"
_JS_BODY_TEXT = "(document.body && document.body.innerText) || ''"

# Static pinned helper scripts for channel DOM reads/writes (zero dynamic JS
# interpolation for known selectors; safe with ReadScriptCatalog / write grants).
_STATIC_COUNT_SCRIPTS: Dict[str, str] = {
    ".search-result": "document.querySelectorAll('.search-result').length",
    ".usertext-edit": "document.querySelectorAll('.usertext-edit').length",
    ".artdeco-modal": "document.querySelectorAll('.artdeco-modal').length",
    "button:has-text('Connect')": (
        "Array.from(document.querySelectorAll('button')).filter(b => "
        "/connect/i.test(b.innerText || b.getAttribute('aria-label') || '')).length"
    ),
}

_STATIC_VALUE_SCRIPTS: Dict[str, str] = {
    ".commentarea textarea#form-content, .usertext-edit textarea": (
        "(() => { const el = document.querySelector('.commentarea textarea#form-content, .usertext-edit textarea'); "
        "return el ? (el.value ?? el.innerText ?? '') : ''; })()"
    ),
    ".usertext-edit textarea, textarea[name=text]": (
        "(() => { const el = document.querySelector('.usertext-edit textarea, textarea[name=text]'); "
        "return el ? (el.value ?? el.innerText ?? '') : ''; })()"
    ),
    "input[name=title]": (
        "(() => { const el = document.querySelector('input[name=title]'); return el ? (el.value || '') : ''; })()"
    ),
    "textarea[name=text]": (
        "(() => { const el = document.querySelector('textarea[name=text]'); return el ? (el.value || '') : ''; })()"
    ),
    "form[action='/comment'] textarea, textarea[name=text]": (
        "(() => { const el = document.querySelector(\"form[action='/comment'] textarea, textarea[name=text]\"); "
        "return el ? (el.value || '') : ''; })()"
    ),
    "textarea[name='message'], #custom-message": (
        "(() => { const el = document.querySelector(\"textarea[name='message'], #custom-message\"); "
        "return el ? (el.value ?? el.innerText ?? '') : ''; })()"
    ),
}

_STATIC_TAG_SCRIPTS: Dict[str, str] = {
    sel: (
        "(() => { const el = document.querySelector(%r); "
        "return el ? el.tagName.toLowerCase() : ''; })()" % sel
    )
    for sel in _STATIC_VALUE_SCRIPTS
}

_STATIC_VISIBLE_SCRIPTS: Dict[str, str] = {
    "button:has-text('Connect'), button[aria-label*='Connect']": (
        "(() => { const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0 && r.width > 0; }; "
        "return Array.from(document.querySelectorAll('button')).some(b => vis(b) && "
        "(/connect/i.test(b.innerText || '') || /connect/i.test(b.getAttribute('aria-label') || ''))); })()"
    ),
    "button:has-text('Add a note'), button:has-text('添加备注')": (
        "(() => { const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0 && r.width > 0; }; "
        "return Array.from(document.querySelectorAll('button')).some(b => vis(b) && "
        "(/add a note|添加备注/i.test(b.innerText || '') || /add a note|添加备注/i.test(b.getAttribute('aria-label') || ''))); })()"
    ),
    "button[type=submit]:has-text('Send'), button:has-text('发送'), button[aria-label='Send']": (
        "(() => { const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0 && r.width > 0; }; "
        "return Array.from(document.querySelectorAll('button')).some(b => vis(b) && "
        "(/send|发送/i.test(b.innerText || '') || /^send$/i.test(b.getAttribute('aria-label') || ''))); })()"
    ),
}

_STATIC_CLICK_SCRIPTS: Dict[str, str] = {
    "button:has-text('Connect'), button[aria-label*='Connect']": (
        "(() => { const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0 && r.width > 0; }; "
        "const b = Array.from(document.querySelectorAll('button')).find(b => vis(b) && "
        "(/connect/i.test(b.innerText || '') || /connect/i.test(b.getAttribute('aria-label') || ''))); "
        "if (!b) return {ok: false, err: 'connect button not found'}; b.click(); return {ok: true}; })()"
    ),
    "button:has-text('Add a note'), button:has-text('添加备注')": (
        "(() => { const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0 && r.width > 0; }; "
        "const b = Array.from(document.querySelectorAll('button')).find(b => vis(b) && "
        "(/add a note|添加备注/i.test(b.innerText || '') || /add a note|添加备注/i.test(b.getAttribute('aria-label') || ''))); "
        "if (!b) return {ok: false, err: 'add-note button not found'}; b.click(); return {ok: true}; })()"
    ),
    "button[type=submit]:has-text('Send'), button:has-text('发送'), button[aria-label='Send']": (
        "(() => { const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0 && r.width > 0; }; "
        "const b = Array.from(document.querySelectorAll('button')).find(b => vis(b) && "
        "(/send|发送/i.test(b.innerText || '') || /^send$/i.test(b.getAttribute('aria-label') || ''))); "
        "if (!b) return {ok: false, err: 'send button not found'}; b.click(); return {ok: true}; })()"
    ),
}

_SCROLL_SCRIPTS: Dict[int, str] = {
    4000: "window.scrollBy(0, 4000); true",
    2600: "window.scrollBy(0, 2600); true",
    2500: "window.scrollBy(0, 2500); true",
    1400: "window.scrollBy(0, 1400); true",
    1200: "window.scrollBy(0, 1200); true",
}

for _s in (
    _JS_LOCATION_HREF,
    _JS_DOCUMENT_TITLE,
    _JS_BODY_TEXT,
    *_STATIC_COUNT_SCRIPTS.values(),
    *_STATIC_VALUE_SCRIPTS.values(),
    *_STATIC_TAG_SCRIPTS.values(),
    *_STATIC_VISIBLE_SCRIPTS.values(),
    *_SCROLL_SCRIPTS.values(),
):
    wb.register_read_script(_s)

for _ws in _STATIC_CLICK_SCRIPTS.values():
    wb.register_write_script(_ws)


def legacy_cdp_requested(legacy_cdp: bool = False) -> bool:
    return bool(legacy_cdp) or os.environ.get(LEGACY_CDP_ENV) == "1"


def normalize_eval_script(script: str) -> str:
    """Convert Playwright arrow/function expressions into a self-invoking JS IIFE."""
    stripped = str(script or "").strip()
    if re.match(r"^(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>", stripped):
        return f"({stripped})()"
    if re.match(r"^(?:async\s+)?function\b", stripped):
        return f"({stripped})()"
    return stripped


def register_channel_read_scripts(scripts: Iterable[str]) -> None:
    """Pin both raw and IIFE-wrapped forms of static channel read scripts."""
    for script in scripts or ():
        if not script:
            continue
        wb.register_read_script(str(script))
        wrapped = normalize_eval_script(str(script))
        if wrapped != str(script):
            wb.register_read_script(wrapped)


class _WebBridgeKeyboard:
    def __init__(self, page: "WebBridgePage") -> None:
        self._page = page

    def press(self, keys: str) -> None:
        wb.keys(self._page.tab, str(keys), focus_emulation=True)


class _WebBridgeMouse:
    def __init__(self, page: "WebBridgePage") -> None:
        self._page = page

    def wheel(self, delta_x: int, delta_y: int) -> None:
        dy = int(delta_y or 0)
        script = _SCROLL_SCRIPTS.get(dy)
        if script:
            wb.js(self._page.tab, script)
            return
        env = wb.call("scroll", tabId=self._page.tab, delta_y=dy)
        if not env.get("ok"):
            wb.call(
                "cdp",
                tabId=self._page.tab,
                method="Input.dispatchMouseEvent",
                params={"type": "mouseWheel", "x": 100, "y": 100, "deltaX": int(delta_x or 0), "deltaY": dy},
            )


class _WebBridgeLocator:
    def __init__(self, page: "WebBridgePage", selector: str) -> None:
        self._page = page
        self._selector = str(selector or "").strip()

    @property
    def first(self) -> "_WebBridgeLocator":
        return self

    def wait_for(self, *, state: str = "visible", timeout: int = 10000) -> None:
        deadline = time.monotonic() + max(0.2, float(timeout) / 1000.0)
        if self._selector in _STATIC_VISIBLE_SCRIPTS:
            script = _STATIC_VISIBLE_SCRIPTS[self._selector]
            while True:
                if bool(wb.js(self._page.tab, script)):
                    return
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"locator not visible within {timeout}ms: {self._selector}")
                time.sleep(0.25)
        if self._selector.startswith("text="):
            needle = self._selector[5:]
            wb.wait(self._page.tab, timeout=int(timeout), text=needle)
            return
        wb.wait(self._page.tab, timeout=int(timeout), selector=self._selector)

    def is_visible(self, *, timeout: int = 2000) -> bool:
        try:
            self.wait_for(state="visible", timeout=timeout)
            return True
        except Exception:
            return False

    def count(self) -> int:
        if self._selector.startswith("text="):
            needle = self._selector[5:]
            if not needle:
                return 0
            text = self._page.inner_text("body")
            return 1 if needle in text else 0
        script = _STATIC_COUNT_SCRIPTS.get(self._selector)
        if script:
            return int(wb.js(self._page.tab, script) or 0)
        try:
            wb.wait(self._page.tab, timeout=500, selector=self._selector)
            return 1
        except Exception:
            return 0

    def click(self, *, timeout: Optional[int] = None) -> None:
        if self._selector in _STATIC_CLICK_SCRIPTS:
            res = wb.js(self._page.tab, _STATIC_CLICK_SCRIPTS[self._selector]) or {}
            if not (isinstance(res, dict) and res.get("ok")):
                raise RuntimeError(f"click failed for {self._selector}: {res}")
            return
        wb.click(self._page.tab, self._selector, focus_emulation=True)

    def press_sequentially(self, text: str, *, delay: int = 12, timeout: int = 60000) -> None:
        wb.fill(self._page.tab, self._selector, str(text))

    def fill(self, text: str) -> None:
        wb.fill(self._page.tab, self._selector, str(text))

    def input_value(self) -> str:
        script = _STATIC_VALUE_SCRIPTS.get(self._selector)
        if script:
            return str(wb.js(self._page.tab, script) or "")
        return ""

    def inner_text(self, *, timeout: Optional[int] = None) -> str:
        if self._selector in _STATIC_VALUE_SCRIPTS:
            return str(wb.js(self._page.tab, _STATIC_VALUE_SCRIPTS[self._selector]) or "")
        return self._page.inner_text(self._selector)

    def evaluate(self, script: str) -> Any:
        if "tagName" in str(script) and self._selector in _STATIC_TAG_SCRIPTS:
            return wb.js(self._page.tab, _STATIC_TAG_SCRIPTS[self._selector])
        return ""


class WebBridgePage:
    """Playwright-compatible page facade executed strictly via WebBridge in background."""

    transport_name = "browser-attach"

    def __init__(self, attach: BrowserAttach, tab: int, *, site: str = "") -> None:
        self.attach = attach
        self.tab = int(tab)
        self.site = str(site or "")
        self.keyboard = _WebBridgeKeyboard(self)
        self.mouse = _WebBridgeMouse(self)
        self._focus_active = False

    def set_background_focus(self, enabled: bool) -> bool:
        if enabled:
            if self._focus_active:
                return True
            if self.attach.probe_visibility(self.tab) == "visible":
                return True
            attempt = self.attach.focus_emulation(self.tab, True)
            if attempt.get("ok"):
                self._focus_active = True
                return True
            return False
        if self._focus_active:
            self._focus_active = False
            self.attach.focus_emulation(self.tab, False)
        return True

    def release_background_focus(self) -> None:
        self.set_background_focus(False)

    @property
    def url(self) -> str:
        try:
            return str(wb.js(self.tab, _JS_LOCATION_HREF) or "")
        except Exception:
            return ""

    def title(self) -> str:
        try:
            return str(wb.js(self.tab, _JS_DOCUMENT_TITLE) or "")
        except Exception:
            return ""

    def goto(self, url: str, *, wait_until: str = "domcontentloaded", timeout: int = 20000) -> Dict[str, Any]:
        try:
            return wb.nav(self.tab, url)
        except Exception as exc:
            if "beforeunload" not in str(exc).lower():
                raise
            wb.accept_dialog(self.tab)
            wb.time.sleep(0.5)
            return wb.nav(self.tab, url)

    def inner_text(self, selector: str = "body") -> str:
        if selector == "body":
            return self.attach.read_page(self.tab, max_chars=24000)
        return self.attach.read_page(self.tab, max_chars=24000)

    def screenshot(self, *, path: str) -> Dict[str, Any]:
        return self.attach.screenshot(self.tab, str(path))

    def fill(self, selector: str, text: str) -> Dict[str, Any]:
        return wb.fill(self.tab, str(selector), str(text))

    def click(self, selector: str) -> None:
        _WebBridgeLocator(self, selector).click()

    def wait_for_selector(self, selector: str, *, timeout: int = 20000) -> None:
        _WebBridgeLocator(self, selector).wait_for(state="visible", timeout=timeout)

    def locator(self, selector: str) -> _WebBridgeLocator:
        return _WebBridgeLocator(self, selector)

    def evaluate(self, script: str) -> Any:
        return wb.js(self.tab, normalize_eval_script(script))


def connect(site: str, *, data_dir=None, managed_url: str = "",
            group_title: str = "OVO engagement cycle",
            session: Optional[str] = None) -> Tuple[BrowserAttach, WebBridgePage]:
    """Attach to a background WebBridge managed tab (never hijacks user's active tab)."""
    attach = BrowserAttach(session)
    default_urls = {
        "x": "https://x.com/home",
        "github": "https://github.com/notifications",
        "discord": "https://discord.com/channels/@me",
        "gmail": "https://mail.google.com/mail/u/0/#inbox",
        "reddit": "https://old.reddit.com/",
        "hn": "https://news.ycombinator.com/",
        "linkedin": "https://www.linkedin.com/feed/",
    }
    url = str(managed_url or default_urls.get(site, "") or "")
    if data_dir is not None:
        tab = attach.ensure_managed_tab(
            data_dir, site, url, group_title=group_title,
            prefer_visible=False, avoid_active=True,
        )
    else:
        tab = attach.ensure_tab(
            site, url, group_title=group_title,
            prefer_visible=False, allow_new=True, avoid_active=True,
        )
    page = WebBridgePage(attach, tab, site=site)
    page.set_background_focus(True)
    return attach, page


@contextmanager
def write_session_ctx(page: Any, *, site: str, task_id: str,
                      go: bool = False, data_dir=None, target: str = ""):
    """Open a bounded WebBridge write_window_session when page is WebBridgePage.

    Dry-run omits ``submit`` from allowed_actions so the form can be drafted and
    screenshotted without ever allowing submission; legacy Playwright pages no-op.
    """
    if not isinstance(page, WebBridgePage):
        yield None
        return
    if wb._runtime_browser() is None:
        yield None
        return
    actions = (
        wb.WRITE_WINDOW_ACTIONS
        if go
        else tuple(a for a in wb.WRITE_WINDOW_ACTIONS if a != "submit")
    )
    plan_sha256 = "sha256:" + hashlib.sha256(json.dumps({
        "site": site, "task_id": task_id, "target": target, "go": bool(go),
    }, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    allowed_targets = (target,) if str(target or "").startswith(("http://", "https://")) else ()
    with wb.write_window_session(
        site=site,
        account_ref="webbridge-operator",
        task_id=task_id,
        plan_sha256=plan_sha256,
        allowed_actions=actions,
        allowed_targets=allowed_targets,
        data_dir=data_dir,
    ) as session:
        yield session
