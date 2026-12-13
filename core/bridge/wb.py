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
from contextvars import ContextVar
import json
import os
import secrets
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
#: A write window gets the actions the page-level helpers actually use. CDP is
#: opt-in; tabs/download/query are not needed for a task-scoped write.
WRITE_WINDOW_ACTIONS = (
    "navigate", "wait_for", "scroll", "read", "screenshot",
    "fill", "click", "keys", "submit", "evaluate",
)
DEFAULT_ALLOWED_CDP_METHODS = (
    "Input.insertText",
    "Input.dispatchMouseEvent",
    "Input.dispatchKeyEvent",
    "Emulation.setFocusEmulationEnabled",
)
_EPHEMERAL_GRANT_SECRET = secrets.token_hex(32)
TRUSTED_GRANT_ISSUERS = ("growovo",)
_WRITE_GRANT_VAR: ContextVar = ContextVar("growovo_wb_write_grant", default=None)
_ACTIVE_SESSION_VAR: ContextVar = ContextVar("growovo_wb_active_session", default=None)
_LAST_OPERATION_ID_VAR: ContextVar = ContextVar("growovo_wb_last_operation_id", default="")

_PINNED_READ_SCRIPTS = {
    "document.visibilityState",
    "location.href",
}
_PINNED_WRITE_SCRIPTS: set = set()
_REVOKED_GRANTS: set = set()


def _grant_secret() -> str:
    return os.environ.get("MKT_GRANT_SECRET") or _EPHEMERAL_GRANT_SECRET


def _accepts(callable_obj, name: str) -> bool:
    """Feature-detect a shared-runtime keyword across ovo-lab releases."""
    try:
        import inspect
        return name in inspect.signature(callable_obj).parameters
    except (TypeError, ValueError):
        return False


def _grant_verify_kwargs(grant, **kwargs):
    if not _accepts(grant.verify, "task_id"):
        kwargs.pop("task_id", None)
    if not _accepts(grant.verify, "plan_sha256"):
        kwargs.pop("plan_sha256", None)
    return kwargs


def register_read_script(script: str) -> None:
    """Pin an exact read-only page script into Growovo's ReadScriptCatalog."""
    if script:
        _PINNED_READ_SCRIPTS.add(str(script))


def register_write_script(script: str) -> None:
    """Pin an exact static write-helper script for owner-attested write grants.

    Write scripts are NEVER added to ``_PINNED_READ_SCRIPTS`` so they remain
    denied (``WRITE_AUTH_REQUIRED``) outside an active owner-attested write
    session, while their static SHA-256 digest is included in grants issued by
    :func:`build_write_grant`.
    """
    if script:
        _PINNED_WRITE_SCRIPTS.add(str(script))


def revoke_grant(grant_id: str) -> None:
    """Dynamically revoke a write grant ID for all subsequent browser calls."""
    if grant_id:
        _REVOKED_GRANTS.add(str(grant_id))


def is_grant_revoked(grant_id: str) -> bool:
    return str(grant_id or "") in _REVOKED_GRANTS


def clear_revocations() -> None:
    _REVOKED_GRANTS.clear()


def _read_script_catalog(extra_scripts=()):
    shared = _runtime_browser()
    if shared is None:
        return None
    all_scripts = list(_PINNED_READ_SCRIPTS) + [str(s) for s in (extra_scripts or ()) if s]
    return shared.ReadScriptCatalog(all_scripts)


def _canonical_grant_action(tool: str) -> str:
    mapping = {
        "list_tabs": "tabs",
        "list_browser_tabs": "tabs",
        "attach_tab": "tabs",
        "nav": "navigate",
        "read_page": "read",
        "shot": "screenshot",
        "wait": "wait_for",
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
        "dialog": "click",
        "upload": "fill",
    }
    return mapping.get(tool, tool)


