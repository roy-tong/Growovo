#!/usr/bin/env python3
"""Production own-post metric I/O, learning event log, and eval snapshot export.

Keeps Growovo's production runtime responsible only for reading own-post
metrics, persisting learning artifacts/events, and exporting pure-dict
snapshots to the evaluation layer — zero dependency on ``ovo_eval``.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

NUM_RE = re.compile(r"([\d][\d,]*(?:\.\d+)?)\s*(万|K|M)?")
VIEW_RE = re.compile(
    r"([\d][\d,]*(?:\.\d+)?)\s*(万|K|M)?\s*(?:次)?(?:查看|views?)", re.I
)
MIN_SAMPLE = 3


class LearningError(RuntimeError):
    pass


def _number(text: str) -> Optional[int]:
    match = NUM_RE.search(str(text or ""))
    if not match:
        return None
    try:
        value = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    suffix = (match.group(2) or "").upper()
    value *= {"K": 1_000, "M": 1_000_000, "万": 10_000}.get(suffix, 1)
    return int(value)


def parse_post_metrics(labels: Sequence[str], body: str = "") -> Dict[str, Any]:
    """从帖子页的 aria-label 与正文里取指标；取不到写 None，不猜 0。"""
    out: Dict[str, Any] = {
        "views": None,
        "likes": None,
        "replies": None,
        "reposts": None,
    }
    view_match = VIEW_RE.search(str(body or ""))
    if view_match:
        out["views"] = _number(view_match.group(0))
    for label in labels or []:
        text = str(label or "")
        low = text.lower()
        value = _number(text)
        if value is None:
            continue
        if "、" in text or ("replies" in low and "likes" in low):
            continue
        if "查看" in text or "观看" in text or "view" in low:
            out["views"] = value
        elif "回复" in text or "repl" in low:
            out["replies"] = value
        elif "转帖" in text or "repost" in low or "retweet" in low:
            out["reposts"] = value
        elif "喜欢" in text or "like" in low:
            out["likes"] = value
    return out


def read_post_metrics(
    url: str,
    *,
    cdp_url: Optional[str] = None,
    data_dir: Optional[Path] = None,
    log=print,
    evidence_dir=None,
) -> Dict[str, Any]:
    """打开自己的帖子页读公开指标。只读；失败返回 note。"""
    from core import x_read_bridge
    from core.protected_content import handle_for_target, is_target_suppressed

    data_root = data_dir or Path("data")
    handle = handle_for_target(url)
    if handle and is_target_suppressed(data_root, handle):
        return {
            "url": url,
            "note": "protected_account：已永久跳过，不再访问",
            "skipped": "protected_account",
        }
    if x_read_bridge.legacy_enabled():
        return _read_post_metrics_cdp(
            url, cdp_url=cdp_url, log=log, evidence_dir=evidence_dir
        )
    attach, tab = x_read_bridge.open_x(data_root, url)
    x_read_bridge.navigate(tab, url)
    x_read_bridge.assert_ready(attach, tab)
    rows = x_read_bridge.read_articles(attach, tab)
    status_id = str(url).rstrip("/").split("/")[-1].split("?")[0]
    for row in rows:
        if status_id in str(row.get("url") or ""):
            body = str(row.get("text") or "")
            raw_labels = row.get("labels")
            labels = (
                raw_labels if isinstance(raw_labels, list) else body.splitlines()
            )
            metrics = parse_post_metrics(labels, body)
            return {
                **metrics,
                "url": url,
                "read_at": datetime.now().isoformat(timespec="seconds"),
                "evidence": {"text": body},
            }
    return {"url": url, "note": "未找到自己的目标帖子，未读取整页指标"}


def _read_post_metrics_cdp(
    url: str, *, cdp_url: Optional[str], log, evidence_dir
) -> Dict[str, Any]:
    from core import cdp
    from core.grow_targets import _wait_for_timeline

    browser, page = cdp.connect(cdp_url)
    cdp.assert_x_ready(page)
    try:
        if not cdp.safe_goto(page, url, log=log):
            return {"url": url, "note": "页面打不开"}
        _wait_for_timeline(page, 3500)
        try:
            page.wait_for_timeout(500)
        except Exception:  # noqa: BLE001
            pass
        status_id = str(url).rstrip("/").split("/")[-1].split("?")[0]
        article = None
        for candidate in page.locator('article[data-testid="tweet"]').all():
            links = candidate.locator("a:has(time)").evaluate_all(
                "els => els.map(e => e.getAttribute('href') || '')"
            )
            if any(
                re.search(r"/status/" + re.escape(status_id) + r"(?:[/?]|$)", link)
                for link in links
            ):
                article = candidate
                break
        if article is None:
            return {"url": url, "note": "未找到自己的目标帖子，未读取整页指标"}
        body = article.inner_text()
        try:
            labels = article.locator("[aria-label]").evaluate_all(
                "els => els.map(e => e.getAttribute('aria-label') || '')"
            )
        except Exception:  # noqa: BLE001
            labels = []
        metrics = parse_post_metrics(labels, body)
        metrics.update(
            {"url": url, "read_at": datetime.now().isoformat(timespec="seconds")}
        )
        if evidence_dir is not None:
            directory = Path(evidence_dir)
            directory.mkdir(parents=True, exist_ok=True)
            shot = directory / f"{date.today().isoformat()}-{status_id}.png"
            article.screenshot(path=str(shot))
            metrics["source_ref"] = str(shot)
        return metrics
    finally:
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass


def match_own_article(
    articles: List[Dict[str, Any]], *, handle: str, body: str
) -> Optional[str]:
    """从页面文章列表里找作者是自己、正文前缀匹配的那条，返回其 URL。纯函数。"""
    want_handle = str(handle or "").lstrip("@").lower()
    prefix = " ".join(str(body or "").split())[:40].lower()
    if not want_handle or not prefix:
        return None
    for row in articles:
        if str(row.get("handle") or "").lstrip("@").lower() != want_handle:
            continue
        text = " ".join(str(row.get("text") or "").split()).lower()
        if text.startswith(prefix) or prefix in text:
            return str(row.get("url") or "")
    return None


def resolve_post_url(
    target_url: str,
    body: str,
    handle: str,
    *,
    cdp_url: Optional[str] = None,
    data_dir: Optional[Path] = None,
    log=print,
) -> Optional[str]:
    """回复发出后，回目标帖找自己那条回复的 URL；找不到返回 None（不猜）。"""
    from core import x_read_bridge

    if x_read_bridge.legacy_enabled():
        return _resolve_post_url_cdp(
            target_url, body, handle, cdp_url=cdp_url, log=log
        )
    attach, tab = x_read_bridge.open_x(data_dir or Path("data"), target_url)
    x_read_bridge.navigate(tab, target_url)
    x_read_bridge.assert_ready(attach, tab)
    rows = x_read_bridge.read_articles(attach, tab)
    articles = [
        {"handle": row.get("author"), "text": row.get("text"), "url": row.get("url")}
        for row in rows
    ]
    return match_own_article(articles, handle=handle, body=body)


def _resolve_post_url_cdp(
    target_url: str, body: str, handle: str, *, cdp_url: Optional[str], log
) -> Optional[str]:
    from core import cdp
    from core.grow_targets import _extract_article, _wait_for_timeline

    browser, page = cdp.connect(cdp_url)
    cdp.assert_x_ready(page)
    try:
        if not cdp.safe_goto(page, target_url, log=log):
            return None
        _wait_for_timeline(page, 4000)
        try:
            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(1500)
        except Exception:  # noqa: BLE001
            pass
        articles = []
        for loc in page.locator('article[data-testid="tweet"]').all()[:40]:
            row = _extract_article(loc)
            if row:
                articles.append(row)
        return match_own_article(articles, handle=handle, body=body)
    finally:
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass


def _metrics_path(data_dir: Path, run_id: str) -> Path:
    return Path(data_dir) / "grow" / run_id / "post_metrics.jsonl"


def _events_path(data_dir: Path, run_id: str) -> Path:
    return Path(data_dir) / "grow" / run_id / "learning_events.jsonl"


def _index_key(target: Any) -> str:
    return str(target or "").removeprefix("tweet:").strip()


def load_metrics(data_dir, run_id: str) -> List[Dict[str, Any]]:
    path = _metrics_path(Path(data_dir), run_id)
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def append_metrics(data_dir, run_id: str, rows: Iterable[Dict[str, Any]]) -> int:
    path = _metrics_path(Path(data_dir), run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            count += 1
    return count


def collect(
    data_dir,
    run_id: str,
    *,
    rows: Sequence[Dict[str, Any]] = (),
    limit: int = 20,
    sleep_seconds: float = 2.0,
    reader=None,
    on: Optional[str] = None,
    log=print,
) -> Dict[str, Any]:
    """每日刷新已发布帖子的指标；同日成功读数去重，失败可以重试。"""
    data_dir = Path(data_dir)
    on = on or date.today().isoformat()
    existing = {
        _index_key(row.get("target") or row.get("url"))
        for row in load_metrics(data_dir, run_id)
        if str(row.get("observed_on") or row.get("read_at") or "")[:10] == on
        and isinstance(row.get("views"), int)
        and not isinstance(row.get("views"), bool)
        and row["views"] >= 0
    }
    seen = set(existing)
    pending = []
    for row in rows:
        target = _index_key(row.get("target") or row.get("url"))
        fetch_url = _index_key(row.get("published_url") or row.get("url") or target)
        if not target or not fetch_url or target in seen:
            continue
        seen.add(target)
        pending.append((target, fetch_url))
        if len(pending) >= max(1, int(limit)):
            break
    fetched = []
    for target, fetch_url in pending:
        try:
            metrics = (
                reader(fetch_url)
                if reader is not None
                else read_post_metrics(
                    fetch_url,
                    data_dir=data_dir,
                    log=log,
                    evidence_dir=Path(data_dir) / "grow" / run_id / "evidence",
                )
            ) or {}
            metrics = dict(metrics)
        except Exception as exc:  # noqa: BLE001
            metrics = {"note": f"读取失败：{type(exc).__name__}: {exc}"[:300]}
        metrics["observed_on"] = on
        metrics.setdefault("url", fetch_url)
        metrics["target"] = target
        fetched.append(metrics)
        if reader is None and sleep_seconds:
            time.sleep(max(0.0, float(sleep_seconds)))
        log(
            f"[learn] {fetch_url} → views={metrics.get('views')} "
            f"likes={metrics.get('likes')} replies={metrics.get('replies')}"
        )
    written = append_metrics(data_dir, run_id, fetched) if fetched else 0
    return {"pending": len(pending), "written": written, "items": fetched}


def latest_metrics(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """一条帖子只算一个样本；保留最近一次有效快照，失败不覆盖有效读数。"""
    latest: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        key = _index_key(row.get("target") or row.get("url"))
        views = row.get("views")
        if (
            not key
            or not isinstance(views, int)
            or isinstance(views, bool)
            or views < 0
        ):
            continue
        stamp = str(row.get("observed_on") or row.get("read_at") or "")
        previous = latest.get(key)
        if previous is None or stamp >= str(
            previous.get("observed_on") or previous.get("read_at") or ""
        ):
            latest[key] = row
    return list(latest.values())


def write_learning(
    data_dir, run_id: str, payload: Dict[str, Any], *, on: Optional[str] = None
) -> Path:
    directory = Path(data_dir) / "grow" / run_id / "learning"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{on or date.today().isoformat()}.json"
    text = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
    path.write_text(text, encoding="utf-8")
    (directory / "latest.json").write_text(text, encoding="utf-8")
    return path


def latest_proposal(data_dir, run_id: str) -> Dict[str, Any]:
    path = Path(data_dir) / "grow" / run_id / "learning" / "latest.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def emit_learning_event(
    data_dir,
    run_id: str,
    event_type: str,
    payload: Dict[str, Any],
    *,
    on: Optional[str] = None,
) -> Dict[str, Any]:
    """Append a lightweight structured production learning event."""
    record = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "on": on or date.today().isoformat(),
        "run_id": str(run_id or ""),
        "event_type": str(event_type or ""),
        "payload": dict(payload or {}),
    }
    path = _events_path(Path(data_dir), str(run_id))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def load_learning_events(data_dir, run_id: str) -> List[Dict[str, Any]]:
    path = _events_path(Path(data_dir), str(run_id))
    if not path.is_file():
        return []
    events: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            doc = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(doc, dict):
            events.append(doc)
    return events


def _business_summary(data_dir, run_id: str) -> Dict[str, Any]:
    """G-07: 业务读数与 L3 同口径（被撤销资格的事件不计入，原事件可审计）。"""
    try:
        from core import outcome_layers

        summary = outcome_layers.layer_summary(data_dir, run_id=run_id)
        return {
            "source": "outcome_layers(L3, qualified)",
            "signup": int(summary["L3"].get("signup") or 0),
            "activation": int(summary["L3"].get("activation") or 0),
            "paid": int(summary["L3"].get("paid") or 0),
            "note": (
                "学习样本之外的业务读数与 L3 同口径：被撤销资格的事件"
                "不计入，原事件仍可审计"
            ),
        }
    except Exception:  # noqa: BLE001 读不到三层账本时不伪造业务数
        return {
            "source": "unavailable",
            "paid": None,
            "note": "三层账本读不到：不猜业务数",
        }


def snapshot_for_eval(
    data_dir, run_id: str, run_data: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Extract a pure-dict snapshot so offline eval never imports Growovo."""
    metrics = latest_metrics(load_metrics(data_dir, run_id))
    raw_index = (run_data or {}).get("content_index") or {}
    content_index = {
        _index_key(k): dict(v)
        for k, v in raw_index.items()
        if isinstance(v, dict)
    }
    return {
        "run_id": str(run_id or ""),
        "metric_rows": metrics,
        "content_index": content_index,
        "business_summary": _business_summary(data_dir, run_id),
    }
