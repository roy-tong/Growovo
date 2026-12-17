"""X Articles (long-form) preflight linter, DOM cleanliness gate, and WebBridge publisher.

Motivated by real X Articles publishing sessions (2026-12-15):
- X Premium Articles live at ``https://x.com/compose/articles`` (separate from short tweets).
- Manual multi-step browser editing left stray draft text (``I. Test Headin``) at the end
  of a published article.
- Every publish must pass pre-flight lint, attach verified local cover/inline images via
  task-scoped CDP ``DOM.setFileInputFiles``, write cleanly via ``Input.insertText``, and
  pass a DOM cleanliness + tail-match readback gate BEFORE clicking Publish.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from core.bridge import wb, x_engine

SCHEMA = "growovo.x-article/1"
ARTICLE_COMPOSE_URL = "https://x.com/compose/articles"
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})

#: Patterns that indicate leftover test/placeholder text and must never be published.
FORBIDDEN_ARTIFACT_PATTERNS = (
    ("test_heading", re.compile(r"\b(?:I+\.\s*)?Test\s+Headin(?:g)?\b", re.I)),
    ("placeholder_todo", re.compile(r"\b(?:TODO|TBD|FIXME)\b")),
    ("lorem_ipsum", re.compile(r"\blorem\s+ipsum\b", re.I)),
    ("bracket_placeholder", re.compile(r"\[(?:insert|placeholder|add\s+image|screenshot\s+here)[^\]]*\]", re.I)),
    ("template_token", re.compile(r"\{\{[^}]{1,80}\}\}")),
)

_BROKEN_MD_LINK_RE = re.compile(r"\[[^\]\n]+\]\(https?://[^\s)\n]*$", re.M)
_MD_IMAGE_RE = re.compile(r"^!\[(?P<alt>[^\]]*)\]\((?P<src>[^)]+)\)\s*$")


def _norm_ws(text: str) -> str:
    return " ".join(str(text or "").split()).strip()


def _expected_tail(body: str, max_chars: int = 60) -> str:
    lines = [ln.strip() for ln in str(body or "").splitlines() if ln.strip() and not _MD_IMAGE_RE.match(ln.strip())]
    if not lines:
        return ""
    tail = re.sub(r"[#*`>_]+", "", lines[-1]).strip()
    # Strip markdown links `[label](url)` -> `label` for DOM text comparison.
    tail = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", tail)
    tail = _norm_ws(tail)
    return tail[-max_chars:] if len(tail) > max_chars else tail


def scan_forbidden_artifacts(text: str) -> List[Dict[str, Any]]:
    """Return every forbidden test/placeholder match with code, line, and excerpt."""
    findings: List[Dict[str, Any]] = []
    for line_no, raw in enumerate(str(text or "").splitlines(), start=1):
        for code, pattern in FORBIDDEN_ARTIFACT_PATTERNS:
            match = pattern.search(raw)
            if match:
                findings.append({
                    "code": code,
                    "line": line_no,
                    "match": match.group(0),
                    "excerpt": raw.strip()[:120],
                })
    return findings


def parse_markdown_blocks(body: str) -> List[Dict[str, Any]]:
    """Parse Markdown body into clean ordered blocks for X Articles."""
    blocks: List[Dict[str, Any]] = []
    para_lines: List[str] = []
    in_code = False
    code_lines: List[str] = []

    def _flush_para():
        if para_lines:
            text = "\n".join(para_lines).strip()
            if text:
                blocks.append({"kind": "paragraph", "text": text})
            para_lines.clear()

    for raw in str(body or "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("```"):
            _flush_para()
            if in_code:
                blocks.append({"kind": "code", "text": "\n".join(code_lines)})
                code_lines.clear()
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_lines.append(line)
            continue
        if not stripped:
            _flush_para()
            continue
        img_m = _MD_IMAGE_RE.match(stripped)
        if img_m:
            _flush_para()
            blocks.append({
                "kind": "image",
                "alt": img_m.group("alt").strip(),
                "src": img_m.group("src").strip(),
            })
            continue
        if stripped.startswith("#"):
            _flush_para()
            level = len(stripped) - len(stripped.lstrip("#"))
            text = stripped[level:].strip()
            if text:
                blocks.append({"kind": "heading", "level": min(level, 3), "text": text})
            continue
        if stripped.startswith(("- ", "* ", "• ")):
            _flush_para()
            blocks.append({"kind": "bullet", "text": stripped[2:].strip()})
            continue
        if stripped.startswith("> "):
            _flush_para()
            blocks.append({"kind": "quote", "text": stripped[2:].strip()})
            continue
        para_lines.append(stripped)

    _flush_para()
    if in_code and code_lines:
        blocks.append({"kind": "code", "text": "\n".join(code_lines)})
    return blocks


def lint_article(title: str, body: str, *, cover_image: str = "",
                 inline_images: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Validate an X Article payload before touching the browser."""
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    clean_title = str(title or "").strip()
    clean_body = str(body or "").strip()

    if not clean_title:
        errors.append({"code": "title_empty", "message": "Article title is required"})
    elif len(clean_title) > 200:
        errors.append({"code": "title_too_long",
                       "message": "Article title is %d chars (max 200)" % len(clean_title)})
    elif len(clean_title) > 120:
        warnings.append({"code": "title_long",
                         "message": "Article title is %d chars (>120 may truncate in feed)" % len(clean_title)})

    if not clean_body:
        errors.append({"code": "body_empty", "message": "Article body is required"})
    elif len(clean_body) < 120:
        warnings.append({"code": "body_short",
                         "message": "Article body is only %d chars; consider a standard post instead" % len(clean_body)})

    for item in scan_forbidden_artifacts(clean_title):
        errors.append({"code": "forbidden_title_artifact", "artifact_kind": item["code"],
                       "line": item["line"], "match": item["match"], "excerpt": item["excerpt"]})
    for item in scan_forbidden_artifacts(clean_body):
        errors.append({"code": "forbidden_body_artifact", "artifact_kind": item["code"],
                       "line": item["line"], "match": item["match"], "excerpt": item["excerpt"]})

    if _BROKEN_MD_LINK_RE.search(clean_body):
        errors.append({"code": "broken_markdown_link",
                       "message": "Unclosed Markdown link detected in body"})

    resolved_cover = ""
    if cover_image:
        p = Path(str(cover_image)).expanduser().resolve()
        if not p.is_file():
            errors.append({"code": "cover_missing", "message": "Cover image not found: %s" % cover_image})
        elif p.suffix.lower() not in IMAGE_EXTENSIONS:
            errors.append({"code": "cover_bad_ext",
                           "message": "Unsupported cover image extension %r" % p.suffix.lower()})
        elif p.stat().st_size <= 0:
            errors.append({"code": "cover_empty", "message": "Cover image is empty: %s" % cover_image})
        else:
            resolved_cover = str(p)

    resolved_inline: List[str] = []
    for raw_img in (inline_images or ()):
        text = str(raw_img or "").strip()
        if not text:
            continue
        p = Path(text).expanduser().resolve()
        if not p.is_file():
            errors.append({"code": "inline_image_missing", "message": "Inline image not found: %s" % text})
        elif p.suffix.lower() not in IMAGE_EXTENSIONS:
            errors.append({"code": "inline_image_bad_ext",
                           "message": "Unsupported inline image extension %r" % p.suffix.lower()})
        else:
            resolved_inline.append(str(p))

    blocks = parse_markdown_blocks(clean_body)
    words = len(re.findall(r"\S+", clean_body))
    return {
        "schema": SCHEMA,
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "cover_image": resolved_cover,
        "inline_images": resolved_inline,
        "expected_tail": _expected_tail(clean_body),
        "stats": {
            "title_len": len(clean_title),
            "body_chars": len(clean_body),
            "word_count": words,
            "block_count": len(blocks),
            "heading_count": sum(1 for b in blocks if b["kind"] == "heading"),
            "image_count": (1 if resolved_cover else 0) + len(resolved_inline),
        },
    }