def build_write_grant(*, site: str, account_ref: str = "", task_id: str = "",
                      plan_sha256: str = "", ttl_seconds: int = 600,
                      allowed_actions=WRITE_WINDOW_ACTIONS,
                      allowed_targets=(),
                      allowed_cdp_methods=(),
                      allowed_script_hashes=None,
                      scripts=(),
                      secret: str = ""):
    """Build a signed, task-scoped AuthorizationGrant for one write window."""
    shared = _runtime_browser()
    if shared is None:
        return None
    if allowed_script_hashes is None:
        pinned = set(scripts) if scripts else (_PINNED_READ_SCRIPTS | _PINNED_WRITE_SCRIPTS)
        script_hashes = tuple(sorted({
            shared.script_sha256(script) for script in pinned if script
        }))
    else:
        script_hashes = tuple(allowed_script_hashes)
    issue_kwargs = dict(
        grant_id="growovo-write:%s:%s" % (site, secrets.token_hex(6)),
        issuer="growovo",
        product="growovo",
        site=site,
        account_ref=str(account_ref or "").strip(),
        allowed_actions=tuple(allowed_actions),
        allowed_targets=tuple(allowed_targets),
        allowed_script_hashes=script_hashes,
        allowed_cdp_methods=tuple(allowed_cdp_methods),
        ttl_seconds=ttl_seconds,
    )
    if _accepts(shared.AuthorizationGrant.issue, "task_id"):
        issue_kwargs["task_id"] = str(task_id or "").strip()
    if _accepts(shared.AuthorizationGrant.issue, "plan_sha256"):
        issue_kwargs["plan_sha256"] = str(plan_sha256 or "").strip()
    grant = shared.AuthorizationGrant.issue(**issue_kwargs)
    return grant.sign(secret or _grant_secret())


def set_write_grant(grant) -> None:
    _WRITE_GRANT_VAR.set(grant)


def clear_write_grant() -> None:
    _WRITE_GRANT_VAR.set(None)
    _ACTIVE_SESSION_VAR.set(None)


def active_session():
    return _ACTIVE_SESSION_VAR.get()


def last_operation_id() -> str:
    return str(_LAST_OPERATION_ID_VAR.get() or "")


