#!/usr/bin/env python3
"""X engine: WebBridge transport + client-side routing + in-page polling.

Measured on the user's own Chrome (2026-11-20):
  WebBridge round trip   3-10ms
  full page navigation   ~6.0s
  client-side route nav  ~1.0s   (history.pushState + popstate)
  reply send + confirm   ~0.9s

The old post_x.py paid 25-40s per action: every step was a separate round trip
followed by a blind sleep, on top of a 6s full page load. A reply here is
1 round trip to open the composer, 1 to send, 1 banner probe: ~2.5-3s total.

  python3 x_engine.py reply    --tab 123 --url ... --text-file f.md
  python3 x_engine.py original --tab 123 --text-file f.md
  python3 x_engine.py run      --plan plan.json --tabs 123,456 --gap 6
  python3 x_engine.py readback --tab 123 --handle elliwoodtong --manifest m.json
"""
import argparse
import json
from pathlib import Path
import sys
import threading
import time
import urllib.parse

from . import wb  # noqa: E402
from .x_engine_js import (
    AFTER_SEND,
    BOX,
    CLEAR_BOX,
    CLEAR_COMPOSER_DRY,
    CLICK_QUOTE_ITEM,
    CLICK_REPLY_BTN,
    CLICK_RETWEET_MENU,
    CLICK_SEND,
    DISMISS_STRAY_DIALOG,
    FOCUS_COMPOSER,
    FOLLOW_CLICK,
    FOLLOW_STATE,
    LIKE_CLICK,
    LIKE_STATE,
    MEDIA_STATE,
    OPEN_COMPOSER,
    OPEN_REPLY,
    OPEN_REPLY_NATIVE,
    PAGE_SNAPSHOT,
    QUOTE_STATE,
    READBACK,
    READBACK_ONE,
    RELOAD_PAGE,
    REPLY_FAST,
    ROUTE,
    SCROLL_TIMELINE,
    STALE_MODAL,
    STATUS_AFTER_SEND,
    STATUS_IDS,
)

WARN_WORDS = [
    "出错", "失败", "限制", "验证", "something went wrong", "try again",
    "rate limit", "not allowed", "suspended", "unable to", "couldn't send",
]

CHECK_BANNER = """(() => {
  const nodes = Array.from(document.querySelectorAll(
    '[role="alert"], [data-testid="toast"], [data-testid="errorBanner"], [data-testid="emptyState"]'
  ));
  let text = nodes.map(n => n.innerText || '').join('\\n');
  const shellMounted = document.querySelector(
    '[data-testid="primaryColumn"], [data-testid="SideNav_NewTweet_Button"], main article, main textarea, a[aria-label="个人资料"], a[aria-label="Profile"], button[aria-label="账号菜单"], button[aria-label="Account menu"]'
  );
  if (!shellMounted) {
    const shell = document.querySelector('[data-testid="error-detail"], main, body');
    if (shell) text += '\\n' + (shell.innerText || '').slice(0, 600);
  }
  const low = text.toLowerCase();
  return {hits: %s.filter(w => low.includes(w)), len: text.length};
})()""" % json.dumps(WARN_WORDS)


def _path_of(url):
    u = urllib.parse.urlparse(url)
    return u.path or "/"


def _sid_of(url):
    parts = [p for p in urllib.parse.urlparse(url).path.split("/") if p]
    return parts[-1] if parts and parts[-2:-1] == ["status"] else ""


def _send_script(text, dupe_prefix=None):
    return r"""(async () => {
  const TEXT = %s;
  const DUPE = %s;
  const t0 = Date.now();
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const vis = e => e && e.getBoundingClientRect().height > 0;
  const flat = s => (s || '').replace(/\s+/g, ' ').trim();
  const tas = Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"]')).filter(vis);
  if (!tas.length) return {ok: false, err: 'no composer'};
  const el = tas[tas.length - 1];
  if (DUPE) {
    const key = flat(DUPE).slice(0, 60);
    for (const a of Array.from(document.querySelectorAll('article'))) {
      if (flat(a.innerText).includes(key)) return {ok: false, err: 'dupe_in_thread', dupe: key};
    }
  }
  el.focus();
  const dt = new DataTransfer();
  dt.setData('text/plain', TEXT);
  el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
  let got = 0;
  for (let i = 0; i < 40; i++) {
    got = (el.innerText || '').length;
    if (got >= Math.min(TEXT.length, TEXT.length * 0.85)) break;
    await sleep(50);
  }
  if (!got) return {ok: false, err: 'paste did not land'};
  let btn = null;
  let n = el;
  for (let d = 0; d < 30 && n; d++) {
    const b = n.querySelector('[data-testid="tweetButtonInline"], [data-testid="tweetButton"]');
    if (b) { btn = b; break; }
    n = n.parentElement;
  }
  if (!btn) return {ok: false, err: 'no send button', len: got};
  if (btn.getAttribute('aria-disabled') === 'true' || btn.disabled === true) {
    return {ok: false, err: 'send button disabled', len: got};
  }
  btn.click();
  let cleared = false;
  for (let i = 0; i < 100; i++) {
    const alive = document.body.contains(el);
    if (!alive || !(el.innerText || '').length) { cleared = true; break; }
    await sleep(50);
  }
  return {ok: cleared, cleared: cleared, len: got, clickMs: Date.now() - t0};
})()""" % (json.dumps(text), json.dumps(dupe_prefix or ""))


class Stop(Exception):
    """Raised when the platform signals a hard stop."""


def _prep(tab):
    """Clear a stale compose shell left behind by an earlier run."""
    st = {}
    for _ in range(4):
        try:
            st = wb.ev(tab, STALE_MODAL).get("value") or {}
        except Exception:  # noqa: BLE001 - probe only
            st = {}
        if not st.get("dialogs") and not (st.get("path") == "/compose/post" and not st.get("composer")):
            return st
        time.sleep(0.25)
    return st


def _banner(tab):
    try:
        return wb.ev(tab, CHECK_BANNER).get("value") or {}
    except Exception:  # noqa: BLE001 - a banner probe must never mask a send
        return {}