def verify_editor_dom_clean(dom_state: Dict[str, Any], *, expected_title: str,
                            expected_tail: str = "", min_body_chars: int = 0) -> Dict[str, Any]:
    """Pre-publish DOM cleanliness check: reject stray text or truncated renders before Publish."""
    issues: List[Dict[str, Any]] = []
    if not isinstance(dom_state, dict) or not dom_state.get("editorReady"):
        issues.append({"code": "editor_not_ready", "message": "X Articles editor is not mounted"})
        return {"ok": False, "issues": issues}
    if dom_state.get("paywall"):
        issues.append({"code": "premium_required", "message": "Account does not have X Articles access"})
        return {"ok": False, "issues": issues}

    dom_title = _norm_ws(str(dom_state.get("titleText") or ""))
    dom_body = str(dom_state.get("bodyText") or "")
    dom_tail = _norm_ws(str(dom_state.get("bodyTail") or dom_body[-160:]))
    want_title = _norm_ws(expected_title)

    if want_title and want_title.lower() not in dom_title.lower():
        issues.append({"code": "title_mismatch",
                       "expected": want_title[:80], "observed": dom_title[:80]})
    if min_body_chars > 0 and len(_norm_ws(dom_body)) < int(min_body_chars * 0.75):
        issues.append({"code": "body_truncated",
                       "expected_min": int(min_body_chars * 0.75),
                       "observed": len(_norm_ws(dom_body))})

    for hit in scan_forbidden_artifacts(dom_title + "\n" + dom_body):
        issues.append({"code": "dirty_dom_artifact", "artifact_kind": hit["code"],
                       "line": hit["line"], "match": hit["match"], "excerpt": hit["excerpt"]})

    if expected_tail:
        tail_key = _norm_ws(expected_tail)[-36:].lower()
        if tail_key and tail_key not in dom_tail.lower():
            issues.append({"code": "tail_mismatch",
                           "expected_tail": tail_key,
                           "observed_tail": dom_tail[-80:]})

    return {"ok": len(issues) == 0, "issues": issues}