def _check_write_grant(tool: str, args=None):
    """Pre-flight check matching BrowserSession enforcement rules (no JS blacklist)."""
    params = args if isinstance(args, dict) else {}
    grant = _WRITE_GRANT_VAR.get()
    active = _ACTIVE_SESSION_VAR.get()
    if grant is None and active is not None:
        grant = getattr(active, "authorization_grant", None)
    account_ref = str(
        params.get("account_ref")
        or (getattr(active, "account_ref", "") if active is not None else "")
        or (getattr(grant, "account_ref", "") if grant is not None else "")
    ).strip()
    site = str(
        params.get("site")
        or (getattr(active, "site", "") if active is not None else "")
        or (getattr(grant, "site", "") if grant is not None else "")
    ).strip()
    target = str(params.get("url") or params.get("target") or "").strip()
    task_id = str(
        params.get("task_id")
        or (getattr(active, "task_id", "") if active is not None else "")
        or (getattr(grant, "task_id", "") if grant is not None else "")
    ).strip()
    plan_sha256 = str(
        params.get("plan_sha256")
        or (getattr(active, "plan_sha256", "") if active is not None else "")
        or (getattr(grant, "plan_sha256", "") if grant is not None else "")
    ).strip()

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
        if grant is None:
            return {"code": "WRITE_AUTH_REQUIRED",
                    "message": f"mutating CDP {method!r} requires an active owner-attested write grant"}
        try:
            grant.verify(**_grant_verify_kwargs(
                grant,
                secret=_grant_secret(),
                product="growovo",
                site=site,
                action="cdp_call",
                cdp_method=method,
                target=target,
                account_ref=account_ref,
                task_id=task_id,
                plan_sha256=plan_sha256,
                trusted_issuers=TRUSTED_GRANT_ISSUERS,
                require_signature=True,
                require_account_binding=bool(grant.account_ref),
                revocation_checker=is_grant_revoked,
            ))
        except Exception as exc:
            return {"code": "WRITE_AUTH_DENIED", "message": str(exc)}
        return None
    if tool == "evaluate":
        code = str(params.get("code") or params.get("script") or "")
        catalog = _read_script_catalog()
        is_pinned_read = (
            not bool(params.get("mutating"))
            and catalog is not None
            and bool(code)
            and catalog.allows(code)
        )
        if is_pinned_read:
            return None
        if grant is None:
            return {"code": "WRITE_AUTH_REQUIRED",
                    "message": "unpinned evaluate requires an active owner-attested write grant"}
        try:
            grant.verify(**_grant_verify_kwargs(
                grant,
                secret=_grant_secret(),
                product="growovo",
                site=site,
                action="evaluate",
                script=code,
                target=target,
                account_ref=account_ref,
                task_id=task_id,
                plan_sha256=plan_sha256,
                trusted_issuers=TRUSTED_GRANT_ISSUERS,
                require_signature=True,
                require_account_binding=bool(grant.account_ref),
                revocation_checker=is_grant_revoked,
            ))
        except Exception as exc:
            return {"code": "WRITE_AUTH_DENIED", "message": str(exc)}
        return None
    if tool not in WRITE_TOOLS:
        return None
    if grant is None:
        return {"code": "WRITE_AUTH_REQUIRED",
                "message": "owner-attested write grant is not active"}
    try:
        grant.verify(**_grant_verify_kwargs(
            grant,
            secret=_grant_secret(),
            product="growovo",
            site=site,
            action=_canonical_grant_action(tool),
            target=target,
            account_ref=account_ref,
            task_id=task_id,
            plan_sha256=plan_sha256,
            trusted_issuers=TRUSTED_GRANT_ISSUERS,
            require_signature=True,
            require_account_binding=bool(grant.account_ref),
            revocation_checker=is_grant_revoked,
        ))
    except Exception as exc:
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
                grant_secret="", account_ref="", audit=None, lane_lock=None,
                site_lease=None, require_site_lease=False, auto_renew_lease=False,
                require_signature=None, require_account_binding=None,
                trusted_issuers=TRUSTED_GRANT_ISSUERS,
                revocation_checker=None,
                task_id="", plan_sha256="", timeout=30.0, retries=2,
                read_scripts=(), ttl_seconds=3600):
    """Build a scoped ``ovo_runtime.browser.BrowserSession`` over WebBridge."""
    shared = _runtime_browser()
    if shared is None:
        raise ImportError("scoped WebBridge session requires ovo-lab (ovo_runtime.browser)")
    transport = shared.WebBridgeTransport(
        DAEMON, session=SESSION, timeout=timeout, retries=retries, wire_format="action",
    )
    secret = grant_secret or _grant_secret()
    grant = authorization_grant
    if scope == "write_authorized" and grant is None:
        token = authorization_token or os.environ.get("MKT_WRITE_AUTHORIZATION", "")
        if not str(token or "").strip():
            raise shared.ScopeViolationError("Growovo write session requires an authorization grant")
        if str(token).strip().startswith("{"):
            grant = shared.AuthorizationGrant.from_json(str(token).strip())
        else:
            issue_kwargs = dict(
                grant_id="growovo:%s" % token,
                issuer="growovo",
                product=product,
                site=site,
                account_ref=str(account_ref or "").strip(),
                allowed_actions=WRITE_WINDOW_ACTIONS,
                allowed_script_hashes=tuple(sorted({
                    shared.script_sha256(script)
                    for script in (_PINNED_READ_SCRIPTS | _PINNED_WRITE_SCRIPTS | set(read_scripts or ()))
                    if script
                })),
                allowed_cdp_methods=DEFAULT_ALLOWED_CDP_METHODS,
                ttl_seconds=ttl_seconds,
            )
            if _accepts(shared.AuthorizationGrant.issue, "task_id"):
                issue_kwargs["task_id"] = str(task_id or "").strip()
            if _accepts(shared.AuthorizationGrant.issue, "plan_sha256"):
                issue_kwargs["plan_sha256"] = str(plan_sha256 or "").strip()
            grant = shared.AuthorizationGrant.issue(**issue_kwargs).sign(secret)
    catalog = _read_script_catalog(read_scripts)
    eff_require_sig = (scope == "write_authorized") if require_signature is None else bool(require_signature)
    eff_require_acct = (scope == "write_authorized") if require_account_binding is None else bool(require_account_binding)
    eff_revocation = revocation_checker if revocation_checker is not None else is_grant_revoked
    session_kwargs = dict(
        product=product, scope=scope, site=site,
        authorization_grant=grant, grant_secret=secret,
        account_ref=str(account_ref or "").strip(),
        trusted_issuers=tuple(trusted_issuers or ()),
        require_signature=eff_require_sig,
        require_account_binding=eff_require_acct,
        revocation_checker=eff_revocation,
        read_script_catalog=catalog, audit=audit, lane_lock=lane_lock,
        site_lease=site_lease,
        require_site_lease=bool(require_site_lease),
        auto_renew_lease=bool(auto_renew_lease),
        task_id=str(task_id or ""),
    )
    if _accepts(shared.BrowserSession.__init__, "plan_sha256"):
        session_kwargs["plan_sha256"] = str(plan_sha256 or "")
    return shared.BrowserSession(transport, **session_kwargs)