def _full_nav(tab, url):
    try:
        wb.nav(tab, url)
        return True
    except Exception as e:  # noqa: BLE001 - beforeunload / heavy route
        msg = str(e)
        if "beforeunload" in msg:
            try:
                wb.accept_dialog(tab)
            except Exception:  # noqa: BLE001
                pass
            try:
                wb.nav(tab, url)
                return True
            except Exception as e2:  # noqa: BLE001
                return "page load timeout" in str(e2) or "timeout" in str(e2)
        return "page load timeout" in msg or "timeout" in msg


def _flat(text):
    return " ".join(str(text or "").split()).strip()


def _snapshot(tab):
    try:
        return wb.ev(tab, PAGE_SNAPSHOT).get("value") or {}
    except Exception:  # noqa: BLE001
        return {}


def _reload(tab, settle: float = 3.0):
    """强制整页重载一次。

    整页 navigate 到同一路径时，X 的客户端路由可能接管而不重新取数据，
    帖子就一直是「未渲染」。reload 一定会重新加载文档。
    """
    try:
        wb.ev(tab, RELOAD_PAGE)
    except Exception:  # noqa: BLE001 - reload 会打断本次 evaluate，属预期
        pass
    time.sleep(settle)
    return True


def reply(tab, url, text, dupe_prefix=None, dry=False):
    t0 = time.time()
    prep = _prep(tab)
    if prep.get("dialogs") and not prep.get("composer"):
        return {"kind": "reply", "target": url, "ok": False,
                "err": "stale modal", "prep": prep, "ms": round((time.time() - t0) * 1000)}
    sid = _sid_of(url)
    opened = wb.ev(tab, OPEN_REPLY % (json.dumps(_path_of(url)), json.dumps(sid))).get("value") or {}
    if not opened.get("ok"):
        if not _full_nav(tab, url):
            return {"kind": "reply", "target": url, "ok": False, "err": "nav failed", "open": opened}
        opened = wb.ev(tab, OPEN_REPLY % (json.dumps(_path_of(url)), json.dumps(sid))).get("value") or {}
        opened["fallback_full_nav"] = True
        if not opened.get("ok"):
            return {"kind": "reply", "target": url, "ok": False,
                    "err": "prep: " + str(opened.get("err")), "open": opened,
                    "ms": round((time.time() - t0) * 1000)}
    if dry:
        wb.ev(tab, """(() => {
          const tas = Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"]'))
            .filter(t => (t.innerText||'').trim().length > 0);
          for (const e of tas) { e.focus(); document.execCommand('selectAll'); document.execCommand('delete'); e.innerHTML=''; }
          return tas.length;
        })()""")
        return {"kind": "reply", "target": url, "ok": True, "dry": True, "open": opened,
                "ms": round((time.time() - t0) * 1000)}
    sent = wb.ev(tab, _send_script(text, dupe_prefix)).get("value") or {}
    if sent.get("err") == "dupe_in_thread":
        return {"kind": "reply", "target": url, "ok": False, "dupe": True,
                "err": "dupe_in_thread", "open": opened, "ms": round((time.time() - t0) * 1000)}
    if not sent.get("ok"):
        return {"kind": "reply", "target": url, "ok": False, "err": sent.get("err"),
                "sent": sent, "open": opened, "ms": round((time.time() - t0) * 1000)}
    banner = _banner(tab)
    if banner.get("hits"):
        raise Stop("banner:%s url=%s" % (",".join(banner["hits"]), url))
    return {"kind": "reply", "target": url, "ok": True, "open": opened, "sent": sent,
            "ms": round((time.time() - t0) * 1000)}


def original(tab, text, dry=False, media=None):
    t0 = time.time()
    out = {"kind": "original", "dry": bool(dry), "steps": {}}
    media_files = validate_media_paths(media) if media else []
    opened = wb.ev(tab, OPEN_COMPOSER).get("value") or {}
    if not opened.get("ok"):
        _full_nav(tab, "https://x.com/home")
        opened = wb.ev(tab, OPEN_COMPOSER).get("value") or {}
        opened["fallback_full_nav"] = True
    if not opened.get("ok"):
        return {"kind": "original", "ok": False, "err": "prep: " + str(opened.get("err")), "open": opened}
    out["open"] = opened
    if dry:
        wb.ev(tab, CLEAR_COMPOSER_DRY)
        return {"kind": "original", "ok": True, "dry": True, "open": opened,
                "media_count": len(media_files)}

    box = _wait_box(tab, timeout=10.0)
    if not box.get("found"):
        return {"kind": "original", "ok": False, "err": "no composer box", "open": opened}

    w = _write_text(tab, text)
    out["steps"]["fill"] = w["attempts"]
    out["len"] = w.get("len", 0)
    if not w.get("ok"):
        out.update({"ok": False, "err": w.get("err"), "got": w, "ms": round((time.time() - t0) * 1000)})
        return out

    if media_files:
        m = _attach_media(tab, media_files, in_dialog=bool(box.get("inDialog")))
        out["steps"]["media"] = m
        if not m.get("ok"):
            out.update({"ok": False, "err": m.get("err") or "media attach failed",
                        "media": m, "ms": round((time.time() - t0) * 1000)})
            return out

    exclude = _status_ids(tab)
    t2 = time.time()
    sent = wb.ev(tab, CLICK_SEND).get("value") or {}
    out["steps"]["send"] = round((time.time() - t2) * 1000)
    out["sent"] = sent
    if not sent.get("ok"):
        out.update({"ok": False, "err": sent.get("err") or "send click failed",
                    "ms": round((time.time() - t0) * 1000)})
        return out

    head = _flat(text)[:40]
    t3 = time.time()
    after = {}
    while time.time() - t3 < 10.0:
        snap = _snapshot(tab)
        hit = sum(1 for a in (snap.get("articles") or []) if head and head in _flat(a.get("text")))
        after = {
            "box": bool(snap.get("boxFound")),
            "len": int(snap.get("boxLen") or 0),
            "articles": len(snap.get("articles") or []),
            "hit": hit,
            "toast": str(snap.get("toastText") or "")[:80],
        }
        if (after["box"] and not after["len"]) or not after["box"] or after["hit"] or after["toast"]:
            break
        time.sleep(0.4)
    out["steps"]["cleared"] = round((time.time() - t3) * 1000)
    out["after"] = after
    ok = bool((after.get("box") and not after.get("len")) or not after.get("box")
              or after.get("hit") or after.get("toast"))
    if not ok:
        out.update({"ok": False, "err": "composer did not clear after send",
                    "ms": round((time.time() - t0) * 1000)})
        return out
    status = _status_after(tab, exclude, text)
    banner = _banner(tab)
    if banner.get("hits"):
        raise Stop("banner:%s original" % ",".join(banner["hits"]))
    out.update({"ok": True, "status": status, "ms": round((time.time() - t0) * 1000)})
    return out