# ---- Pinned static WebBridge scripts (zero dynamic interpolation) ----

ARTICLE_EDITOR_STATE = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const bodyTxt = (document.body && document.body.innerText) || '';
  const paywall = /upgrade to premium|subscribe to premium|get premium|升级到 premium/i.test(bodyTxt.slice(0, 1500));
  const titleEl = Array.from(document.querySelectorAll(
    'textarea[placeholder*="Add a title"], textarea[placeholder*="标题"], [data-testid="articleTitleInput"], h1[contenteditable="true"]'
  )).filter(vis)[0];
  const bodyEl = Array.from(document.querySelectorAll(
    '[data-testid="articleBodyEditor"] [contenteditable="true"], .DraftEditor-editorContainer [contenteditable="true"], div[role="textbox"][contenteditable="true"]'
  )).filter(vis).slice(-1)[0];
  const pubBtn = Array.from(document.querySelectorAll('button')).filter(vis).find(b => {
    const t = (b.innerText || '').trim().toLowerCase();
    return t === 'publish' || t === '发布';
  });
  const titleText = titleEl ? (titleEl.value !== undefined ? titleEl.value : (titleEl.innerText || '')) : '';
  const bodyText = bodyEl ? (bodyEl.innerText || '') : '';
  return {
    pathname: location.pathname,
    href: location.href,
    editorReady: !!(titleEl && bodyEl),
    paywall: paywall && !(titleEl && bodyEl),
    titleText: titleText.slice(0, 240),
    bodyText: bodyText.slice(0, 16000),
    bodyLen: bodyText.length,
    bodyTail: bodyText.slice(-200),
    publishFound: !!pubBtn,
    publishEnabled: !!(pubBtn && !pubBtn.disabled && pubBtn.getAttribute('aria-disabled') !== 'true'),
  };
})()"""

ARTICLE_FOCUS_TITLE = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const el = Array.from(document.querySelectorAll(
    'textarea[placeholder*="Add a title"], textarea[placeholder*="标题"], [data-testid="articleTitleInput"], h1[contenteditable="true"]'
  )).filter(vis)[0];
  if (!el) return {ok: false, err: 'article_title_not_found'};
  el.scrollIntoView({block: 'center'});
  el.click();
  el.focus();
  if (el.select) el.select();
  document.execCommand('selectAll');
  document.execCommand('delete');
  return {ok: true, tag: el.tagName};
})()"""