def write_window_session(*, site: str, account_ref: str = "", task_id: str = "",
                         plan_sha256: str = "", allowed_actions=WRITE_WINDOW_ACTIONS,
                         allowed_targets=(), allowed_cdp_methods=(),
                         scripts=(), data_dir=None, ttl_seconds: int = 600,
                         lease_ttl_seconds: int = 300,
                         lease_wait_seconds: float = 2.0, grant_secret: str = ""):
    """Context manager unifying BrowserSession + fail-closed SiteLease + persistent AuditLedger."""
    from contextlib import contextmanager
    import importlib
    import tempfile
    from pathlib import Path

    @contextmanager
    def _ctx():
        shared = _runtime_browser()
        if shared is None:
            raise ImportError("write_window_session requires ovo-lab (ovo_runtime.browser)")
        acct = str(account_ref or "").strip()
        if not acct:
            raise shared.ScopeViolationError(
                "Growovo write_window_session requires a non-empty account_ref"
            )
        secret = grant_secret or _grant_secret()
        grant = build_write_grant(
            site=site,
            account_ref=acct,
            task_id=task_id,
            plan_sha256=plan_sha256,
            allowed_actions=allowed_actions,
            allowed_targets=allowed_targets,
            allowed_cdp_methods=allowed_cdp_methods,
            scripts=scripts,
            ttl_seconds=ttl_seconds,
            secret=secret,
        )
        lease_mod = importlib.import_module("ovo_runtime.lease")
        if data_dir is not None:
            state_dir = Path(data_dir) / "state"
            audit_path = str(state_dir / "browser-audit.jsonl")
            lease_dir = state_dir / "site-leases"
        else:
            audit_path = None
            lease_dir = Path(tempfile.gettempdir()) / "growovo-site-leases"
        mgr = lease_mod.SiteLeaseManager(
            str(lease_dir),
            ttl_seconds=lease_ttl_seconds,
            wait_seconds=lease_wait_seconds,
        )
        # Fail-closed: if SiteLease acquisition fails or conflicts, refuse execution.
        lease = mgr.acquire(site, owner="growovo", task_id=str(task_id or "write"))
        try:
            audit = shared.AuditLedger(path=audit_path)
            session = session_for(
                scope="write_authorized",
                site=site,
                authorization_grant=grant,
                grant_secret=secret,
                account_ref=acct,
                audit=audit,
                site_lease=lease,
                require_site_lease=True,
                auto_renew_lease=True,
                require_signature=True,
                require_account_binding=True,
                trusted_issuers=TRUSTED_GRANT_ISSUERS,
                revocation_checker=is_grant_revoked,
                task_id=task_id,
                plan_sha256=plan_sha256,
            )
        except Exception:
            lease.release()
            raise
        grant_token = _WRITE_GRANT_VAR.set(grant)
        session_token = _ACTIVE_SESSION_VAR.set(session)
        try:
            yield session
        finally:
            try:
                session.close()
            finally:
                _ACTIVE_SESSION_VAR.reset(session_token)
                _WRITE_GRANT_VAR.reset(grant_token)

    return _ctx()