def _scan_at(tab, url, manifest, timeout):
    """Scan one page for the manifest prefixes using pinned read-only snapshot."""
    absolute = url if url.startswith("http") else "https://x.com" + url
    route = url if url.startswith("/") else _path_of(url)
    snap = _snapshot(tab)
    if snap.get("pathname") != route:
        _full_nav(tab, absolute)
    found = {}
    t0 = time.time()
    navved = snap.get("pathname") != route
    scrolls = 0
    while time.time() - t0 < timeout:
        snap = _snapshot(tab)
        for a in snap.get("articles") or []:
            sid = str(a.get("sid") or "")
            if not sid.isdigit():
                continue
            txt = _flat(a.get("text"))
            for item in manifest:
                key = item["key"]
                pref = _flat(item.get("prefix"))
                if key not in found and pref and pref in txt:
                    found[key] = sid
        if len(found) >= len(manifest):
            return found
        if not navved and time.time() - t0 > 3.0:
            _full_nav(tab, absolute)
            navved = True
        elif scrolls < 3 and (snap.get("articles") or []):
            try:
                wb.ev(tab, SCROLL_TIMELINE)
                scrolls += 1
            except Exception:  # noqa: BLE001
                pass
        time.sleep(0.8)
    return found


def readback(tab, handle, manifest, timeout=30.0):
    """manifest: [{"key": "...", "prefix": "...", "url": "..."}] -> {key: status_id}

    Each entry is looked up on its own thread page (the reply is in the thread it
    answered), falling back to the profile timeline when no url is given.
    /with_replies is avoided as the primary entry: it leaves its column unmounted
    in a background tab, which made earlier readbacks report a sent reply as
    missing.
    """
    deadline = time.time() + float(timeout)
    out = {}
    groups = {}
    for item in manifest:
        url = str(item.get("url") or "/%s" % handle)
        groups.setdefault(url, []).append(item)
    for url, items in groups.items():
        left = deadline - time.time()
        if left <= 0:
            break
        found = _scan_at(tab, url, items, max(2.0, left))
        out.update(found)
    return out


def run_plan(plan, tabs, gap=6.0, dry=False, log=print):
    """Batch: one worker per tab, sends spaced by `gap` seconds."""
    results = []
    lock = threading.Lock()
    queue = list(plan)
    next_slot = [0.0]

    def worker(tab):
        while True:
            with lock:
                if not queue:
                    return
                item = queue.pop(0)
                now = time.time()
                wait = max(0.0, next_slot[0] - now)
                next_slot[0] = max(now, next_slot[0]) + gap
            if wait:
                time.sleep(wait)
            try:
                if item["kind"] == "reply":
                    r = reply(tab, item["url"], item["text"], item.get("dupe"), dry=dry)
                else:
                    r = original(tab, item["text"], dry=dry)
            except Stop as e:
                with lock:
                    queue.clear()
                r = {"kind": item["kind"], "target": item.get("url"), "ok": False,
                     "stop": True, "err": str(e)}
            except Exception as e:  # noqa: BLE001 - one bad item must not kill the wave
                r = {"kind": item["kind"], "target": item.get("url"), "ok": False,
                     "err": "%s: %s" % (type(e).__name__, str(e)[:300])}
            r["id"] = item.get("id")
            with lock:
                results.append(r)
                log(json.dumps(r, ensure_ascii=False))

    threads = [threading.Thread(target=worker, args=(t,), daemon=True) for t in tabs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("reply")
    r.add_argument("--tab", required=True)
    r.add_argument("--url", required=True)
    r.add_argument("--text-file", required=True)
    r.add_argument("--dry", action="store_true")

    o = sub.add_parser("original")
    o.add_argument("--tab", required=True)
    o.add_argument("--text-file", required=True)
    o.add_argument("--dry", action="store_true")

    b = sub.add_parser("run")
    b.add_argument("--plan", required=True)
    b.add_argument("--tabs", required=True)
    b.add_argument("--gap", type=float, default=6.0)
    b.add_argument("--dry", action="store_true")

    k = sub.add_parser("readback")
    k.add_argument("--tab", required=True)
    k.add_argument("--handle", required=True)
    k.add_argument("--manifest", required=True)

    a = p.parse_args()
    if a.cmd == "reply":
        out = reply(a.tab, a.url, open(a.text_file, encoding="utf-8").read().strip(), dry=a.dry)
    elif a.cmd == "original":
        out = original(a.tab, open(a.text_file, encoding="utf-8").read().strip(), dry=a.dry)
    elif a.cmd == "run":
        plan = json.load(open(a.plan, encoding="utf-8"))
        items = plan["items"] if isinstance(plan, dict) else plan
        tabs = [int(t) for t in a.tabs.split(",")]
        t0 = time.time()
        res = run_plan(items, tabs, gap=a.gap, dry=a.dry)
        out = {"count": len(res), "ok": sum(1 for x in res if x.get("ok")),
               "wall_s": round(time.time() - t0, 1), "results": res}
    else:
        manifest = json.load(open(a.manifest, encoding="utf-8"))
        out = readback(a.tab, a.handle, manifest)
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())


# ---------------------------------------------------------------------------
# reply_fast: open -> paste -> send in ONE in-page script.
# The old two-call flow (OPEN_REPLY then _send_script) lost the composer in the
# gap: X collapses a reply box that is not focused, and a stray empty modal can
# make OPEN_REPLY report ok on the wrong textarea.
# ---------------------------------------------------------------------------


