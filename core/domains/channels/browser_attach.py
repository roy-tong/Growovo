"""browser-attach 传输：接管操作者已登录浏览器里的现有标签页。

与 cdp 传输的区别：cdp 自己拉起调试端口、自己开新标签页；browser-attach
通过 WebBridge 扩展操作操作者正在使用的窗口，默认只复用现有标签页，找不到
即拒绝；只有底层调用方显式 allow_new=True 才允许新开。不读取、不导出、不保存
cookies 或令牌；页面内的身份探测只读页面上可见的账号标识（X 账号菜单、
Discord 用户面板、GitHub user-login 标记）。
"""
from __future__ import annotations

from contextlib import contextmanager
import datetime as _dt
import time
from typing import Any, Dict, List, Optional

from core.bridge import wb

SITES = {
    "x": ("https://x.com/", "https://twitter.com/"),
    "github": ("https://github.com/",),
    "discord": ("https://discord.com/",),
    "gmail": ("https://mail.google.com/",),
    "reddit": ("https://old.reddit.com/", "https://www.reddit.com/"),
    "hn": ("https://news.ycombinator.com/",),
    "linkedin": ("https://www.linkedin.com/",),
}

_JS_X_IDENTITY = r"""
(() => {
  const b = document.querySelector('[data-testid="SideNav_AccountSwitcher_Button"]')
         || document.querySelector('button[aria-label="Account menu"]')
         || document.querySelector('button[aria-label="账号菜单"]');
  const text = b ? (b.innerText || '') : '';
  const m = text.match(/@([A-Za-z0-9_]{1,15})/);
  if (m) return {ok: true, screen_name: m[1], logged_out: false, why: 'menu'};
  const p = document.querySelector('[data-testid="AppTabBar_Profile_Link"]')
         || document.querySelector('a[aria-label="Profile"][href^="/"]')
         || document.querySelector('a[aria-label="个人资料"][href^="/"]');
  const href = p ? (p.getAttribute('href') || '') : '';
  const pm = href.match(/^\/([A-Za-z0-9_]{1,15})$/);
  if (pm) return {ok: true, screen_name: pm[1], logged_out: false, why: 'profile_link'};
  // 未登录的显式证据：登录按钮 / 登录入口。没有这些标记时只是菜单还没挂载，
  // 两种情况的处置不同（见 observe_identity）。
  const out = document.querySelector('[data-testid="loginButton"]')
           || document.querySelector('a[href="/login"]')
           || document.querySelector('a[href^="/i/flow/login"]');
  return {ok: false, screen_name: '', logged_out: !!out,
          why: out ? 'login_button' : 'menu_not_mounted'};
})()
"""

_JS_GH_IDENTITY = r"""
(() => {
  const m = document.querySelector('meta[name="user-login"]');
  const login = m ? (m.getAttribute('content') || '') : '';
  if (login) return {ok: true, login: login, logged_out: false, why: 'meta'};
  const out = document.querySelector('a[href="/login"]')
           || document.querySelector('form[action="/session"]');
  return {ok: false, login: '', logged_out: !!out,
          why: out ? 'sign_in_link' : 'header_not_ready'};
})()
"""

_JS_DC_IDENTITY = r"""
(() => {
  const el = document.querySelector('[class*="panels"] [class*="nameTag"]')
          || document.querySelector('[class*="nameTag"]');
  const lines = el ? (el.innerText || '').split('\n').map(s => s.trim()).filter(Boolean) : [];
  const handle = lines.find(s => /^[a-z0-9._]{2,32}$/.test(s)) || '';
  if (handle) return {ok: true, username: handle, logged_out: false,
                      text: lines.join('|').slice(0, 80), why: 'name_tag'};
  const out = document.querySelector('[class*="authBox"]')
           || document.querySelector('form[action*="login"]');
  return {ok: false, username: '', logged_out: !!out,
          text: lines.join('|').slice(0, 80),
          why: out ? 'auth_box' : 'panel_not_ready'};
})()
"""

_JS_ROUTE_SPA = r"""
(() => {
  const u = new URL(__URL__);
  if (location.origin !== u.origin) { location.href = u.href; return 'full'; }
  history.pushState({}, '', u.pathname + u.search);
  window.dispatchEvent(new PopStateEvent('popstate'));
  return 'spa';
})()
"""