def call(_tool, _timeout=180, **args):
    """Execute a WebBridge tool strictly through ``ovo_runtime.browser.BrowserSession``."""
    _normalize(args)
    shared = _runtime_browser()
    if shared is None:
        denied = _check_write_grant(_tool, args)
        if denied is not None:
            return {"ok": False, "error": denied}
        return _local_call(_tool, _timeout, **args)

    canonical = _canonical_grant_action(_tool)
    active = _ACTIVE_SESSION_VAR.get()
    if active is not None:
        session = active
        ephemeral = False
    else:
        grant = _WRITE_GRANT_VAR.get()
        if grant is not None:
            try:
                session = session_for(
                    scope="write_authorized",
                    site=str(getattr(grant, "site", "") or "x.com"),
                    authorization_grant=grant,
                    grant_secret=_grant_secret(),
                    account_ref=str(getattr(grant, "account_ref", "") or ""),
                    require_signature=True,
                    require_account_binding=bool(getattr(grant, "account_ref", "")),
                    trusted_issuers=TRUSTED_GRANT_ISSUERS,
                    revocation_checker=is_grant_revoked,
                    require_site_lease=False,
                    timeout=float(_timeout),
                    retries=max(0, RETRY_TRANSPORT - 1),
                )
            except Exception as exc:
                return {"ok": False, "error": {"code": "WRITE_AUTH_DENIED", "message": str(exc)}}
            ephemeral = True
        else:
            session = session_for(
                scope="read_only",
                site=str(args.get("site") or "x.com"),
                timeout=float(_timeout),
                retries=max(0, RETRY_TRANSPORT - 1),
            )
            ephemeral = True

    wire_params = dict(args)
    if canonical == "evaluate" and "code" in wire_params and "script" not in wire_params:
        wire_params["script"] = wire_params["code"]
    target = str(
        wire_params.get("url")
        or wire_params.get("selector")
        or wire_params.get("method")
        or ""
    )
    try:
        env = session.dispatch(
            canonical,
            wire_params,
            target=target,
            wire_action=_tool,
            timeout=float(_timeout),
            mutating=bool(wire_params.get("mutating")),
        )
    except shared.IndeterminateWriteError as exc:
        if exc.operation_id:
            _LAST_OPERATION_ID_VAR.set(str(exc.operation_id))
        return {
            "ok": False,
            "operation_id": str(exc.operation_id or ""),
            "error": {"code": "indeterminate", "message": str(exc), "action": _tool, "retryable": False},
        }
    except shared.ChallengeDetectedError as exc:
        return {"ok": False, "error": {"code": "CHALLENGE_DETECTED", "message": str(exc)}}
    except shared.ScopeViolationError as exc:
        msg = str(exc)
        if "never exposed" in msg.lower():
            code = "FORBIDDEN_CDP"
        elif session.scope != "write_authorized":
            code = "WRITE_AUTH_REQUIRED"
        else:
            code = "WRITE_AUTH_DENIED"
        return {"ok": False, "error": {"code": code, "message": msg}}
    except shared.BrowserRuntimeError as exc:
        msg = str(exc)
        code = "LEASE_BLOCKED" if "lease" in msg.lower() else "transport"
        return {"ok": False, "error": {"code": code, "message": msg}}
    finally:
        if ephemeral:
            session.close()

    op_id = str(env.get("operation_id") or "") if isinstance(env, dict) else ""
    if op_id:
        _LAST_OPERATION_ID_VAR.set(op_id)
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