def reply_fast(tab, url, text, dupe_prefix=None, dry=False):
    """One round trip: route, click reply, paste, send. Falls back to full nav."""
    t0 = time.time()
    script = REPLY_FAST % (json.dumps(_path_of(url)), json.dumps(_sid_of(url)),
                           json.dumps(text), json.dumps(dupe_prefix or ""),
                           "true" if dry else "false")
    out = wb.ev(tab, script).get("value") or {}
    if not out.get("ok") and str(out.get("err", "")).startswith("article not rendered"):
        if _full_nav(tab, url):
            out = wb.ev(tab, script).get("value") or {}
            out["fallback_full_nav"] = True
    if out.get("ok") and not dry:
        banner = _banner(tab)
        if banner.get("hits"):
            raise Stop("banner:%s url=%s" % (",".join(banner["hits"]), url))
    out.update({"kind": "reply", "target": url, "ms": round((time.time() - t0) * 1000)})
    return out


# --- native-input reply path (2026-11-20) -------------------------------------
# Draft.js ignores synthetic ClipboardEvent('paste') entirely, and its
# innerText stays empty when nothing was actually inserted. The browser's own
# input pipeline (WebBridge "fill") does land, so the reply flow is:
#   1 JS call: route to the status, click Reply, wait for the composer
#   1 native fill: write the text through the real input pipeline
#   1 JS call: click send and return at once
# Send confirmation comes from a search readback, not from the composer going
# blank: X keeps the reply compose page open after a successful send.


# 发送前页面上已存在的 status id；发送后新出现的才是本次动作的候选。

# 发送后的回执绑定：优先地址栏（单帖页），其次 toast 里的状态链接，
# 最后是正文命中前缀的 article 自链接。只在页面自己给出 id 时返回。


def _wait_box(tab, timeout=15.0):
    """Poll for a visible reply composer; a hidden tab cannot wait in-page."""
    t0 = time.time()
    last = {}
    while time.time() - t0 < timeout:
        last = wb.ev(tab, BOX).get("value") or {}
        if last.get("found"):
            return last
        time.sleep(0.3)
    return last


IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
ANIMATED_EXTENSIONS = frozenset({".gif", ".mp4", ".mov"})
ALLOWED_MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | ANIMATED_EXTENSIONS


def validate_media_paths(media_paths) -> list:
    """Validate local media files against X attachment limits (<=4 images or 1 video/GIF)."""
    if not media_paths:
        return []
    if isinstance(media_paths, (str, Path)):
        raw_list = [media_paths]
    else:
        raw_list = list(media_paths)
    resolved = []
    kinds = set()
    for raw in raw_list:
        text = str(raw or "").strip()
        if not text:
            continue
        path = Path(text).expanduser().resolve()
        if not path.is_file():
            raise ValueError("media file not found: %s" % text)
        if path.stat().st_size <= 0:
            raise ValueError("media file is empty: %s" % text)
        ext = path.suffix.lower()
        if ext not in ALLOWED_MEDIA_EXTENSIONS:
            raise ValueError("unsupported X media extension %r (allowed: %s)"
                             % (ext, ", ".join(sorted(ALLOWED_MEDIA_EXTENSIONS))))
        kinds.add("animated" if ext in ANIMATED_EXTENSIONS else "image")
        resolved.append(str(path))
    if not resolved:
        return []
    if len(kinds) > 1:
        raise ValueError("X does not allow mixing images with video/GIF in the same post")
    if "animated" in kinds and len(resolved) > 1:
        raise ValueError("X allows at most 1 video or GIF per post")
    if "image" in kinds and len(resolved) > 4:
        raise ValueError("X allows at most 4 images per post")
    return resolved


def _attach_media(tab, media_paths, *, in_dialog: bool = False, timeout: float = 25.0):
    """Attach local image/video files to X composer via CDP DOM.setFileInputFiles."""
    files = validate_media_paths(media_paths)
    if not files:
        return {"ok": True, "count": 0}
    has_video = any(Path(p).suffix.lower() in ANIMATED_EXTENSIONS for p in files)
    wait_budget = max(float(timeout), 45.0 if has_video else 15.0)
    doc_env = wb.call("cdp", tabId=tab, method="DOM.getDocument", params={"depth": 1})
    if not doc_env.get("ok"):
        return {"ok": False, "err": "media_dom_doc_failed", "detail": doc_env.get("error")}
    root_id = (((doc_env.get("data") or {}).get("result") or {}).get("root") or {}).get("nodeId")
    if not root_id:
        root_id = ((doc_env.get("data") or {}).get("root") or {}).get("nodeId")
    if not root_id:
        return {"ok": False, "err": "media_dom_root_missing"}
    selectors = (
        ('[role="dialog"] input[data-testid="fileInput"]', 'input[data-testid="fileInput"]')
        if in_dialog
        else ('input[data-testid="fileInput"]', '[role="dialog"] input[data-testid="fileInput"]')
    )
    node_id = 0
    for sel in selectors:
        q_env = wb.call("cdp", tabId=tab, method="DOM.querySelector",
                        params={"nodeId": int(root_id), "selector": sel})
        if q_env.get("ok"):
            data = q_env.get("data") or {}
            cand = (data.get("result") or {}).get("nodeId") if isinstance(data.get("result"), dict) else data.get("nodeId")
            if cand:
                node_id = int(cand)
                break
    if not node_id:
        return {"ok": False, "err": "media_file_input_not_found"}
    set_env = wb.call("cdp", tabId=tab, method="DOM.setFileInputFiles",
                      params={"nodeId": node_id, "files": files})
    if not set_env.get("ok"):
        return {"ok": False, "err": "media_set_files_failed", "detail": set_env.get("error")}
    t0 = time.time()
    last = {}
    while time.time() - t0 < wait_budget:
        last = wb.ev(tab, MEDIA_STATE).get("value") or {}
        if int(last.get("attachedCount") or 0) >= len(files) and not last.get("uploading"):
            return {"ok": True, "count": len(files), "files": [Path(f).name for f in files],
                    "state": last, "ms": round((time.time() - t0) * 1000)}
        time.sleep(0.5)
    return {"ok": False, "err": "media_upload_timeout", "expected": len(files),
            "state": last, "ms": round((time.time() - t0) * 1000)}


