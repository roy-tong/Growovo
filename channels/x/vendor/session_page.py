import os


def automation_page(context, url_prefixes=None):
    pages = list(context.pages)
    managed_url = os.environ.get("MKT_MANAGED_TAB_URL", "")
    if managed_url:
        for page in pages:
            if page.url == managed_url or page.url.startswith(managed_url.rstrip("/") + "/"):
                return page
        raise RuntimeError(
            "managed_tab_required: no x.com/home tab in this CDP browser; "
            "open x.com/home in the debug browser or use browser-attach")
    prefixes = tuple(url_prefixes or ("https://x.com/", "https://twitter.com/"))
    for page in pages:
        if page.url.startswith(prefixes):
            return page
    for page in pages:
        if page.url in ("about:blank", "chrome://newtab/", "chrome://newtab"):
            return page
    raise RuntimeError("managed_tab_required: reuse a WebMonitor managed tab; Playwright new_page is disabled")


def emulate_background_focus(page, enabled=True):
    """Enable/disable CDP focus emulation without bringing the tab to front."""
    try:
        cdp_session = getattr(page, "_ovo_focus_cdp", None)
        if cdp_session is None and enabled:
            ctx = getattr(page, "context", None)
            if ctx is not None and hasattr(ctx, "new_cdp_session"):
                cdp_session = ctx.new_cdp_session(page)
                setattr(page, "_ovo_focus_cdp", cdp_session)
        if cdp_session is not None:
            cdp_session.send("Emulation.setFocusEmulationEnabled", {"enabled": bool(enabled)})
            if not enabled:
                try:
                    cdp_session.detach()
                except Exception:
                    pass
                try:
                    delattr(page, "_ovo_focus_cdp")
                except Exception:
                    pass
            return True
    except Exception:
        pass
    return False


def release_page(page):
    if hasattr(page, "release_background_focus"):
        try:
            page.release_background_focus()
        except Exception:
            pass
    elif getattr(page, "_ovo_focus_cdp", None) is not None:
        emulate_background_focus(page, False)
    return None


def connect_browser(browser_type, endpoint):
    """Preserve the existing browser context using Playwright's native option."""
    import inspect
    kwargs = {}
    if "no_defaults" in inspect.signature(browser_type.connect_over_cdp).parameters:
        kwargs["no_defaults"] = True
    return browser_type.connect_over_cdp(endpoint, **kwargs)
