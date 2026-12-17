#!/usr/bin/env python3
"""X 读数原语（UNVERIFIED）：通过 WebMonitor 受管页读取粉丝数与昨日曝光。

解析函数与浏览器操作分离，首周仍需人工对数。只读，不发送、不点赞、不关注。
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

from core.browser_attach import BrowserAttach, background_focus_ctx
from core.bridge import wb
from core.protected_content import is_protected_text, is_target_suppressed, mark_protected
from core.storage import FileLock

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"

FOLLOWERS_RES = [
    re.compile(r"([\d][\d,]*(?:\.\d+)?)\s*(K|M)?\s*Followers\b", re.I),
    re.compile(r"([\d][\d,]*(?:\.\d+)?)\s*(万|K|M)?\s*(?:位)?关注者", re.I),
    re.compile(r"([\d][\d,]*(?:\.\d+)?)\s*(万|K|M)?\s*(?:位)?粉丝", re.I),
]
IMPRESSIONS_RES = [
    re.compile(r"Impressions[^\d]{0,60}([\d][\d,]*(?:\.\d+)?)\s*(K|M)?", re.I | re.S),
    re.compile(r"曝光量[^\d]{0,60}([\d][\d,]*(?:\.\d+)?)\s*(万|K|M)?", re.I),
]
MULTIPLIERS = {"K": 1_000, "M": 1_000_000, "万": 10_000}


def _to_int(num: str, suffix: Optional[str]) -> Optional[int]:
    try:
        value = float(num.replace(",", ""))
    except ValueError:
        return None
    if suffix:
        value = value * MULTIPLIERS.get(suffix.upper() if suffix.isascii() else suffix, 1)
    return int(round(value))


def parse_followers(text: str) -> Optional[int]:
    for pattern in FOLLOWERS_RES:
        match = pattern.search(text or "")
        if match:
            return _to_int(match.group(1), match.group(2))
    return None


def parse_impressions(text: str) -> Optional[int]:
    for pattern in IMPRESSIONS_RES:
        match = pattern.search(text or "")
        if match:
            return _to_int(match.group(1), match.group(2))
    return None


def _navigate(tab, url):
    try:
        return wb.nav(tab, url)
    except Exception as exc:
        if "beforeunload" not in str(exc).lower():
            raise
        wb.accept_dialog(tab)
        wb.time.sleep(0.5)
        return wb.nav(tab, url)


def _read_until(attach, tab, markers, timeout_sec=20):
    deadline = time.monotonic() + timeout_sec
    text = ""
    shared = wb._runtime_browser()
    while True:
        text = attach.read_page(tab, max_chars=12000)
        lowered = text.lower()
        if shared is not None:
            if shared.detect_botwall(text, extra_patterns=("verify your identity", "unusual activity")):
                raise RuntimeError("platform_challenge")
        elif any(word in lowered for word in ("captcha", "verify your identity", "unusual activity")):
            raise RuntimeError("platform_challenge")
        if is_protected_text(text):
            return text
        if any(str(marker).lower() in lowered for marker in markers):
            return text
        if time.monotonic() >= deadline:
            return text
        wb.time.sleep(0.5)


def _protected_result(out: Path, handle: str, *, note: str,
                      shots=None) -> Dict[str, Any]:
    result = {
        "schema": "growovo.x-stats/1", "handle": handle,
        "read_at": datetime.now().isoformat(timespec="seconds"),
        "followers": None, "impressions_yesterday": None,
        "impressions_note": note,
        "impressions_window": (date.today() - timedelta(days=1)).isoformat(),
        "screenshots": list(shots or []), "verification": "UNVERIFIED：受保护账号不读取",
        "login_status": "protected_account",
    }
    path = out / ("stats-protected-%s.json" % handle)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    result["saved"] = str(path)
    return result


def _skip_result(out: Path, handle: str, *, status: str, note: str) -> Dict[str, Any]:
    """并发跳过：只写一份可覆盖的跳过记录，不打开浏览器。"""
    result = {
        "schema": "growovo.x-stats/1", "handle": handle,
        "read_at": datetime.now().isoformat(timespec="seconds"),
        "followers": None, "impressions_yesterday": None,
        "impressions_note": note,
        "impressions_window": (date.today() - timedelta(days=1)).isoformat(),
        "screenshots": [], "verification": "UNVERIFIED：本轮未读取",
        "login_status": status,
    }
    path = out / ("stats-skipped-%s.json" % handle)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    result["saved"] = str(path)
    return result


def _cached_snapshot(out: Path, handle: str, max_age_sec: int) -> Optional[Dict[str, Any]]:
    """该 handle 最近一份成功快照；超过 max_age_sec 或没有就返回 None。

    读数会驱动用户的受管标签页导航；短时间重复调用（重试循环、多个 agent）
    直接复用上一份快照，不再重复打开页面。
    """
    if max_age_sec <= 0:
        return None
    best: Optional[tuple] = None
    for path in out.glob("stats-*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if str(payload.get("handle") or "").casefold() != handle.casefold():
            continue
        if payload.get("login_status") != "webmonitor_observed":
            continue
        if best is None or str(payload.get("read_at") or "") > str(best[1].get("read_at") or ""):
            best = (path, payload)
    if best is None:
        return None
    path, payload = best
    try:
        read_at = datetime.fromisoformat(str(payload.get("read_at")))
    except ValueError:
        return None
    age = (datetime.now().astimezone() - read_at.astimezone()).total_seconds()
    if age > max_age_sec or age < -300:
        return None
    cached = dict(payload)
    cached["cached"] = True
    cached["cache_age_sec"] = int(age)
    cached["saved"] = str(path)
    return cached


def read(handle: str, out_dir, *, cdp_url: Optional[str] = None,
         log=print, data_dir=None, max_age_sec: int = 180) -> Dict[str, Any]:
    handle = handle.lstrip("@").strip()
    if not handle:
        raise ValueError("需要提供 handle（如 --handle verovo）")
    # 抑制状态属于工作区数据根（data/state/protected-accounts.json），不是读数
    # 快照目录；调用方不传 data_dir 时用仓库 data 根，不能退化成 out_dir。
    data_root = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if is_target_suppressed(data_root, handle):
        return _protected_result(out, handle, note="protected_account：已永久跳过，不再访问")
    cached = _cached_snapshot(out, handle, max_age_sec)
    if cached:
        return cached
    # 同一会话只有一个受管标签页：并发读数各导航一次，用户的页面就会在个人页
    # 和分析页之间来回跳。读数是只读快照，抢不到锁直接跳过，下一轮再读。
    lock = FileLock(data_root / "state" / ("x-read-%s.lock" % re.sub(
        r"[^A-Za-z0-9_.-]+", "_", str(wb.SESSION or "default"))))
    if not lock.acquire():
        return _skip_result(
            out, handle, status="read_in_progress",
            note="另一次 X 读数正在进行；本轮跳过，避免抢同一个受管标签页")
    try:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        profile = f"https://x.com/{handle}"
        followers = None
        impressions = None
        analytics_note = ""
        shots = []
        login_status = "webmonitor_observed"
        try:
            attach = BrowserAttach()
            tab = attach.ensure_managed_tab(
                data_root, "x", profile,
                group_title="OVO engagement cycle", prefer_visible=False)
            with background_focus_ctx(attach, tab):
                attach.observe_identity("x", tab)
                _navigate(tab, profile)
                body = _read_until(attach, tab, ("关注者", "Followers", "粉丝"))
                if is_protected_text(body):
                    try:
                        mark_protected(data_root, handle,
                                       evidence="x.com/%s 个人页显示受保护文案" % handle)
                    except Exception as exc:  # noqa: BLE001 抑制写入失败不改变停止访问的决定
                        log(f"受保护账号写入抑制失败：{exc}", "WARN")
                    shot = out / f"stats-{stamp}-profile.png"
                    try:
                        attach.screenshot(tab, str(shot))
                        shots.append(str(shot))
                    except Exception as exc:
                        log(f"截图失败：{exc}", "WARN")
                    return _protected_result(
                        out, handle,
                        note="protected_account：个人页显示受保护文案，已写入永久抑制并停止读数",
                        shots=shots)
                followers = parse_followers(body)
                shot = out / f"stats-{stamp}-profile.png"
                try:
                    attach.screenshot(tab, str(shot))
                    shots.append(str(shot))
                except Exception as exc:
                    log(f"截图失败：{exc}", "WARN")
                if isinstance(followers, int) and followers < 50:
                    # 平台对未达 50 关注者的账号不提供曝光明细；再导航分析页只会让
                    # 用户看到个人页和分析页来回跳，所以这里直接收尾。
                    analytics_note = "账号未达 50 关注者，平台不提供曝光明细"
                else:
                    _navigate(tab, "https://x.com/i/account_analytics")
                    body = _read_until(
                        attach, tab,
                        ("Impressions", "曝光量", "50 followers", "50 位粉丝", "50 个关注者"))
                    impressions = parse_impressions(body)
                    if impressions is None and ("50 followers" in body or "50 位粉丝" in body
                                                or "50 个关注者" in body):
                        analytics_note = "账号未达 50 关注者，平台不提供曝光明细"
                    shot = out / f"stats-{stamp}-analytics.png"
                    try:
                        attach.screenshot(tab, str(shot))
                        shots.append(str(shot))
                    except Exception as exc:
                        log(f"截图失败：{exc}", "WARN")
        except Exception as exc:
            code = str(getattr(exc, "code", "") or "read_error")
            login_status = code
            analytics_note = f"WebMonitor 受管页不可用（{code}）：{str(exc)[:180]}"
        result = {
            "schema": "growovo.x-stats/1",
            "handle": handle,
            "read_at": datetime.now().isoformat(timespec="seconds"),
            "followers": followers,
            "impressions_yesterday": impressions,
            "impressions_note": analytics_note,
            "impressions_window": (date.today() - timedelta(days=1)).isoformat(),
            "screenshots": shots,
            "verification": "UNVERIFIED：选择器按公开 UI 编写，首周请人工对数",
            "login_status": login_status,
        }
        path = out / f"stats-{stamp}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        result["saved"] = str(path)
        return result
    finally:
        lock.release()


def record(data_dir, stats: Dict[str, Any], *, campaign: str = "") -> Dict[str, int]:
    from core.attribution import OutcomeLedger
    ol = OutcomeLedger(Path(data_dir))
    written: Dict[str, int] = {}
    source = str(stats.get("saved") or "x-read-stats")
    if isinstance(stats.get("followers"), int):
        ol.add_count(metric="x_followers", value=stats["followers"],
                     window=str(stats.get("read_at") or "")[:10],
                     source_ref=source, approximated=True, campaign=campaign)
        written["x_followers"] = stats["followers"]
    if isinstance(stats.get("impressions_yesterday"), int):
        ol.add_count(metric="x_impressions", value=stats["impressions_yesterday"],
                     window=str(stats.get("impressions_window") or "")[:10],
                     source_ref=source, approximated=True, campaign=campaign)
        written["x_impressions"] = stats["impressions_yesterday"]
    return written