def _text_landed(got_len: int, got_flat: int, text: str, expected_flat_len: int) -> bool:
    return bool(
        abs(got_len - len(text)) <= 2
        or abs(got_flat - expected_flat_len) <= 3
    )


def _write_text(tab, text):
    """Clear, fill, verify one copy. Falls back to CDP Input.insertText for background Draft.js tabs."""
    out = {"attempts": []}
    expected_flat_len = len(_flat(text))
    for attempt in range(3):
        wb.ev(tab, CLEAR_BOX)
        cur = wb.ev(tab, BOX).get("value") or {}
        if int(cur.get("flatLen") or cur.get("len") or 0) > 0:
            try:
                wb.keys(tab, "Meta+a Backspace")
                wb.keys(tab, "Control+a Backspace")
            except Exception:  # noqa: BLE001 - best-effort Draft.js clear
                pass
        t1 = time.time()
        selector = (
            '[role="dialog"] [data-testid="tweetTextarea_0"], [role="dialog"] [role="textbox"][contenteditable="true"], [role="dialog"] textarea[aria-multiline="true"], [role="dialog"] textarea[placeholder]'
            if cur.get("inDialog")
            else '[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]'
        )
        try:
            f = wb.fill(tab, selector, text)
        except wb.WBError as e:
            return dict(out, ok=False, err="fill:%s" % e)
        got = wb.ev(tab, BOX).get("value") or {}
        got_len = int(got.get("len") or 0)
        got_flat = int(got.get("flatLen") if got.get("flatLen") is not None else got_len)
        out["attempts"].append({"ms": round((time.time() - t1) * 1000),
                                "method": "fill",
                                "fill": bool(f.get("success")), "len": got_len,
                                "flatLen": got_flat})
        if f.get("success") and _text_landed(got_len, got_flat, text, expected_flat_len):
            return dict(out, ok=True, len=got_len, method="fill")
        if got_flat > expected_flat_len * 1.5:
            continue  # doubled text: clear again and rewrite

        # Background-tab Draft.js often drops wb.fill (len=0); fall back to
        # FOCUS_COMPOSER + trusted CDP Input.insertText (same route as Discord Slate).
        if got_flat == 0 or not _text_landed(got_len, got_flat, text, expected_flat_len):
            t2 = time.time()
            try:
                focused = wb.ev(tab, FOCUS_COMPOSER).get("value") or {}
            except Exception:  # noqa: BLE001
                focused = {}
            if focused.get("ok"):
                try:
                    ins = wb.call("cdp", tabId=tab, method="Input.insertText", params={"text": text})
                except Exception:  # noqa: BLE001
                    ins = {"ok": False}
                got2 = wb.ev(tab, BOX).get("value") or {}
                got2_len = int(got2.get("len") or 0)
                got2_flat = int(got2.get("flatLen") if got2.get("flatLen") is not None else got2_len)
                out["attempts"].append({"ms": round((time.time() - t2) * 1000),
                                        "method": "cdp_insert_text",
                                        "cdp_ok": bool(ins.get("ok")),
                                        "len": got2_len, "flatLen": got2_flat})
                if ins.get("ok") and _text_landed(got2_len, got2_flat, text, expected_flat_len):
                    return dict(out, ok=True, len=got2_len, method="cdp_insert_text")
        # 给页面更多时间响应，特别是网络较慢或风控干预时
        time.sleep(1.0)
    return dict(out, ok=False, err="fill did not land", len=(out["attempts"] or [{}])[-1].get("len"))


def _status_ids(tab):
    """发送前页面已有的 status id；发送后新出现的才是本次动作的候选。"""
    try:
        got = wb.ev(tab, STATUS_IDS).get("value")
    except Exception:  # noqa: BLE001 - a probe must never block a send
        return []
    if not isinstance(got, list):
        return []
    return [str(item) for item in got if str(item).isdigit()]


def _status_after(tab, exclude, prefix, timeout=6.0):
    """Poll for the status id the page itself reports after a send (pure Python over PAGE_SNAPSHOT).

    Best effort only: an empty result means the caller falls back to the profile
    readback, never that the send failed.
    """
    excluded = {str(x) for x in (exclude or []) if str(x)}
    head = _flat(prefix)[:60]
    t0 = time.time()
    while time.time() - t0 < timeout:
        snap = _snapshot(tab)
        here_path = str(snap.get("pathname") or "")
        here = _sid_of("https://x.com" + here_path) if "/status/" in here_path else ""
        if here and here.isdigit() and here not in excluded:
            origin = str(snap.get("origin") or "https://x.com")
            return {"id": here, "url": origin + here_path, "source": "location"}
        toast_href = str(snap.get("toastHref") or "")
        toast_sid = _sid_of("https://x.com" + toast_href) if "/status/" in toast_href else ""
        if toast_sid and toast_sid.isdigit() and toast_sid not in excluded:
            return {"id": toast_sid, "url": str(snap.get("toastFullHref") or ("https://x.com" + toast_href)), "source": "toast"}
        if head:
            for a in snap.get("articles") or []:
                if head not in _flat(a.get("text")):
                    continue
                sid = str(a.get("sid") or "")
                if sid.isdigit() and sid not in excluded:
                    return {"id": sid, "url": str(a.get("fullHref") or ("https://x.com" + str(a.get("href") or ""))), "source": "article"}
        time.sleep(0.35)
    return {"id": "", "url": "", "source": ""}


