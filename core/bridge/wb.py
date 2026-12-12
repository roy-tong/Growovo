#!/usr/bin/env python3
"""Kimi WebBridge client for the OVO night run.

Usage:
  python3 wb.py tabs
  python3 wb.py nav --tab 123 --url https://x.com/home
  python3 wb.py ev --tab 123 --code-file /tmp/code.js
  python3 wb.py fill --tab 123 --selector 'div[role="textbox"]' --text-file /tmp/t.txt
  python3 wb.py click --tab 123 --selector '[data-testid="reply"]'
  python3 wb.py keys --tab 123 --keys Enter --focus
  python3 wb.py wait --tab 123 --selector '[data-testid="tweetTextarea_0"]' --timeout 20000
  python3 wb.py read --tab 123 --max 4000
  python3 wb.py shot --tab 123 --path /tmp/shot.png
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

DAEMON = os.environ.get("MKT_BRIDGE_DAEMON", "http://127.0.0.1:10086/command")
SESSION = os.environ.get("MKT_BRIDGE_SESSION", "growovo")


class WBError(RuntimeError):
    def __init__(self, err):
        super().__init__(json.dumps(err, ensure_ascii=False))
        self.err = err


RETRY_TRANSPORT = 3

#: Only reads may be retried on transport failure. Typing, clicking, sending
#: and arbitrary page scripts are never replayed automatically.
READ_TOOLS = frozenset({
    "list_tabs", "list_browser_tabs", "attach_tab", "tabs", "read", "read_page",
    "shot", "wait", "nav", "navigate", "scroll", "screenshot",
})


class IndeterminateWrite(RuntimeError):
    """The write may have reached the platform; read back before retrying."""

    code = "indeterminate"

    def __init__(self, error, operation_id=""):
        super().__init__(json.dumps(error, ensure_ascii=False))
        self.err = error
        self.operation_id = operation_id


#: Page mutations. Identity/read evaluation stays outside this set so the
#: owner-attested permit can be obtained before a write grant is installed.
WRITE_TOOLS = frozenset({
    "publish", "reply", "comment", "post", "send", "message", "dm", "fill",
    "click", "mouse_click", "keys", "send_keys", "submit", "upload", "download",
    "like", "follow", "repost", "retweet", "vote", "delete",
})
DEFAULT_ALLOWED_WRITE_ACTIONS = (
    "tabs", "navigate", "wait_for", "scroll", "read", "download", "screenshot",
    "fill", "click", "keys", "submit", "evaluate", "query", "cdp_call",
)
DEFAULT_ALLOWED_CDP_METHODS = (
    "Input.insertText",
    "Input.dispatchMouseEvent",
    "Input.dispatchKeyEvent",
    "Emulation.setFocusEmulationEnabled",
)
_WRITE_GRANT = None
_ACTIVE_SESSION = None
_LAST_OPERATION_ID = ""

_MUTATING_JS_MARKERS = (
    ".click(",
    "dispatchEvent(new ClipboardEvent",
    "execCommand(",
    "form.submit(",
)


def _canonical_grant_action(tool: str) -> str:
    mapping = {
        "mouse_click": "click",
        "send_keys": "keys",
        "cdp": "cdp_call",
        "publish": "submit",
        "reply": "submit",
        "comment": "submit",
        "post": "submit",
        "send": "submit",
        "message": "submit",
        "dm": "submit",
        "like": "click",
        "follow": "click",
        "repost": "click",
        "retweet": "click",
        "vote": "click",
        "delete": "click",
        "upload": "fill",
    }
    return mapping.get(tool, tool)


def build_write_grant(*, site: str, account_ref: str = "", ttl_seconds: int = 600,
                      allowed_actions=DEFAULT_ALLOWED_WRITE_ACTIONS,
                      allowed_cdp_methods=DEFAULT_ALLOWED_CDP_METHODS):
    """Build the shared grant for one owner-attested write window."""
    shared = _runtime_browser()
    if shared is None:
        return None
    return shared.AuthorizationGrant.issue(
        grant_id="growovo-write:%s" % site,
        issuer="growovo",
        product="growovo",
        site=site,
        account_ref=str(account_ref or ""),
        allowed_actions=tuple(allowed_actions),
        allowed_cdp_methods=tuple(allowed_cdp_methods),
        ttl_seconds=ttl_seconds,
    )


def set_write_grant(grant) -> None:
    global _WRITE_GRANT
    _WRITE_GRANT = grant


def clear_write_grant() -> None:
    global _WRITE_GRANT, _ACTIVE_SESSION
    _WRITE_GRANT = None
    _ACTIVE_SESSION = None


def last_operation_id() -> str:
    return _LAST_OPERATION_ID


def _check_write_grant(tool: str, args=None):
    params = args if isinstance(args, dict) else {}
    if tool == "cdp":
        method = str(params.get("method") or "")
        cdp_params = params.get("params") if isinstance(params.get("params"), dict) else {}
        try:
            import importlib
            cdp_mod = importlib.import_module("ovo_runtime.cdp")
            if cdp_mod.is_forbidden_cdp_call(method):
                return {"code": "FORBIDDEN_CDP",
                        "message": f"CDP method {method!r} is permanently forbidden"}
            if cdp_mod.is_read_only_cdp_call(method, cdp_params):
                return None
        except ImportError:
            if method.startswith(("Network.getCookies", "Storage.", "DOMStorage.", "IndexedDB.", "CacheStorage.")):
                return {"code": "FORBIDDEN_CDP",
                        "message": f"CDP method {method!r} is permanently forbidden"}
        if _WRITE_GRANT is None:
            return {"code": "WRITE_AUTH_REQUIRED",
                    "message": f"mutating CDP {method!r} requires an active owner-attested write grant"}
        try:
            _WRITE_GRANT.verify(product="growovo", action="cdp_call", cdp_method=method)
        except Exception as exc:
            return {"code": "WRITE_AUTH_DENIED", "message": str(exc)}
        return None
    if tool == "evaluate":
        code = str(params.get("code") or params.get("script") or "")
        looks_mutating = bool(params.get("mutating")) or any(m in code for m in _MUTATING_JS_MARKERS)
        if not looks_mutating:
            return None
        if _WRITE_GRANT is None:
            return {"code": "WRITE_AUTH_REQUIRED",
                    "message": "mutating evaluate requires an active owner-attested write grant"}
        try:
            _WRITE_GRANT.verify(product="growovo", action="evaluate")
        except Exception as exc:
            return {"code": "WRITE_AUTH_DENIED", "message": str(exc)}
        return None
    if tool not in WRITE_TOOLS:
        return None
    if _WRITE_GRANT is None:
        return {"code": "WRITE_AUTH_REQUIRED",
                "message": "owner-attested write grant is not active"}
    try:
        _WRITE_GRANT.verify(product="growovo", action=_canonical_grant_action(tool))
    except Exception as exc:  # GrantError without importing ovo_runtime here
        return {"code": "WRITE_AUTH_DENIED", "message": str(exc)}
    return None


def set_session(name):
    """切换 WebBridge 会话（决定可见的标签页组）。"""
    global SESSION
    SESSION = name or "growovo"


def _normalize(args):
    tid = args.get("tabId")
    if isinstance(tid, str) and tid.isdigit():
        args["tabId"] = int(tid)
    return args


def _local_call(_tool, _timeout=180, **args):
    _normalize(args)
    idempotent = _tool in READ_TOOLS
    attempts = RETRY_TRANSPORT if idempotent else 1
    operation_id = ""
    if not idempotent:
        import uuid
        operation_id = uuid.uuid4().hex
    body_document = {"action": _tool, "args": args, "session": SESSION}
    if operation_id:
        body_document["operation_id"] = operation_id
    body = json.dumps(body_document).encode("utf-8")
    last = None
    for attempt in range(attempts):
        req = urllib.request.Request(DAEMON, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=_timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "ignore")
            try:
                return json.loads(raw)
            except ValueError:
                pass
            last = "HTTP %s: %s" % (e.code, raw[:200])
            if e.code < 500:
                break
        except Exception as e:  # noqa: BLE001 - transport failures are reported as JSON
            last = e
        if attempt + 1 < attempts:
            time.sleep(1.5 * (attempt + 1))
    code = "transport" if idempotent else "indeterminate"
    return {"ok": False, "operation_id": operation_id,
            "error": {"code": code, "message": str(last), "action": _tool,
                      "retryable": bool(idempotent)}}


def _runtime_browser():
    import importlib
    from pathlib import Path

    try:
        return importlib.import_module("ovo_runtime.browser")
    except ImportError:
        pass
    env_home = os.environ.get("OVO_LAB_HOME") or os.environ.get("OVO_ACCEPTANCE_HOME")
    candidates = [Path(env_home)] if env_home else []
    for parent in Path(__file__).resolve().parents:
        candidates.append(parent / "ovo-lab")
        candidates.append(parent / "ovo-acceptance")
    for candidate in candidates:
        if (candidate / "ovo_runtime" / "browser.py").is_file():
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
            try:
                return importlib.import_module("ovo_runtime.browser")
            except ImportError:
                pass
    return None


def session_for(*, scope="read_only", site="x.com", product="growovo",
                authorization_token="", authorization_grant=None,
                account_ref="", audit=None, lane_lock=None, site_lease=None,
                task_id="", timeout=30.0, retries=2, read_scripts=(), ttl_seconds=3600):
    """Build a scoped ``ovo_runtime.browser.BrowserSession`` over WebBridge."""
    shared = _runtime_browser()
    if shared is None:
        raise ImportError("scoped WebBridge session requires ovo-lab (ovo_runtime.browser)")
    transport = shared.WebBridgeTransport(
        DAEMON, session=SESSION, timeout=timeout, retries=retries, wire_format="action",
    )
    grant = authorization_grant
    if scope == "write_authorized" and grant is None:
        token = authorization_token or os.environ.get("MKT_WRITE_AUTHORIZATION", "")
        if not str(token or "").strip():
            raise shared.ScopeViolationError("Growovo write session requires an authorization grant")
        if str(token).strip().startswith("{"):
            grant = shared.AuthorizationGrant.from_json(str(token).strip())
        else:
            grant = shared.AuthorizationGrant.issue(
                grant_id="growovo:%s" % token,
                issuer="growovo",
                product=product,
                site=site,
                account_ref=str(account_ref or ""),
                allowed_actions=DEFAULT_ALLOWED_WRITE_ACTIONS,
                allowed_script_hashes=tuple(shared.script_sha256(script)
                                            for script in read_scripts),
                allowed_cdp_methods=DEFAULT_ALLOWED_CDP_METHODS,
                ttl_seconds=ttl_seconds,
            )
    catalog = shared.ReadScriptCatalog(read_scripts) if read_scripts else None
    return shared.BrowserSession(
        transport, product=product, scope=scope, site=site,
        authorization_grant=grant, account_ref=str(account_ref or ""),
        read_script_catalog=catalog, audit=audit, lane_lock=lane_lock,
        site_lease=site_lease, task_id=str(task_id or ""),
    )


def write_window_session(*, site: str, account_ref: str = "", task_id: str = "",
                         data_dir=None, ttl_seconds: int = 600, lease_ttl_seconds: int = 300):
    """Context manager unifying BrowserSession + SiteLease + persistent AuditLedger for writes."""
    from contextlib import contextmanager
    from pathlib import Path

    @contextmanager
    def _ctx():
        global _ACTIVE_SESSION
        shared = _runtime_browser()
        grant = build_write_grant(site=site, account_ref=account_ref, ttl_seconds=ttl_seconds)
        session = None
        lease = None
        if shared is not None and grant is not None:
            audit_path = None
            if data_dir is not None:
                audit_path = str(Path(data_dir) / "state" / "browser-audit.jsonl")
                try:
                    import importlib
                    lease_mod = importlib.import_module("ovo_runtime.lease")
                    mgr = lease_mod.SiteLeaseManager(
                        str(Path(data_dir) / "state" / "site-leases"),
                        ttl_seconds=lease_ttl_seconds,
                        wait_seconds=2.0,
                    )
                    lease = mgr.acquire(site, owner="growovo", task_id=str(task_id or "write"))
                except Exception:
                    lease = None
            audit = shared.AuditLedger(path=audit_path)
            session = session_for(
                scope="write_authorized",
                site=site,
                authorization_grant=grant,
                account_ref=account_ref,
                audit=audit,
                site_lease=lease,
                task_id=task_id,
            )
        set_write_grant(grant)
        _ACTIVE_SESSION = session
        try:
            yield session
        finally:
            if session is not None:
                session.close()
            elif lease is not None:
                lease.release()
            clear_write_grant()

    return _ctx()


def call(_tool, _timeout=180, **args):
    global _LAST_OPERATION_ID
    _normalize(args)
    denied = _check_write_grant(_tool, args)
    if denied is not None:
        if _ACTIVE_SESSION is not None:
            _ACTIVE_SESSION.audit.append(
                product="growovo", scope="write_authorized", site=_ACTIVE_SESSION.site,
                action=_tool, status="denied", detail=str(denied.get("message") or denied),
                grant_id=_ACTIVE_SESSION._grant_id(), task_id=_ACTIVE_SESSION.task_id,
            )
        return {"ok": False, "error": denied}
    shared = _runtime_browser()
    if shared is None:
        env = _local_call(_tool, _timeout, **args)
    else:
        env = shared.post_json_command(DAEMON, SESSION, _tool, args,
                                       timeout=_timeout, retries=RETRY_TRANSPORT,
                                       idempotent=_tool in READ_TOOLS)
    op_id = str(env.get("operation_id") or "") if isinstance(env, dict) else ""
    if op_id:
        _LAST_OPERATION_ID = op_id
    if _ACTIVE_SESSION is not None and isinstance(env, dict):
        err = env.get("error") if isinstance(env.get("error"), dict) else {}
        status = "ok" if env.get("ok") else (str(err.get("code") or "error"))
        _ACTIVE_SESSION.audit.append(
            product="growovo", scope="write_authorized", site=_ACTIVE_SESSION.site,
            action=_tool, status=status, detail=str(err.get("message") or "")[:300],
            grant_id=_ACTIVE_SESSION._grant_id(), task_id=_ACTIVE_SESSION.task_id,
            operation_id=op_id, lease_id=_ACTIVE_SESSION._lease_id(),
        )
    return env


def data(_tool, **args):
    env = call(_tool, **args)
    if not env.get("ok"):
        err = env.get("error", {"code": "unknown"})
        if isinstance(err, dict) and str(err.get("code") or "") == "indeterminate":
            raise IndeterminateWrite(err, operation_id=str(env.get("operation_id") or ""))
        raise WBError(err)
    return env.get("data", {})


def tabs():
    return data("list_tabs").get("tabs", [])


def nav(tab, url, new_tab=False, group_title=None):
    args = {"url": url}
    if tab:
        args["tabId"] = tab
        args["newTab"] = new_tab
    else:
        args["newTab"] = True
    if group_title:
        args["group_title"] = group_title
    return data("navigate", **args)


def ev(tab, code):
    return data("evaluate", tabId=tab, code=code)


def js(tab, code):
    """Evaluate and return the JS value; raises on page error."""
    d = ev(tab, code)
    return d.get("value")


def fill(tab, selector, text):
    return data("fill", tabId=tab, selector=selector, value=text)


def click(tab, selector, focus_emulation=False):
    args = {"selector": selector}
    if focus_emulation:
        args["focus_emulation"] = True
    return data("click", tabId=tab, **args)


def mouse_click(tab, selector, focus_emulation=True):
    args = {"selector": selector}
    if focus_emulation:
        args["focus_emulation"] = True
    return data("mouse_click", tabId=tab, **args)


def keys(tab, keys_str, focus_emulation=False):
    if isinstance(keys_str, (list, tuple)):
        keys_str = " ".join(keys_str)
    args = {"keys": keys_str}
    if focus_emulation:
        args["focus_emulation"] = True
    return data("send_keys", tabId=tab, **args)


def wait(tab, timeout=20000, **conds):
    return data("wait", tabId=tab, timeout_ms=timeout, **conds)


def read(tab, max_chars=4000):
    return data("read_page", tabId=tab, max_chars=max_chars)


def shot(tab, path):
    return data("screenshot", tabId=tab, path=path)


def paste_script(text):
    """JS that injects text into the focused composer via a paste event."""
    lit = json.dumps(text)
    return """(() => {
  const text = %s;
  const el = document.activeElement && document.activeElement.matches && document.activeElement.matches('[contenteditable="true"], textarea')
    ? document.activeElement
    : document.querySelector('[data-testid="tweetTextarea_0"], div[role="textbox"][contenteditable="true"], textarea');
  if (!el) return {ok: false, err: 'no composer'};
  el.focus();
  const dt = new DataTransfer();
  dt.setData('text/plain', text);
  el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
  return {ok: true, tag: el.tagName, testid: el.getAttribute('data-testid') || ''};
})()""" % lit


def composer_len_script(selector):
    lit = json.dumps(selector)
    return """(() => {
  const el = document.querySelector(%s);
  if (!el) return {found: false};
  const txt = el.value !== undefined && el.tagName === 'TEXTAREA' ? el.value : (el.innerText || '');
  return {found: true, len: txt.length, head: txt.slice(0, 80)};
})()""" % lit


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("tabs")

    n = sub.add_parser("nav")
    n.add_argument("--tab")
    n.add_argument("--url", required=True)
    n.add_argument("--new-tab", action="store_true")
    n.add_argument("--group")

    e = sub.add_parser("ev")
    e.add_argument("--tab", required=True)
    e.add_argument("--code")
    e.add_argument("--code-file")

    f = sub.add_parser("fill")
    f.add_argument("--tab", required=True)
    f.add_argument("--selector", required=True)
    f.add_argument("--text")
    f.add_argument("--text-file")

    c = sub.add_parser("click")
    c.add_argument("--tab", required=True)
    c.add_argument("--selector", required=True)
    c.add_argument("--focus", action="store_true")

    m = sub.add_parser("mclick")
    m.add_argument("--tab", required=True)
    m.add_argument("--selector", required=True)

    k = sub.add_parser("keys")
    k.add_argument("--tab", required=True)
    k.add_argument("--keys", required=True)
    k.add_argument("--focus", action="store_true")

    w = sub.add_parser("wait")
    w.add_argument("--tab", required=True)
    w.add_argument("--selector")
    w.add_argument("--text")
    w.add_argument("--text-gone")
    w.add_argument("--timeout", type=int, default=20000)

    r = sub.add_parser("read")
    r.add_argument("--tab", required=True)
    r.add_argument("--max", type=int, default=4000)

    s = sub.add_parser("shot")
    s.add_argument("--tab", required=True)
    s.add_argument("--path", required=True)

    a = p.parse_args(argv)
    try:
        if a.cmd == "tabs":
            out = tabs()
        elif a.cmd == "nav":
            out = nav(a.tab, a.url, a.new_tab, a.group)
        elif a.cmd == "ev":
            code = a.code if a.code else open(a.code_file, encoding="utf-8").read()
            out = ev(a.tab, code)
        elif a.cmd == "fill":
            text = a.text if a.text is not None else open(a.text_file, encoding="utf-8").read()
            out = fill(a.tab, a.selector, text)
        elif a.cmd == "click":
            out = click(a.tab, a.selector, a.focus)
        elif a.cmd == "mclick":
            out = mouse_click(a.tab, a.selector)
        elif a.cmd == "keys":
            out = keys(a.tab, a.keys, a.focus)
        elif a.cmd == "wait":
            conds = {}
            if a.selector:
                conds["selector"] = a.selector
            if a.text:
                conds["text"] = a.text
            if a.text_gone:
                conds["text_gone"] = a.text_gone
            out = wait(a.tab, a.timeout, **conds)
        elif a.cmd == "read":
            out = read(a.tab, a.max)
        elif a.cmd == "shot":
            out = shot(a.tab, a.path)
        else:  # pragma: no cover
            p.error("unknown command")
            return 2
    except WBError as exc:
        print(json.dumps({"ok": False, "error": exc.err}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "data": out}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())


def dialog(tab, op="status"):
    return call("dialog", tabId=tab, action=op)


def accept_dialog(tab):
    return call("dialog", tabId=tab, action="accept")