IDENTITY_JS = {"x": _JS_X_IDENTITY, "github": _JS_GH_IDENTITY, "discord": _JS_DC_IDENTITY}
for _read_script in IDENTITY_JS.values():
    wb.register_read_script(_read_script)

# 页面刚跳转时账号菜单可能还没挂载；一次读不到不等于未登录。2026-11-28 15:00
# 那波就是这样：计划 13 条，第 3 条前报 identity_unavailable，其余 11 条被整
# 渠道跳过，而 15:34 重新读就正常。
#
# 「读不到」和「没登录」原来是同一个错误码，于是两种处置混在一起：一次未挂载
# 就报成需要人工登录。现在拆成两个码——
#   identity_unavailable：页面没挂载 / 读不出来，可重试，本波该渠道记未验证；
#   login_required     ：页面给出未登录的显式证据（登录按钮 / 登录表单），
#                        重试没有意义，要人去登录。
# 两者都仍然 fail closed（不写），区别在谁该处理、要不要留痕成人工事项。
IDENTITY_ATTEMPTS = 3
IDENTITY_RETRY_DELAY = 1.0


class BridgeError(RuntimeError):
    """结构化桥接失败；code 供上层决定停渠道还是重试。"""

    def __init__(self, code: str, message: str):
        super().__init__("%s: %s" % (code, message))
        self.code = code
        self.message = message


def _identity_failure(site: str, got: Dict[str, Any], missing: str) -> BridgeError:
    """把一次身份观测的失败分成「要人登录」和「页面还没好」。

    页面给出登录按钮 / 登录表单这类显式证据时才判 `login_required`：反复重试
    一个真的没登录的页面只是在浪费一波的预算。没有这些证据就是没挂载，`why`
    里带上选择器状态，便于判断是选择器失效还是加载慢。
    """
    why = str(got.get("why") or "")
    if got.get("logged_out"):
        return BridgeError("login_required",
                           "%s 页面未登录（%s）：%s" % (site, why or "显式登录入口", got))
    return BridgeError("identity_unavailable",
                       "%s 页面%s（%s）：%s" % (site, missing, why or "未就绪", got))


def observe_identity_with_retry(attach, site: str, tab, *,
                                attempts: int = IDENTITY_ATTEMPTS,
                                delay: float = IDENTITY_RETRY_DELAY,
                                sleep=time.sleep, log=None) -> Dict[str, Any]:
    """读身份，只对 identity_unavailable 重试；其他错误立刻抛出。"""
    attempts = max(1, int(attempts))
    last = None
    for attempt in range(attempts):
        try:
            return attach.observe_identity(site, tab)
        except BridgeError as exc:
            if exc.code != "identity_unavailable":
                raise
            last = exc
            if attempt + 1 < attempts:
                if log:
                    log("[identity/%s] identity_unavailable，%.1fs 后重试 %d/%d"
                        % (site, delay, attempt + 2, attempts))
                if delay:
                    sleep(delay)
    raise last  # type: ignore[misc]


def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