def _open_reply_pinned(tab, url, dupe_prefix=""):
    """Navigate and open the reply composer using only sanctioned nav + pinned scripts."""
    t0 = time.time()
    sid = _sid_of(url)
    path = _path_of(url)
    log = {}

    try:
        dismissed = wb.ev(tab, DISMISS_STRAY_DIALOG).get("value") or {}
        if dismissed.get("closed"):
            log["stray"] = 1
            time.sleep(0.3)
    except Exception:  # noqa: BLE001
        pass

    snap = _snapshot(tab)
    if snap.get("protectedView") or snap.get("err") == "protected_account":
        return {"ok": False, "err": "protected_account", "path": snap.get("pathname", ""), "log": log}

    has_target = any(
        str(a.get("sid") or "") == sid or sid in [str(x) for x in (a.get("sids") or [])]
        for a in (snap.get("articles") or [])
    ) if sid else False
    if snap.get("pathname") != path or not has_target:
        if not _full_nav(tab, url):
            return {"ok": False, "err": "nav failed", "path": snap.get("pathname", ""), "log": log}

    art = None
    while time.time() - t0 < 12.0:
        snap = _snapshot(tab)
        if snap.get("protectedView"):
            return {"ok": False, "err": "protected_account", "path": snap.get("pathname", ""), "log": log}
        for a in snap.get("articles") or []:
            if sid and (
                str(a.get("sid") or "") == sid
                or sid in [str(x) for x in (a.get("sids") or [])]
                or sid in str(a.get("href") or "")
            ):
                art = a
                break
        if art is not None:
            break
        if time.time() - t0 > 1.5 and snap.get("gone"):
            return {"ok": False, "err": "post gone", "path": snap.get("pathname", ""), "log": log}
        time.sleep(0.25)

    if art is None:
        return {"ok": False, "err": "article not rendered", "path": snap.get("pathname", ""), "log": log}
    log["artMs"] = round((time.time() - t0) * 1000)

    if dupe_prefix:
        key = _flat(dupe_prefix)[:60]
        if key:
            for a in snap.get("articles") or []:
                if key in _flat(a.get("text")):
                    return {"ok": False, "err": "dupe_in_thread", "dupe": key, "log": log}

    clicked = wb.ev(tab, CLICK_REPLY_BTN).get("value") or {}
    if not clicked.get("ok"):
        return {"ok": False, "err": clicked.get("err") or "no reply button", "log": log}
    if clicked.get("clicked"):
        log["clicked"] = 1
    log["boxMs"] = round((time.time() - t0) * 1000)
    log["replyTo"] = str(snap.get("primaryHead") or "")[:120]
    return {"ok": True, "log": log, "pending": bool(clicked.get("pending")), "len": int(clicked.get("len") or 0)}


def reply_native(tab, url, text, dupe_prefix=None, dry=False, media=None):
    """Reply through the real input pipeline using only pinned static scripts + native fill."""
    t0 = time.time()
    media_files = validate_media_paths(media) if media else []
    out = {"kind": "reply", "target": url, "dry": bool(dry), "steps": {}}
    o = _open_reply_pinned(tab, url, dupe_prefix or "")
    out["steps"]["open"] = round((time.time() - t0) * 1000)
    out["open"] = o.get("log", {})
    if not o.get("ok") and str(o.get("err", "")) != "post gone":
        if str(o.get("err", "")).startswith("article not rendered") and _full_nav(tab, url):
            t1 = time.time()
            o = _open_reply_pinned(tab, url, dupe_prefix or "")
            out["steps"]["open_fallback"] = round((time.time() - t1) * 1000)
            out["out"] = o.get("log", {})
        if str(o.get("err", "")).startswith("article not rendered"):
            t1 = time.time()
            try:
                if _reload(tab):
                    o = _open_reply_pinned(tab, url, dupe_prefix or "")
                    out["steps"]["open_reload"] = round((time.time() - t1) * 1000)
                    out["reload_out"] = o.get("log", {})
            except Exception:  # noqa: BLE001 - 重载失败保留第一次的错误
                pass
    if not o.get("ok"):
        out.update({"ok": False, "err": o.get("err")})
        out["ms"] = round((time.time() - t0) * 1000)
        return out

    if o.get("pending"):
        t1 = time.time()
        box = _wait_box(tab)
        out["steps"]["box"] = round((time.time() - t1) * 1000)
        if not box.get("found"):
            t2 = time.time()
            o2 = {}
            if _full_nav(tab, url):
                o2 = _open_reply_pinned(tab, url, dupe_prefix or "")
                out["reopen"] = o2.get("log", {})
                if o2.get("ok"):
                    box = _wait_box(tab) if o2.get("pending") else {"found": True}
            else:
                out["reopen"] = {"nav": False}
            out["steps"]["reopen"] = round((time.time() - t2) * 1000)
            if not box.get("found"):
                out.update({"ok": False, "err": "no composer after reopen",
                            "open": out.get("open"), "reopen_err": o2.get("err")})
                out["ms"] = round((time.time() - t0) * 1000)
                return out

    w = _write_text(tab, text)
    out["steps"]["fill"] = w["attempts"]
    out["len"] = w.get("len", 0)
    if not w.get("ok"):
        out.update({"ok": False, "err": w.get("err"), "got": w})
        out["ms"] = round((time.time() - t0) * 1000)
        return out

    if media_files:
        cur_box = wb.ev(tab, BOX).get("value") or {}
        m = _attach_media(tab, media_files, in_dialog=bool(cur_box.get("inDialog")))
        out["steps"]["media"] = m
        if not m.get("ok"):
            out.update({"ok": False, "err": m.get("err") or "media attach failed",
                        "media": m, "ms": round((time.time() - t0) * 1000)})
            return out

    if dry:
        out.update({"ok": True, "dry": True, "media_count": len(media_files)})
        out["ms"] = round((time.time() - t0) * 1000)
        return out

    t2 = time.time()
    exclude = _status_ids(tab)
    target_sid = _sid_of(url)
    if target_sid and target_sid not in exclude:
        exclude.append(target_sid)
    s = wb.ev(tab, CLICK_SEND).get("value") or {}
    out["steps"]["send"] = round((time.time() - t2) * 1000)
    out["send"] = s
    if not s.get("ok"):
        out.update({"ok": False, "err": s.get("err")})
        out["ms"] = round((time.time() - t0) * 1000)
        return out

    # The composer emptying is the fastest honest signal that the client took
    # the click; the posted status id comes from the profile/thread readback.
    head = _flat(text)[:40]
    t3 = time.time()
    after = {}
    while time.time() - t3 < 10.0:
        snap = _snapshot(tab)
        hit = sum(1 for a in (snap.get("articles") or []) if head and head in _flat(a.get("text")))
        after = {
            "box": bool(snap.get("boxFound")),
            "len": int(snap.get("boxLen") or 0),
            "articles": len(snap.get("articles") or []),
            "hit": hit,
            "toast": str(snap.get("toastText") or "")[:80],
        }
        if (after["box"] and not after["len"]) or not after["box"] or after["hit"] or after["toast"]:
            break
        time.sleep(0.4)
    out["steps"]["cleared"] = round((time.time() - t3) * 1000)
    out["after"] = after
    out["ok"] = bool((after.get("box") and not after.get("len")) or not after.get("box")
                     or after.get("hit") or after.get("toast"))
    if not out["ok"]:
        out["err"] = "composer still holds text"

    t4 = time.time()
    banner = _banner(tab)
    out["steps"]["banner"] = round((time.time() - t4) * 1000)
    if banner.get("hits"):
        out["banner"] = banner
        raise Stop("banner:%s url=%s" % (",".join(banner["hits"]), url))
    out["status"] = (_status_after(tab, exclude, text) if out["ok"]
                     else {"id": "", "url": "", "source": ""})
    out["ms"] = round((time.time() - t0) * 1000)
    return out


