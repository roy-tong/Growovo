"""Awesome-directory PR compliance preflight and open-PR tracker.

Grounded in real GitHub Awesome-list outreach (2026-12-14/15):
- Some high-star directories (e.g. ``hesreallyhim/awesome-claude-code``) explicitly
  ban PRs and ``gh`` CLI submissions in ``CONTRIBUTING.md`` and require a human
  web Issue form; violating this risks account rate-limiting or blocks.
- Some directories (e.g. ``krzemienski/awesome-video``) generate ``README.md``
  from ``contents.json`` rather than accepting direct README edits.
- Some directories (e.g. ``punkpeye/awesome-mcp-servers``) enforce external
  registry checks (Glama submission + Dockerfile) via PR bot comments.

This module is strictly read-only: it never opens PRs or posts comments. It
gives Growovo deterministic preflight verdicts and open-PR maintenance triage.
"""
from __future__ import annotations

import base64
import json
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA = "growovo.awesome-pr-check/1"

_NO_PR_PATTERNS = (
    re.compile(r"\b(?:do not|don't|never)\s+(?:open|submit|create)\s+(?:a\s+)?(?:pull request|pr)\b", re.I),
    re.compile(r"\bno\s+pull\s+requests?\b", re.I),
    re.compile(r"\b(?:use|submit\s+via|only\s+via)\s+(?:the\s+)?(?:web\s+)?issue\s+form\b", re.I),
    re.compile(r"issues/new\?template=", re.I),
    re.compile(r"\b(?:prohibit|ban|forbidden|not\s+allowed|do\s+not\s+use)\b.{0,40}\b(?:gh\s+cli|cli\s+submission|automated\s+pr)\b", re.I),
)

_DATA_FILE_RE = re.compile(
    r"\b(contents\.json|data\.json|awesome\.json|resources\.json|projects\.ya?ml|resources\.ya?ml|data\.ya?ml|resources\.csv)\b",
    re.I,
)
_MIN_STARS_RE = re.compile(
    r"(?:at\s+least|minimum(?:\s+of)?|>=|over)\s+(\d{2,5})\s+(?:github\s+)?stars?\b",
    re.I,
)
_PREREQ_PATTERNS = (
    ("glama_registry", re.compile(r"\bglama\.ai\b", re.I)),
    ("dockerfile_required", re.compile(r"\bdockerfile\b", re.I)),
    ("license_required", re.compile(r"\bopen[- ]source\s+license\b", re.I)),
)
_PR_REF_RE = re.compile(
    r"(?:https?://github\.com/)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:/pull/|#)(\d+)",
    re.I,
)


def _default_gh_run(args: List[str]) -> Dict[str, Any]:
    from core.bridge import gh_post
    return gh_post.run(args)


def inspect_contributing(text: str) -> Dict[str, Any]:
    """Extract machine-readable submission rules from CONTRIBUTING.md / README.md."""
    raw = str(text or "")
    no_pr_hits: List[str] = []
    for pat in _NO_PR_PATTERNS:
        m = pat.search(raw)
        if m:
            no_pr_hits.append(m.group(0))

    data_files = sorted({m.group(1) for m in _DATA_FILE_RE.finditer(raw)})
    min_stars = 0
    for m in _MIN_STARS_RE.finditer(raw):
        try:
            min_stars = max(min_stars, int(m.group(1)))
        except ValueError:
            pass

    prereqs = [name for name, pat in _PREREQ_PATTERNS if pat.search(raw)]
    alphabetical = bool(re.search(r"\balphabetical(?:ly)?\b", raw, re.I))
    issue_form_urls = re.findall(r"https?://github\.com/[^\s)]+/issues/new\?[^\s)]+", raw)

    cli_pr_allowed = len(no_pr_hits) == 0
    return {
        "cli_pr_allowed": cli_pr_allowed,
        "submission_mode": "pr" if cli_pr_allowed else "human_web_form_only",
        "no_pr_signals": no_pr_hits,
        "issue_form_urls": issue_form_urls[:3],
        "target_file_hints": data_files if data_files else ["README.md"],
        "min_stars_required": min_stars,
        "prerequisites": prereqs,
        "alphabetical_required": alphabetical,
    }


def _fetch_file(repo: str, path: str, gh_run: Callable[[List[str]], Dict[str, Any]]) -> str:
    res = gh_run(["api", "repos/%s/contents/%s" % (repo, path)])
    if not res.get("ok"):
        return ""
    try:
        doc = json.loads(res.get("out") or "{}")
    except ValueError:
        return ""
    encoded = str(doc.get("content") or "")
    if not encoded:
        return ""
    try:
        return base64.b64decode(encoded).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""