class BrowserAttach:
    """操作者浏览器的只读观察 + 接管入口。"""

    def __init__(self, session: Optional[str] = None):
        if session:
            wb.set_session(session)
        self.session = wb.SESSION

    # ---- 连接与标签页 -------------------------------------------------
    def require_daemon(self) -> Dict[str, Any]:
        try:
            payload = wb.call("list_tabs", _timeout=8)
        except Exception as exc:  # 连接层异常统一成结构化错误
            raise BridgeError("bridge_unavailable",
                              "WebBridge 扩展未连接（%s）：请在操作者浏览器打开扩展后重试" % exc)
        if not payload.get("ok"):
            raise BridgeError("bridge_unavailable",
                              "WebBridge 扩展返回错误：%s" % (payload.get("error"),))
        return payload.get("data") or {}

    def list_tabs(self) -> List[Dict[str, Any]]:
        payload = self.require_daemon()
        tabs = payload.get("tabs") or []
        out = []
        for tab in tabs:
            url = str(tab.get("url") or "")
            site = next((name for name, prefixes in SITES.items()
                         if url.startswith(prefixes)), "")
            row = dict(tab)
            row["site"] = site
            out.append(row)
        return out

    def find_tab(self, prefix: str) -> Optional[Dict[str, Any]]:
        for tab in self.list_tabs():
            if str(tab.get("url") or "").startswith(prefix):
                return tab
        return None

    def attach(self, prefix: str) -> int:
        """复用现有标签页；找不到就报错，绝不悄悄新建。"""
        tab = self.find_tab(prefix)
        if not tab:
            raise BridgeError("tab_not_found",
                              "浏览器里没有已打开的 %s 标签页；请先在操作者浏览器打开该站点" % prefix)
        return int(tab["tabId"])

    def _site_tabs(self, site: str) -> List[Dict[str, Any]]:
        """该站点的所有标签页，优先选非前台、非借用的受管后台标签页。"""
        prefixes = SITES.get(site, ())

        def rank(row):
            url = str(row.get("url") or "")
            for idx, prefix in enumerate(prefixes):
                if url.startswith(prefix):
                    return idx
            return len(prefixes)

        rows = [row for row in self.list_tabs() if rank(row) < len(prefixes)]
        return sorted(
            rows,
            key=lambda row: (bool(row.get("active")), bool(row.get("borrowed")), rank(row)),
        )

    def probe_visibility(self, tab: int) -> str:
        """读标签页 document.visibilityState；读不到返回空串（调用方按不可见处理）。"""
        try:
            return str(wb.js(tab, "document.visibilityState") or "")
        except Exception:
            return ""

    def focus_emulation(self, tab: int, enabled: bool) -> Dict[str, Any]:
        """CDP 焦点模拟：让后台标签页报告 visible，不激活标签页、不抢焦点。

        Emulation.setFocusEmulationEnabled 只改页面看到的状态，不移动窗口或
        标签页；调用方用完必须关闭，避免把标签页留在模拟态。
        """
        try:
            env = wb.call("cdp", tabId=tab,
                          method="Emulation.setFocusEmulationEnabled",
                          params={"enabled": bool(enabled)})
        except Exception as exc:  # noqa: BLE001 - 调用方按模拟不可用处理
            return {"ok": False, "error": str(exc)}
        if env.get("ok"):
            return {"ok": True}
        return {"ok": False, "error": str(env.get("error") or "cdp refused")}

    @contextmanager
    def background_focus(self, tab: int, *, require_visible: bool = False):
        """在后台标签页临时开启 CDP 焦点模拟，不切前台、退出时自动关闭。"""
        visibility = self.probe_visibility(tab)
        state = {"used": False, "before": visibility, "after": visibility}
        if visibility != "visible":
            attempt = self.focus_emulation(tab, True)
            recovered = self.probe_visibility(tab) if attempt.get("ok") else ""
            state["after"] = recovered
            if attempt.get("ok"):
                state["used"] = True
            if require_visible and not (attempt.get("ok") and recovered == "visible"):
                if attempt.get("ok"):
                    self.focus_emulation(tab, False)
                    state["used"] = False
                raise BridgeError(
                    "tab_hidden",
                    "标签页 visibilityState=%r（后台或屏幕锁定），焦点模拟不可用" % visibility,
                )
        try:
            yield state
        finally:
            if state["used"]:
                self.focus_emulation(tab, False)

    def _borrow_site_tab(self, site: str, *, avoid_active: bool = False) -> Optional[int]:
        """会话里没有该站点时，借用用户已打开的同站标签页。

        浏览器重启或标签页被关掉后，会话的标签页列表会空，但用户浏览器里
        可能仍开着同站页面。attach_tab 只是把已有页借进会话，不新建、不切前台。
        当 avoid_active=True 时，绝不借用用户当前正在看的前台活跃标签页。
        """
        prefixes = SITES.get(site, ())
        try:
            payload = wb.call("list_browser_tabs", _timeout=8)
        except Exception:  # noqa: BLE001 - 旧版扩展没有该工具时按借不到处理
            return None
        if not payload.get("ok"):
            return None
        rows = [row for row in ((payload.get("data") or {}).get("tabs") or [])
                if any(str(row.get("url") or "").startswith(p) for p in prefixes)]
        if avoid_active:
            rows = [row for row in rows if not bool(row.get("active"))]
        rows.sort(key=lambda row: bool(row.get("active")))
        for row in rows:
            tab_id = row.get("tabId")
            if not tab_id:
                continue
            try:
                env = wb.call("attach_tab", tabId=tab_id, _timeout=8)
            except Exception:  # noqa: BLE001 - 借不到就试下一个
                continue
            if env.get("ok"):
                return int(tab_id)
        return None

    def _tab_alive(self, tab: int, site: str) -> bool:
        """探活：页面真实地址仍属于该站点才算可用。

        扩展的标签页列表可能保留已崩溃/已关闭标签的旧 URL（例如标题仍是
        github.com、实际却是 chrome-error://）。只按列表 URL 排序会把这种
        死页当成交付目标，后续身份观测必然失败，所以复用前先读真实地址。
        """
        try:
            env = wb.call("evaluate", tabId=int(tab), code="location.href", _timeout=6)
        except Exception:  # noqa: BLE001 - 探活失败按不可用处理
            return False
        if not env.get("ok"):
            return False
        href = str(((env.get("data") or {}).get("value")) or "")
        return any(href.startswith(prefix) for prefix in SITES.get(site, ()))

    def alive_site_tabs(self, site: str, prefer_visible: bool = False,
                        *, avoid_active: bool = False) -> List[int]:
        """该站点所有存活标签页；默认后台优先，不抢用户正在看的前台页。

        预检要逐个尝试登录态，而不是拿第一个页面就判定不可用；登录页和
        已登录页同时存在时，必须继续尝试后面的标签页。
        """
        skip_active = bool(avoid_active and not prefer_visible)
        alive: List[int] = []
        for row in self._site_tabs(site):
            if skip_active and bool(row.get("active")):
                continue
            tab = int(row["tabId"])
            if self._tab_alive(tab, site):
                alive.append(tab)
        if not alive:
            borrowed = self._borrow_site_tab(site, avoid_active=skip_active)
            return [borrowed] if borrowed is not None else []
        if prefer_visible:
            visible = [tab for tab in alive if self.probe_visibility(tab) == "visible"]
            if visible:
                return visible
        return alive

    def attach_site(self, site: str, prefer_visible: bool = False,
                    *, avoid_active: bool = False) -> int:
        """接管该站点已有标签页；默认后台优先，不抢用户正在看的前台标签。

        只复用探活通过的标签；会话里没有存活页时先尝试借用用户已打开的同站
        页（avoid_active=True 时跳过前台活跃页），仍没有才报 tab_not_found。
        """
        alive = self.alive_site_tabs(
            site, prefer_visible=prefer_visible, avoid_active=avoid_active)
        if alive:
            return alive[0]
        raise BridgeError("tab_not_found", "浏览器里没有可用的 %s 标签页" % site)

    def ensure_tab(self, site: str, url: str, group_title: Optional[str] = None,
                   prefer_visible: bool = False, allow_new: bool = False,
                   *, avoid_active: bool = False) -> int:
        """默认只复用同站标签页；找不到即拒绝，新开页必须由调用方显式允许。"""
        try:
            return self.attach_site(
                site, prefer_visible=prefer_visible, avoid_active=avoid_active)
        except BridgeError as exc:
            if exc.code != "tab_not_found":
                raise
        if not allow_new:
            raise BridgeError(
                "tab_not_found",
                "浏览器里没有已打开的 %s 标签页；请先在当前浏览器打开该站点（默认不新开标签页）" % site)
        nav_res = wb.nav(None, url, new_tab=True, group_title=group_title)
        if isinstance(nav_res, dict) and str(nav_res.get("tabId") or "").isdigit():
            return int(nav_res["tabId"])
        deadline = 8
        for _ in range(deadline * 4):
            tab = self.find_tab(SITES[site][0])
            if tab:
                return int(tab["tabId"])
            wb.time.sleep(0.25)
        raise BridgeError("tab_open_timeout", "新建 %s 标签页后 8 秒内未出现在标签列表" % site)

    def ensure_managed_tab(self, data_dir, site: str, url: str, group_title: str,
                           prefer_visible: bool = False,
                           *, avoid_active: bool = True) -> int:
        from core.managed_tabs import ManagedTabs

        tabs = ManagedTabs(data_dir)
        registered = tabs.get(self.session, site)
        if registered:
            tab_id = int(registered["tabId"])
            if self._tab_alive(tab_id, site):
                return tab_id
            tabs.forget(self.session, site, tab_id)
        skip_active = bool(avoid_active and not prefer_visible)
        try:
            tab_id = self.attach_site(
                site, prefer_visible=prefer_visible, avoid_active=skip_active)
        except BridgeError as exc:
            if exc.code != "tab_not_found":
                raise
            tab_id = self.ensure_tab(
                site, url, group_title=group_title,
                prefer_visible=prefer_visible, allow_new=True,
                avoid_active=skip_active)
        tabs.remember(self.session, site, tab_id, group_title, url)
        return tab_id

    # ---- 页面操作 -----------------------------------------------------
    def eval(self, tab: int, code: str) -> Any:
        return wb.js(tab, code)

    def route_spa(self, tab: int, url: str, route_js: str = "") -> str:
        code = route_js or _JS_ROUTE_SPA
        code = code.replace("__URL__", "new URL(%r)" % url).replace("__URLSTR__", repr(url))
        return wb.js(tab, code)

    def wait(self, tab: int, timeout: int = 20000, **conds) -> Dict[str, Any]:
        return wb.wait(tab, timeout=timeout, **conds)

    def fill_native(self, tab: int, selector: str, text: str) -> Dict[str, Any]:
        return wb.fill(tab, selector, text)

    def press_keys(self, tab: int, keys: str, focus_emulation: bool = False) -> Dict[str, Any]:
        return wb.keys(tab, keys, focus_emulation=focus_emulation)

    def read_page(self, tab: int, max_chars: int = 4000) -> str:
        payload = wb.read(tab, max_chars=max_chars)
        return str(payload.get("text") or payload.get("content") or "")

    def screenshot(self, tab: int, path: str) -> Dict[str, Any]:
        return wb.shot(tab, path)

    # ---- 身份观测 -----------------------------------------------------
    def observe_identity(self, site: str, tab: int) -> Dict[str, Any]:
        """在页面内读当前登录账号；返回固定五字段 + enforced/mode。

        读不到时按页面给出的证据分两种失败：
        `login_required`（显式未登录，重试无意义）与 `identity_unavailable`
        （页面还没挂载，可重试）。两者都不写，调用方照旧 fail closed。
        """
        code = IDENTITY_JS.get(site)
        if not code:
            raise BridgeError("identity_unsupported", "站点 %r 没有身份探测脚本" % site)
        got = wb.js(tab, code) or {}
        if site == "x":
            if not (got.get("ok") and got.get("screen_name")):
                raise _identity_failure(site, got, "账号菜单不可读")
            pid, handle = "x:%s" % got["screen_name"], str(got["screen_name"])
        elif site == "github":
            if not got.get("ok") or not got.get("login"):
                raise _identity_failure(site, got, "无 user-login 标记")
            pid, handle = "github:%s" % got["login"], str(got["login"])
        else:
            if not (got.get("ok") and got.get("username")):
                raise _identity_failure(site, got, "用户面板不可读")
            pid, handle = "discord:%s" % got["username"], str(got["username"])
        if not handle:
            raise BridgeError("identity_unavailable", "身份观测缺少 handle；拒绝在账号不明时执行")
        return {
            "enforced": True,
            "mode": "cdp_observed",
            "observed_platform_identity": pid,
            "handle": handle,
            "identity_proof_ref": "browser-attach:%s@%s" % (tab, _now()),
            "browser_context": "webbridge-session:%s" % self.session,
            "observed_at": _now(),
        }


@contextmanager
def background_focus_ctx(attach: Any, tab: int, *, require_visible: bool = False):
    """Safely enter ``attach.background_focus(tab)`` when supported; no-op for bare mocks."""
    fn = getattr(attach, "background_focus", None)
    if callable(fn):
        ctx = fn(tab, require_visible=require_visible)
        if hasattr(ctx, "__enter__") and hasattr(ctx, "__exit__"):
            with ctx as state:
                yield state
            return
    yield {"used": False, "before": "", "after": ""}