def follow_native(tab, handle, dry=False):
    """Follow one X handle via WebBridge managed background tab (pinned scripts only)."""
    t0 = time.time()
    clean = str(handle or "").strip().lstrip("@")
    if not clean:
        return {"kind": "follow", "ok": False, "err": "empty_handle"}
    url = "https://x.com/%s" % clean
    out = {"kind": "follow", "target": "@" + clean, "url": url, "dry": bool(dry)}
    if not _full_nav(tab, url):
        out.update(ok=False, err="nav failed", ms=round((time.time() - t0) * 1000))
        return out
    state = {}
    t1 = time.time()
    while time.time() - t1 < 10.0:
        state = wb.ev(tab, FOLLOW_STATE).get("value") or {}
        if state.get("login"):
            out.update(ok=False, err="login_required", state=state, ms=round((time.time() - t0) * 1000))
            return out
        if state.get("canFollow") or state.get("following"):
            break
        time.sleep(0.35)
    out["stateBefore"] = state
    if state.get("following"):
        out.update(ok=True, already=True, ms=round((time.time() - t0) * 1000))
        return out
    if not state.get("canFollow"):
        out.update(ok=False, err="follow button not found", ms=round((time.time() - t0) * 1000))
        return out
    if dry:
        out.update(ok=True, dry=True, ms=round((time.time() - t0) * 1000))
        return out
    clicked = wb.ev(tab, FOLLOW_CLICK).get("value") or {}
    out["send"] = clicked
    if not clicked.get("ok"):
        out.update(ok=False, err=clicked.get("err") or "follow click failed", ms=round((time.time() - t0) * 1000))
        return out
    t2 = time.time()
    confirmed = False
    while time.time() - t2 < 6.0:
        after = wb.ev(tab, FOLLOW_STATE).get("value") or {}
        if after.get("following"):
            confirmed = True
            out["stateAfter"] = after
            break
        time.sleep(0.35)
    banner = _banner(tab)
    if banner.get("hits"):
        out["banner"] = banner
        raise Stop("banner:%s follow=@%s" % (",".join(banner["hits"]), clean))
    out.update(ok=confirmed, followed=confirmed, ms=round((time.time() - t0) * 1000))
    if not confirmed:
        out["err"] = "follow state not confirmed"
    return out


def like_native(tab, url, dry=False):
    """Like one X post URL via WebBridge managed background tab (pinned scripts only)."""
    t0 = time.time()
    target = str(url or "").strip()
    if not target.startswith(("https://x.com/", "https://twitter.com/")):
        return {"kind": "like", "ok": False, "err": "invalid_tweet_url", "target": target}
    out = {"kind": "like", "target": target, "dry": bool(dry)}
    if not _full_nav(tab, target):
        out.update(ok=False, err="nav failed", ms=round((time.time() - t0) * 1000))
        return out
    state = {}
    t1 = time.time()
    while time.time() - t1 < 10.0:
        state = wb.ev(tab, LIKE_STATE).get("value") or {}
        if state.get("login"):
            out.update(ok=False, err="login_required", state=state, ms=round((time.time() - t0) * 1000))
            return out
        if state.get("canLike") or state.get("liked"):
            break
        time.sleep(0.35)
    out["stateBefore"] = state
    if state.get("liked"):
        out.update(ok=True, already=True, ms=round((time.time() - t0) * 1000))
        return out
    if not state.get("canLike"):
        out.update(ok=False, err="like button not found", ms=round((time.time() - t0) * 1000))
        return out
    if dry:
        out.update(ok=True, dry=True, ms=round((time.time() - t0) * 1000))
        return out
    clicked = wb.ev(tab, LIKE_CLICK).get("value") or {}
    out["send"] = clicked
    if not clicked.get("ok"):
        out.update(ok=False, err=clicked.get("err") or "like click failed", ms=round((time.time() - t0) * 1000))
        return out
    t2 = time.time()
    confirmed = False
    while time.time() - t2 < 6.0:
        after = wb.ev(tab, LIKE_STATE).get("value") or {}
        if after.get("liked"):
            confirmed = True
            out["stateAfter"] = after
            break
        time.sleep(0.35)
    banner = _banner(tab)
    if banner.get("hits"):
        out["banner"] = banner
        raise Stop("banner:%s like=%s" % (",".join(banner["hits"]), target))
    out.update(ok=confirmed, liked=confirmed, ms=round((time.time() - t0) * 1000))
    if not confirmed:
        out["err"] = "like state not confirmed"
    return out


