#!/usr/bin/env python3
"""波次前只读预检：标签页、登录状态、被重定向到登录页。

预检不新建标签页、不发送、不导航。失败只说明这个渠道本波不可用，调用方
应跳过该渠道并记录原因，而不是把动作记成发送失败或触发渠道熔断。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, Optional

from core.browser_attach import (IDENTITY_ATTEMPTS, IDENTITY_RETRY_DELAY,
                             BridgeError, background_focus_ctx,
                             observe_identity_with_retry)

HOME_URLS = {
    "x": "https://x.com/home",
    "github": "https://github.com/notifications",
    "discord": "https://discord.com/channels/@me",
}

# 本波跳过、但不需要人处理的原因：下一波重读即可。渠道不能因此停手，
# 也不能把它记成账号授权失效。
TRANSIENT_REASONS = {"identity_unverified"}


def _page_url(attach, tab: int) -> str:
    try:
        return str(attach.eval(tab, "location.href") or "")
    except Exception:  # noqa: BLE001 - 读不到 URL 不改变结论，交给身份检查
        return ""


def check(policy: Dict[str, Any], *, attach=None, session: Optional[str] = None,
          log=print, data_dir=None, repair: bool = False,
          identity_attempts: int = IDENTITY_ATTEMPTS,
          identity_delay: float = IDENTITY_RETRY_DELAY,
          sleep=time.sleep) -> Dict[str, Any]:
    """逐平台检查可用性；返回 {ok, channels: {site: {...}}}。

    reason 取值：
      tab_not_found        浏览器里没有该站点的标签页
      login_required       页面在登录页，或页面给出未登录的显式证据（要人处理）
      identity_unverified  身份读不出来但没有任何未登录证据：页面没挂载，属本波
                           未验证（`transient: True`，下一波重读，不留人工事项）
      identity_error       身份探测的其他失败
    """
    if attach is None:
        from core.browser_attach import BrowserAttach
        attach = BrowserAttach(session)
    out: Dict[str, Any] = {"ok": True, "channels": {}}
    for site in ("x", "github", "discord"):
        if site not in (policy.get("platforms") or {}):
            continue
        row: Dict[str, Any] = {"site": site, "ok": False, "reason": ""}
        try:
            tab = attach.attach_site(site)
        except BridgeError as exc:
            # 托管任务在 Chrome 重启或休眠后标签组会消失；预检只读，不负责
            # 重建。排程作业（repair=True）允许在预检里重建受管标签，避免
            # 整波因为标签页不在而空转。
            if (repair and data_dir is not None
                    and exc.code in ("tab_not_found", "tab_open_timeout")):
                try:
                    tab = attach.ensure_managed_tab(
                        Path(data_dir), site, HOME_URLS[site],
                        group_title="OVO engagement cycle",
                        prefer_visible=False)
                    row["repaired"] = True
                    log("[preflight/%s] 重建受管标签：%s" % (site, tab))
                except Exception as exc2:  # noqa: BLE001 - 重建失败按不可用处理
                    row.update(reason=getattr(exc2, "code", "") or "tab_not_found",
                               detail=str(exc2)[:200])
                    out["channels"][site] = row
                    out["ok"] = False
                    log("[preflight/%s] %s：%s" % (site, row["reason"], row["detail"]))
                    continue
            else:
                row.update(reason=exc.code or "tab_not_found", detail=str(exc)[:200])
                out["channels"][site] = row
                out["ok"] = False
                log("[preflight/%s] %s：%s" % (site, row["reason"], row["detail"]))
                continue
        except Exception as exc:  # noqa: BLE001 - 预检本身失败不能拖垮整波
            row.update(reason="preflight_error", detail=str(exc)[:200])
            out["channels"][site] = row
            out["ok"] = False
            log("[preflight/%s] preflight_error：%s" % (site, row["detail"]))
            continue
        candidates = (attach.alive_site_tabs(site)
                      if hasattr(attach, "alive_site_tabs") else [tab])
        if not candidates:
            row.update(reason="tab_not_found", detail="没有可用标签页")
            out["channels"][site] = row
            out["ok"] = False
            log("[preflight/%s] tab_not_found" % site)
            continue
        last_error = None
        for tab in candidates:
            url = _page_url(attach, tab)
            row["tab"] = tab
            row["url"] = url[:400]
            if "/login" in url or "/signin" in url or "/session" in url:
                last_error = ("login_required", "页面停在登录页：%s" % url[:200])
                continue
            try:
                with background_focus_ctx(attach, tab):
                    identity = observe_identity_with_retry(
                        attach, site, tab, attempts=identity_attempts,
                        delay=identity_delay, sleep=sleep,
                        log=lambda msg: log("[preflight] " + msg))
                row.update(ok=True, handle=identity.get("handle") or "")
                break
            except BridgeError as exc:
                # 读不到 ≠ 没登录：只有页面给出未登录的显式证据才报 login_required，
                # 否则记「未验证」——本波不写，但没有人工事项，也不会停渠道。
                last_error = ("identity_unverified" if exc.code == "identity_unavailable"
                              else ("login_required" if exc.code == "login_required"
                                    else (exc.code or "identity_error")),
                              str(exc)[:200])
            except Exception as exc:  # noqa: BLE001 - 同上
                last_error = ("identity_error", str(exc)[:200])
        else:
            reason, detail = last_error or ("identity_unverified", "没有可读的登录账号")
            row.update(reason=reason, detail=detail,
                       transient=reason in TRANSIENT_REASONS)
            out["channels"][site] = row
            out["ok"] = False
            log("[preflight/%s] %s：%s" % (site, reason, row["detail"]))
            continue
        out["channels"][site] = row
    return out
