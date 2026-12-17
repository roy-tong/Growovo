#!/usr/bin/env python3
"""X 互动回读（UNVERIFIED）：读通知页的新关注、回复与点赞。

之前的账本只记「发出去了」，没有记「有没有人回应」，于是把 6+ 关注、
15+ 回复、12+ 点赞显示成 0。本模块只读通知页，把互动写成快照，供
转化分析与案例回填使用；不发送、不点赞、不关注。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.browser_attach import BrowserAttach, background_focus_ctx
from core.bridge import wb
from core.storage import FileLock

from .read_stats import DEFAULT_DATA_DIR, _navigate, _read_until, _skip_result

NOTIFICATIONS_URL = "https://x.com/notifications"

# 从通知卡片抽三类互动；页面语言可能是中文或英文。
_JS_EXTRACT = r"""
(() => {
  const rows = [...document.querySelectorAll('[data-testid="cellInnerDiv"]')]
    .map(el => (el.innerText || '').replace(/\s+/g, ' ').trim())
    .filter(t => t.length > 3);
  const out = {follows: [], replies: [], likes: []};
  for (const t of rows) {
    if (t.includes('关注了你') || /followed you/i.test(t)) out.follows.push(t.slice(0, 80));
    else if (t.includes('喜欢了你的回复') || /liked your reply/i.test(t)) out.likes.push(t.slice(0, 60));
    else if (t.includes('@elliwoodtong')) out.replies.push(t.slice(0, 200));
  }
  return JSON.stringify(out);
})()
"""

_FOLLOW_RE = re.compile(r"^(.{1,60}?)\s*(?:关注了你|followed you)", re.I)
_LIKE_RE = re.compile(r"^(.{1,60}?)\s*(?:喜欢了你的回复|liked your reply)", re.I)


def parse_items(rows: List[str]) -> Dict[str, List[str]]:
    """把通知文本行分类成关注、回复、点赞；纯函数，便于单测。"""
    out: Dict[str, List[str]] = {"follows": [], "replies": [], "likes": []}
    for raw in rows or []:
        text = " ".join(str(raw or "").split())
        if not text:
            continue
        if "关注了你" in text or re.search(r"followed you", text, re.I):
            match = _FOLLOW_RE.match(text)
            if match:
                out["follows"].append(match.group(1).strip())
        elif "喜欢了你的回复" in text or re.search(r"liked your reply", text, re.I):
            match = _LIKE_RE.match(text)
            if match:
                out["likes"].append(match.group(1).strip())
        elif "@elliwoodtong" in text or re.search(r"@[A-Za-z0-9_]{1,15}", text):
            out["replies"].append(text[:200])
    return out


def _handle_from_item(text: str) -> str:
    match = re.search(r"@([A-Za-z0-9_]{1,15})", text)
    return match.group(1).lower() if match else ""


def read(out_dir, *, data_dir=None, scrolls: int = 8, log=print) -> Dict[str, Any]:
    """打开通知页滚动取样，去重后写入快照；并发时直接跳过。"""
    data_root = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    lock = FileLock(data_root / "state" / ("x-notifications-%s.lock" % re.sub(
        r"[^A-Za-z0-9_.-]+", "_", str(wb.SESSION or "default"))))
    if not lock.acquire():
        return _skip_result(
            out, "notifications", status="read_in_progress",
            note="另一次 X 互动回读正在进行；本轮跳过")
    try:
        attach = BrowserAttach()
        tab = attach.ensure_managed_tab(
            data_root, "x", NOTIFICATIONS_URL,
            group_title="OVO X read", prefer_visible=False)
        with background_focus_ctx(attach, tab):
            identity = attach.observe_identity("x", tab)
            handle = str(identity.get("handle") or "")
            extract = _JS_EXTRACT.replace("@elliwoodtong", "@" + handle) if handle else _JS_EXTRACT
            _navigate(tab, NOTIFICATIONS_URL)
            _read_until(attach, tab, ("通知", "Notifications"), timeout_sec=20)
            seen: Dict[str, set] = {"follows": set(), "replies": set(), "likes": set()}
            for index in range(max(1, int(scrolls))):
                payload = wb.js(tab, extract)
                try:
                    parsed = json.loads(payload) if isinstance(payload, str) else (payload or {})
                except ValueError:
                    parsed = {}
                for key in seen:
                    for item in (parsed.get(key) or []):
                        seen[key].add(str(item))
                if index + 1 < scrolls:
                    wb.js(tab, "window.scrollBy(0, 2600); 'ok'")
                    wb.time.sleep(1.0)
        items = {key: sorted(values) for key, values in seen.items()}
        result = {
            "schema": "growovo.x-interactions/1",
            "read_at": datetime.now().isoformat(timespec="seconds"),
            "counts": {key: len(values) for key, values in items.items()},
            "items": items,
            "handles": {
                "replies": sorted({_handle_from_item(t) for t in items["replies"] if _handle_from_item(t)}),
            },
            "verification": "UNVERIFIED：通知页只保留近期卡片，计数是下界",
            "login_status": "webmonitor_observed",
        }
        path = out / ("interactions-%s.json" % datetime.now().strftime("%Y%m%d-%H%M%S"))
        path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        result["saved"] = str(path)
        return result
    except Exception as exc:
        code = str(getattr(exc, "code", "") or "read_error")
        return {
            "schema": "growovo.x-interactions/1",
            "read_at": datetime.now().isoformat(timespec="seconds"),
            "counts": {"follows": 0, "replies": 0, "likes": 0},
            "items": {"follows": [], "replies": [], "likes": []},
            "handles": {"replies": []},
            "verification": "UNVERIFIED：通知页不可读",
            "login_status": code,
            "note": str(exc)[:180],
        }
    finally:
        lock.release()