def check_target(
    repo: str,
    product_repo: str,
    *,
    product_stars: Optional[int] = None,
    gh_run: Optional[Callable[[List[str]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run read-only compliance & duplicate preflight for one Awesome directory repo."""
    runner = gh_run or _default_gh_run
    repo = str(repo or "").strip()
    product_repo = str(product_repo or "").strip()
    out: Dict[str, Any] = {
        "schema": SCHEMA,
        "repo": repo,
        "product_repo": product_repo,
    }
    meta_res = runner(["api", "repos/%s" % repo])
    if not meta_res.get("ok"):
        out.update(ok=False, verdict="repo_unreachable", error=str(meta_res.get("err") or ""))
        return out
    meta = json.loads(meta_res["out"])
    stars = int(meta.get("stargazers_count") or 0)
    archived = bool(meta.get("archived"))
    out["repo_meta"] = {
        "stars": stars,
        "archived": archived,
        "pushed_at": str(meta.get("pushed_at") or ""),
        "default_branch": str(meta.get("default_branch") or "main"),
    }
    if archived:
        out.update(ok=True, verdict="archived", cli_pr_allowed=False)
        return out

    contrib_text = (
        _fetch_file(repo, "CONTRIBUTING.md", runner)
        or _fetch_file(repo, ".github/CONTRIBUTING.md", runner)
    )
    readme_text = _fetch_file(repo, "README.md", runner)
    rules = inspect_contributing(contrib_text + "\n" + readme_text[:4000])
    out["rules"] = rules
    out["cli_pr_allowed"] = rules["cli_pr_allowed"]

    needle = product_repo.lower()
    already_listed = bool(needle and needle in readme_text.lower())
    if not already_listed and rules["target_file_hints"] != ["README.md"]:
        for hint in rules["target_file_hints"]:
            data_text = _fetch_file(repo, hint, runner)
            if needle and needle in data_text.lower():
                already_listed = True
                break
    out["already_listed"] = already_listed

    open_prs: List[Dict[str, Any]] = []
    pr_res = runner(["api", "repos/%s/pulls?state=open&per_page=100" % repo])
    if pr_res.get("ok"):
        try:
            pulls = json.loads(pr_res["out"])
        except ValueError:
            pulls = []
        prod_slug = product_repo.split("/")[-1].lower()
        for pr in pulls if isinstance(pulls, list) else []:
            blob = " ".join([
                str(pr.get("title") or ""),
                str(pr.get("body") or ""),
                str((pr.get("head") or {}).get("ref") or ""),
            ]).lower()
            if (needle and needle in blob) or (prod_slug and len(prod_slug) >= 4 and prod_slug in blob):
                open_prs.append({
                    "number": pr.get("number"),
                    "url": pr.get("html_url"),
                    "title": pr.get("title"),
                })
    out["matching_open_prs"] = open_prs

    if already_listed:
        verdict = "already_listed"
    elif open_prs:
        verdict = "open_pr_exists"
    elif not rules["cli_pr_allowed"]:
        verdict = "human_web_form_only"
    elif product_stars is not None and rules["min_stars_required"] > 0 and int(product_stars) < rules["min_stars_required"]:
        verdict = "below_star_threshold"
    elif rules["prerequisites"]:
        verdict = "needs_prerequisite"
    else:
        verdict = "ready_for_pr"

    out.update(ok=True, verdict=verdict)
    return out


def parse_pr_ref(ref: str) -> Optional[Tuple[str, int]]:
    m = _PR_REF_RE.search(str(ref or "").strip())
    if not m:
        return None
    return m.group(1), int(m.group(2))


def check_open_prs(
    refs: Sequence[str],
    *,
    gh_run: Optional[Callable[[List[str]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Inspect open Awesome-directory PRs and flag merge conflicts or bot prerequisites."""
    runner = gh_run or _default_gh_run
    rows: List[Dict[str, Any]] = []
    for raw in refs:
        parsed = parse_pr_ref(raw)
        if not parsed:
            rows.append({"ref": raw, "ok": False, "error": "invalid_pr_ref"})
            continue
        repo, num = parsed
        pr_res = runner(["api", "repos/%s/pulls/%d" % (repo, num)])
        if not pr_res.get("ok"):
            rows.append({"ref": raw, "repo": repo, "number": num,
                         "ok": False, "error": str(pr_res.get("err") or "")})
            continue
        pr = json.loads(pr_res["out"])
        state = str(pr.get("state") or "")
        merged = bool(pr.get("merged"))
        mergeable = pr.get("mergeable")
        mergeable_state = str(pr.get("mergeable_state") or "")

        action_items: List[str] = []
        if not merged and state == "open" and (mergeable is False or mergeable_state == "dirty"):
            action_items.append("rebase_conflict")

        c_res = runner(["api", "repos/%s/issues/%d/comments?per_page=30" % (repo, num)])
        latest_comments: List[Dict[str, str]] = []
        if c_res.get("ok"):
            try:
                comments = json.loads(c_res["out"])
            except ValueError:
                comments = []
            for c in (comments if isinstance(comments, list) else [])[-5:]:
                body = str(c.get("body") or "")
                author = str((c.get("user") or {}).get("login") or "")
                latest_comments.append({"author": author, "excerpt": body.strip()[:200]})
                for name, pat in _PREREQ_PATTERNS:
                    if pat.search(body) and name not in action_items:
                        action_items.append(name)

        rows.append({
            "ref": raw,
            "repo": repo,
            "number": num,
            "url": pr.get("html_url") or ("https://github.com/%s/pull/%d" % (repo, num)),
            "ok": True,
            "state": "merged" if merged else state,
            "mergeable": mergeable,
            "mergeable_state": mergeable_state,
            "action_items": action_items,
            "latest_comments": latest_comments,
        })
    return {
        "schema": SCHEMA,
        "count": len(rows),
        "merged": sum(1 for r in rows if r.get("state") == "merged"),
        "open": sum(1 for r in rows if r.get("state") == "open"),
        "needs_action": sum(1 for r in rows if r.get("action_items")),
        "prs": rows,
    }