def quote_native(tab, url, text, dry=False, media=None):
    """Quote-tweet (including D+3/D+7 self-quote) via WebBridge managed tab."""
    t0 = time.time()
    target = str(url or "").strip()
    sid = _sid_of(target)
    if not sid:
        return {"kind": "quote", "ok": False, "err": "invalid_tweet_url", "target": target}
    media_files = validate_media_paths(media) if media else []
    out = {"kind": "quote", "target": target, "dry": bool(dry), "steps": {}}

    try:
        wb.ev(tab, DISMISS_STRAY_DIALOG)
    except Exception:  # noqa: BLE001
        pass

    if not _full_nav(tab, target):
        out.update(ok=False, err="nav failed", ms=round((time.time() - t0) * 1000))
        return out

    art_ready = False
    t_art = time.time()
    while time.time() - t_art < 12.0:
        snap = _snapshot(tab)
        if snap.get("protectedView"):
            out.update(ok=False, err="protected_account", ms=round((time.time() - t0) * 1000))
            return out
        if any(str(a.get("sid") or "") == sid or sid in str(a.get("href") or "")
               for a in (snap.get("articles") or [])):
            art_ready = True
            break
        if time.time() - t_art > 1.5 and snap.get("gone"):
            out.update(ok=False, err="post gone", ms=round((time.time() - t0) * 1000))
            return out
        time.sleep(0.25)
    if not art_ready:
        out.update(ok=False, err="article not rendered", ms=round((time.time() - t0) * 1000))
        return out

    rt = wb.ev(tab, CLICK_RETWEET_MENU).get("value") or {}
    out["steps"]["retweet_menu"] = rt
    if not rt.get("ok"):
        out.update(ok=False, err=rt.get("err") or "no retweet button",
                   ms=round((time.time() - t0) * 1000))
        return out

    q_click = {}
    t_q = time.time()
    while time.time() - t_q < 4.0:
        q_click = wb.ev(tab, CLICK_QUOTE_ITEM).get("value") or {}
        if q_click.get("ok"):
            break
        time.sleep(0.2)
    out["steps"]["quote_item"] = q_click
    if not q_click.get("ok"):
        out.update(ok=False, err=q_click.get("err") or "quote item not found",
                   ms=round((time.time() - t0) * 1000))
        return out

    box = _wait_box(tab, timeout=10.0)
    if not box.get("found"):
        out.update(ok=False, err="no composer box", ms=round((time.time() - t0) * 1000))
        return out
    q_state = wb.ev(tab, QUOTE_STATE).get("value") or {}
    out["quote_state"] = q_state

    w = _write_text(tab, text)
    out["steps"]["fill"] = w["attempts"]
    out["len"] = w.get("len", 0)
    if not w.get("ok"):
        out.update(ok=False, err=w.get("err"), got=w, ms=round((time.time() - t0) * 1000))
        return out

    if media_files:
        m = _attach_media(tab, media_files, in_dialog=bool(box.get("inDialog")))
        out["steps"]["media"] = m
        if not m.get("ok"):
            out.update(ok=False, err=m.get("err") or "media attach failed",
                       media=m, ms=round((time.time() - t0) * 1000))
            return out

    if dry:
        wb.ev(tab, CLEAR_COMPOSER_DRY)
        out.update(ok=True, dry=True, media_count=len(media_files),
                   ms=round((time.time() - t0) * 1000))
        return out

    exclude = _status_ids(tab)
    if sid not in exclude:
        exclude.append(sid)
    t2 = time.time()
    sent = wb.ev(tab, CLICK_SEND).get("value") or {}
    out["steps"]["send"] = round((time.time() - t2) * 1000)
    out["send"] = sent
    if not sent.get("ok"):
        out.update(ok=False, err=sent.get("err") or "send click failed",
                   ms=round((time.time() - t0) * 1000))
        return out

    head = _flat(text)[:40]
    t3 = time.time()
    after = {}
    while time.time() - t3 < 10.0:
        snap = _snapshot(tab)
        hit = sum(1 for a in (snap.get("articles") or []) if head and head in _flat(a.get("text")))
        after = {
            "box": bool(snap.get("boxFound")),
            "len": int(snap.get("boxLen") or 0),
            "articles": len(snap.get("articles") or []),
            "hit": hit,
            "toast": str(snap.get("toastText") or "")[:80],
        }
        if (after["box"] and not after["len"]) or not after["box"] or after["hit"] or after["toast"]:
            break
        time.sleep(0.4)
    out["steps"]["cleared"] = round((time.time() - t3) * 1000)
    out["after"] = after
    out["ok"] = bool((after.get("box") and not after.get("len")) or not after.get("box")
                     or after.get("hit") or after.get("toast"))
    if not out["ok"]:
        out["err"] = "composer did not clear after send"
    banner = _banner(tab)
    if banner.get("hits"):
        out["banner"] = banner
        raise Stop("banner:%s quote=%s" % (",".join(banner["hits"]), target))
    out["status"] = (_status_after(tab, exclude, text) if out["ok"]
                     else {"id": "", "url": "", "source": ""})
    out["ms"] = round((time.time() - t0) * 1000)
    return out


# Pin static scripts into Growovo's R2 ReadScriptCatalog / write-grant catalog.
# Read scripts are strictly read-only snapshots; write scripts are static UI
# helpers (zero dynamic string interpolation) and still require an active
# signed owner-attested write grant.
for _pinned_read in (CHECK_BANNER, BOX, STATUS_IDS, PAGE_SNAPSHOT, SCROLL_TIMELINE,
                     FOLLOW_STATE, LIKE_STATE, MEDIA_STATE, QUOTE_STATE):
    wb.register_read_script(_pinned_read)

for _pinned_write in (
    OPEN_COMPOSER,
    STALE_MODAL,
    DISMISS_STRAY_DIALOG,
    CLICK_REPLY_BTN,
    CLEAR_BOX,
    FOCUS_COMPOSER,
    CLICK_SEND,
    RELOAD_PAGE,
    CLEAR_COMPOSER_DRY,
    FOLLOW_CLICK,
    LIKE_CLICK,
    CLICK_RETWEET_MENU,
    CLICK_QUOTE_ITEM,
):
    wb.register_write_script(_pinned_write)
