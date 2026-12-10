#!/usr/bin/env python3
"""Growovo site SEO/GEO gate wrapper.

The check logic is the canonical ovo-lab/scripts/seo_check.py shared by every product site; this
wrapper only supplies Growovo's site base, page set and required markers.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SITE_BASE = "https://roy-tong.github.io/Growovo/"
SITE_DIRNAME = "website"
MAX_REVIEW_AGE_DAYS = 120
SITEMAP_EXEMPT = {"404.html"}
ALLOW_NOINDEX = set()
REDIRECT_PAGES = {"index.html", "en.html"}
REQUIRED_MARKERS = {
    "index.html": ("你定目标和边界", "增长运营持续发生"),
    "en.html": ("Set the goal and guardrails", "keeps growth work moving"),
    "guides/launch-autopsy.html": ("未完成可靠测量", "0 个新 star"),
    "guides/launch-autopsy.en.html": ("Not reliably measured", "0 new stars"),
}


def _shared_path() -> Path:
    here = Path(__file__).resolve()
    candidates = []
    env = __import__("os").environ.get("OVO_LAB_HOME")
    if env:
        candidates.append(Path(env).expanduser())
    for parent in here.parents:
        for name in ("ovo-lab", "ovo-acceptance"):
            candidates.append(parent / name)
    for root in candidates:
        target = root / "scripts" / "seo_check.py"
        if target.is_file():
            return target
    raise ImportError("seo_check requires ovo-lab (scripts/seo_check.py)")


def _load():
    path = _shared_path()
    spec = importlib.util.spec_from_file_location("ovo_seo_check", str(path))
    if spec is None or spec.loader is None:
        raise ImportError("cannot load " + str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main(argv=None) -> int:
    module = _load()
    return module.main(
        list(sys.argv[1:] if argv is None else argv),
        site_base=SITE_BASE, site_dirname=SITE_DIRNAME, max_age=MAX_REVIEW_AGE_DAYS,
        sitemap_exempt=set(SITEMAP_EXEMPT), allow_noindex=set(ALLOW_NOINDEX),
        redirect_pages=set(REDIRECT_PAGES), required_markers=dict(REQUIRED_MARKERS),
    )


if __name__ == "__main__":
    raise SystemExit(main())