ARTICLE_FOCUS_BODY = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const el = Array.from(document.querySelectorAll(
    '[data-testid="articleBodyEditor"] [contenteditable="true"], .DraftEditor-editorContainer [contenteditable="true"], div[role="textbox"][contenteditable="true"]'
  )).filter(vis).slice(-1)[0];
  if (!el) return {ok: false, err: 'article_body_not_found'};
  el.scrollIntoView({block: 'center'});
  el.click();
  el.focus();
  const sel = window.getSelection();
  const rg = document.createRange();
  rg.selectNodeContents(el);
  sel.removeAllRanges();
  sel.addRange(rg);
  document.execCommand('delete');
  return {ok: true, len: (el.innerText || '').length};
})()"""

ARTICLE_CLICK_PUBLISH = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const btn = Array.from(document.querySelectorAll('button')).filter(vis).find(b => {
    const t = (b.innerText || '').trim().toLowerCase();
    return t === 'publish' || t === '发布';
  });
  if (!btn) return {ok: false, err: 'article_publish_button_not_found'};
  if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') {
    return {ok: false, err: 'article_publish_button_disabled'};
  }
  btn.click();
  return {ok: true, clickedAt: Date.now()};
})()"""

ARTICLE_CLICK_CONFIRM_PUBLISH = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const dlg = Array.from(document.querySelectorAll('[role="dialog"]')).filter(vis).slice(-1)[0];
  if (!dlg) return {ok: false, err: 'confirm_dialog_not_open'};
  const btn = Array.from(dlg.querySelectorAll('button')).filter(vis).find(b => {
    const t = (b.innerText || '').trim().toLowerCase();
    return t === 'publish' || t === '发布' || t === 'confirm' || t === '确认';
  });
  if (!btn) return {ok: false, err: 'confirm_publish_button_not_found'};
  btn.click();
  return {ok: true, clickedAt: Date.now()};
})()"""

ARTICLE_PUBLISHED_STATE = r"""(() => {
  const href = location.href || '';
  const m = location.pathname.match(/\/status\/(\d+)/);
  const aLink = document.querySelector('a[href*="/status/"]');
  const am = aLink ? String(aLink.getAttribute('href') || '').match(/\/status\/(\d+)/) : null;
  const toast = document.querySelector('[data-testid="toast"]');
  return {
    pathname: location.pathname,
    href: href,
    statusId: m ? m[1] : (am ? am[1] : ''),
    statusUrl: m ? href : (aLink ? aLink.href : ''),
    toast: toast ? (toast.innerText || '').slice(0, 120) : '',
  };
})()"""


def _render_plain_body(body: str) -> str:
    """Convert Markdown blocks to clean newline-separated text without raw Markdown noise."""
    blocks = parse_markdown_blocks(body)
    parts: List[str] = []
    for blk in blocks:
        kind = blk["kind"]
        if kind == "image":
            continue
        text = str(blk.get("text") or "").strip()
        if not text:
            continue
        if kind == "bullet":
            parts.append("• " + text)
        elif kind == "quote":
            parts.append("“" + text + "”")
        else:
            parts.append(text)
    return "\n\n".join(parts)


def publish_article_native(tab, title: str, body: str, *, cover_image: str = "",
                           inline_images: Optional[Sequence[str]] = None,
                           dry: bool = False) -> Dict[str, Any]:
    """Compose, lint, verify DOM cleanliness, and publish an X Article via WebBridge."""
    t0 = time.time()
    lint = lint_article(title, body, cover_image=cover_image, inline_images=inline_images)
    out: Dict[str, Any] = {
        "kind": "article",
        "dry": bool(dry),
        "lint": lint,
        "steps": {},
    }
    if not lint["ok"]:
        out.update(ok=False, err="article_lint_failed", ms=round((time.time() - t0) * 1000))
        return out

    if not x_engine._full_nav(tab, ARTICLE_COMPOSE_URL):
        out.update(ok=False, err="nav failed", ms=round((time.time() - t0) * 1000))
        return out

    state: Dict[str, Any] = {}
    t_wait = time.time()
    while time.time() - t_wait < 12.0:
        state = wb.ev(tab, ARTICLE_EDITOR_STATE).get("value") or {}
        if state.get("editorReady") or state.get("paywall"):
            break
        time.sleep(0.35)
    out["steps"]["editor_open"] = {"editorReady": bool(state.get("editorReady")),
                                   "paywall": bool(state.get("paywall"))}
    if state.get("paywall") or not state.get("editorReady"):
        out.update(ok=False,
                   err="article_premium_required" if state.get("paywall") else "article_editor_unavailable",
                   ms=round((time.time() - t0) * 1000))
        return out

    if lint.get("cover_image"):
        cover_res = x_engine._attach_media(tab, [lint["cover_image"]], in_dialog=False, timeout=20.0)
        out["steps"]["cover"] = cover_res
        if not cover_res.get("ok"):
            out.update(ok=False, err=cover_res.get("err") or "cover_upload_failed",
                       ms=round((time.time() - t0) * 1000))
            return out

    ft = wb.ev(tab, ARTICLE_FOCUS_TITLE).get("value") or {}
    if not ft.get("ok"):
        out.update(ok=False, err=ft.get("err") or "article_title_not_found",
                   ms=round((time.time() - t0) * 1000))
        return out
    t_ins = wb.call("cdp", tabId=tab, method="Input.insertText", params={"text": str(title).strip()})
    if not t_ins.get("ok"):
        out.update(ok=False, err="article_title_insert_failed", ms=round((time.time() - t0) * 1000))
        return out

    fb = wb.ev(tab, ARTICLE_FOCUS_BODY).get("value") or {}
    if not fb.get("ok"):
        out.update(ok=False, err=fb.get("err") or "article_body_not_found",
                   ms=round((time.time() - t0) * 1000))
        return out
    plain_body = _render_plain_body(body)
    b_ins = wb.call("cdp", tabId=tab, method="Input.insertText", params={"text": plain_body})
    if not b_ins.get("ok"):
        out.update(ok=False, err="article_body_insert_failed", ms=round((time.time() - t0) * 1000))
        return out

    # Mandatory pre-publish DOM cleanliness gate: refuses to publish if any
    # stray draft/test artifact or truncation appears in the rendered editor.
    dom_after = wb.ev(tab, ARTICLE_EDITOR_STATE).get("value") or {}
    clean = verify_editor_dom_clean(
        dom_after,
        expected_title=str(title).strip(),
        expected_tail=str(lint.get("expected_tail") or ""),
        min_body_chars=len(plain_body),
    )
    out["steps"]["dom_clean_check"] = clean
    if not clean["ok"]:
        out.update(ok=False, err="article_dom_dirty", ms=round((time.time() - t0) * 1000))
        return out

    if dry:
        out.update(ok=True, dry=True, draft_ready=True, ms=round((time.time() - t0) * 1000))
        return out

    pub = wb.ev(tab, ARTICLE_CLICK_PUBLISH).get("value") or {}
    out["send"] = pub
    if not pub.get("ok"):
        out.update(ok=False, err=pub.get("err") or "article_publish_click_failed",
                   ms=round((time.time() - t0) * 1000))
        return out
    time.sleep(0.5)
    confirm = wb.ev(tab, ARTICLE_CLICK_CONFIRM_PUBLISH).get("value") or {}
    if confirm.get("ok"):
        out["confirm"] = confirm

    status = {"id": "", "url": "", "source": ""}
    t_pub = time.time()
    while time.time() - t_pub < 12.0:
        ps = wb.ev(tab, ARTICLE_PUBLISHED_STATE).get("value") or {}
        sid = str(ps.get("statusId") or "")
        if sid.isdigit():
            status = {"id": sid, "url": str(ps.get("statusUrl") or ""), "source": "article_publish"}
            break
        time.sleep(0.5)

    banner = x_engine._banner(tab)
    if banner.get("hits"):
        out["banner"] = banner
        raise x_engine.Stop("banner:%s article" % ",".join(banner["hits"]))
    out.update(ok=bool(status["id"]), status=status, ms=round((time.time() - t0) * 1000))
    if not out["ok"]:
        out["err"] = "article_publish_status_unconfirmed"
    return out


for _r in (ARTICLE_EDITOR_STATE, ARTICLE_PUBLISHED_STATE):
    wb.register_read_script(_r)
for _w in (ARTICLE_FOCUS_TITLE, ARTICLE_FOCUS_BODY, ARTICLE_CLICK_PUBLISH, ARTICLE_CLICK_CONFIRM_PUBLISH):
    wb.register_write_script(_w)
