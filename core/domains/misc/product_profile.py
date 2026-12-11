"""Where the workspace's product identity lives.

A brief cannot pick a market without knowing whose product it serves. This module
resolves one canonical profile from an explicit file, a local repository, a public
link, or the product catalog, and refuses to invent a default product when none
matches.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request
from pathlib import Path

from core.storage import atomic_write_text

SCHEMA = "growovo.product-profile/1"
FILENAME = "product-profile.json"
_GENERIC = {
    "product", "products", "tool", "tools", "app", "apps", "software", "platform",
    "service", "services", "startup", "saas", "solution", "feature", "features",
    "open", "source", "developer", "developers", "community", "growth", "marketing",
    "build", "building", "users", "user", "people", "team", "teams", "world",
}
_WORD = re.compile(r"[a-z][a-z0-9+.-]{3,}", re.I)
_URL = re.compile(r"https?://[^\s)>\"']+")


class ProfileError(ValueError):
    pass


def path(data_dir):
    return Path(data_dir) / FILENAME


def load(data_dir):
    target = path(data_dir)
    if not target.is_file():
        return None
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProfileError("产品档案不可读：%s（%s）" % (target, exc)) from exc
    return normalize(payload, source={"kind": "workspace", "path": str(target)})


def save(data_dir, profile):
    document = normalize(profile)
    target = path(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    return target


def normalize(payload, source=None):
    if not isinstance(payload, dict):
        raise ProfileError("产品档案必须是 JSON 对象")
    if payload.get("schema") not in (None, SCHEMA):
        raise ProfileError("产品档案 schema 必须是 %s" % SCHEMA)
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ProfileError("产品档案缺少 name")
    product_id = str(payload.get("id") or _slug(name)).strip().lower()
    kind = str(payload.get("kind") or "product").strip().lower()
    if kind not in {"product", "family"}:
        raise ProfileError("产品档案 kind 只能是 product 或 family")
    products = [str(item).strip().lower() for item in payload.get("products") or [] if str(item).strip()]
    if kind == "family" and not products:
        raise ProfileError("family 产品档案需要 products 列表")
    aliases = []
    for value in [product_id, name] + list(payload.get("aliases") or []):
        value = str(value).strip().lower()
        if value and value not in aliases:
            aliases.append(value)
    outcomes = payload.get("outcomes") if isinstance(payload.get("outcomes"), dict) else {}
    audience = payload.get("audience") if isinstance(payload.get("audience"), dict) else {}
    assets = payload.get("assets") if isinstance(payload.get("assets"), dict) else {}
    business = payload.get("business") if isinstance(payload.get("business"), dict) else {}
    supply = payload.get("supply") if isinstance(payload.get("supply"), dict) else {}
    document = {
        "schema": SCHEMA,
        "id": product_id,
        "name": name,
        "kind": kind,
        "url": str(payload.get("url") or "").strip(),
        "what": str(payload.get("what") or "").strip(),
        "aliases": aliases,
        "products": products,
        "outcomes": outcomes,
        "audience": audience,
        "assets": assets,
        "keywords": _keywords(payload.get("keywords") or []),
        "competitors": [str(item).strip() for item in payload.get("competitors") or [] if str(item).strip()],
        "business": {
            "type": str(business.get("type") or "unknown"),
            "stage": str(business.get("stage") or "unknown"),
            "acv_band": str(business.get("acv_band") or "unknown"),
            "audience_concentration": str(business.get("audience_concentration") or "unknown"),
        },
        "supply": {
            "preset": str(supply.get("preset") or ""),
            "gh_topics": [str(item) for item in supply.get("gh_topics") or []],
            "x_queries": [str(item) for item in supply.get("x_queries") or []],
        },
        "source": dict(source or payload.get("source") or {"kind": "file"}),
        "updated_at": str(payload.get("updated_at") or _now()),
    }
    document["missing"] = missing_fields(document)
    return document


def _now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _slug(value):
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return text or "product"


def _keywords(values):
    out = []
    for value in values:
        text = str(value or "").strip()
        if text and text.lower() not in {row.lower() for row in out}:
            out.append(text)
    return out[:20]


def missing_fields(profile):
    missing = []
    if not profile.get("url"):
        missing.append("url")
    if not profile.get("what"):
        missing.append("what")
    if profile.get("kind") == "product":
        audience = profile.get("audience") or {}
        if not audience.get("role"):
            missing.append("audience.role")
        if not audience.get("trigger"):
            missing.append("audience.trigger")
        primary = (profile.get("outcomes") or {}).get("primary") or {}
        if not primary.get("metric") or primary.get("target") is None:
            missing.append("outcomes.primary")
        asset = (profile.get("assets") or {}).get("primary") or {}
        if not (asset.get("url") or asset.get("id")):
            missing.append("assets.primary")
    if not profile.get("keywords") and not (profile.get("supply") or {}).get("preset"):
        missing.append("keywords")
    return missing


def from_repo(repo_path, *, slug=""):
    from core import growth_intake
    report = growth_intake.inspect_repository(repo_path, slug=slug)
    root = Path(repo_path).resolve()
    readme = _read_text(root / "README.md")
    product = report.get("product") or {}
    name = str(product.get("name") or root.name)
    url = str(product.get("url") or "")
    what = str(product.get("what") or "")
    keywords = _readme_keywords(readme, name)
    outcomes = {}
    if (report.get("readiness") or {}).get("quickstart"):
        outcomes["primary"] = {"id": "first_run", "metric": "external_first_runs", "target": 1}
    assets = {"primary": {"id": "repository", "kind": "repo", "url": url or str(root),
                          "cta": "open_repository"}}
    profile = normalize({
        "schema": SCHEMA,
        "id": _slug(name),
        "name": name,
        "kind": "product",
        "url": url,
        "what": what,
        "keywords": keywords,
        "outcomes": outcomes,
        "assets": assets,
        "audience": {},
        "business": {"type": "devtool", "stage": "unknown"},
    }, source={"kind": "repo_inspection", "path": str(root),
               "inspected_at": report.get("evidence", {}).get("inspected_at"),
               "confidence": "low"})
    return profile


def _read_text(target):
    try:
        return Path(target).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _readme_keywords(readme, name):
    lines = []
    for line in str(readme or "").splitlines()[:80]:
        text = line.strip()
        if text.startswith("#") or text.startswith("- ") or text.startswith("* "):
            lines.append(text.lstrip("#-* ").strip())
    text = " ".join(lines)
    counts = {}
    for word in _WORD.findall(text):
        low = word.lower().strip(".-")
        if len(low) < 4 or low in _GENERIC or low.isdigit():
            continue
        counts[low] = counts.get(low, 0) + 1
    ranked = sorted(counts, key=lambda word: (-counts[word], word))
    if name:
        for word in _WORD.findall(name.lower()):
            if word not in ranked:
                ranked.insert(0, word)
    return ranked[:12]


def from_url(url):
    text = str(url or "").strip()
    if not text:
        raise ProfileError("产品链接为空")
    if "github.com/" in text:
        parts = text.split("github.com/", 1)[1].split("/")
        if len(parts) < 2:
            raise ProfileError("GitHub 链接需要 owner/repo：%s" % url)
        owner, repo = parts[0], parts[1].split("#")[0].split("?")[0]
        api = "https://api.github.com/repos/%s/%s" % (owner, repo)
        try:
            meta = _fetch_json(api)
        except Exception:
            meta = {}
        try:
            readme = _fetch("https://raw.githubusercontent.com/%s/%s/HEAD/README.md" % (owner, repo))
        except Exception:
            readme = ""
        description = str(meta.get("description") or "").strip()
        name = str(meta.get("name") or repo)
        what = description or _first_paragraph(readme) or ("GitHub repository %s/%s" % (owner, repo))
        keywords = _readme_keywords(readme, name) or [repo.replace("-", " ").replace("_", " ")]
        return normalize({
            "schema": SCHEMA,
            "id": _slug(name),
            "name": name,
            "kind": "product",
            "url": "https://github.com/%s/%s" % (owner, repo),
            "what": what,
            "keywords": keywords,
            "assets": {"primary": {"id": "repository", "kind": "repo",
                                   "url": "https://github.com/%s/%s" % (owner, repo),
                                   "cta": "open_repository"}},
            "business": {"type": "devtool", "stage": "unknown"},
        }, source={"kind": "url", "url": text, "confidence": "low"})
    page = _fetch(text)
    title = _title(page) or text
    description = _description(page)
    return normalize({
        "schema": SCHEMA,
        "id": _slug(title),
        "name": title,
        "kind": "product",
        "url": text,
        "what": description,
        "keywords": _readme_keywords(description, title),
    }, source={"kind": "url", "url": text, "confidence": "low"})


def _fetch(url, limit=400_000):
    try:
        from core import cdp as _cdp
        acq = _cdp.runtime_module("acquisition")
        return acq._http_get(
            url, user_agent="growovo-profile", timeout=20, max_bytes=limit,
            opener=urllib.request.urlopen,
        )["text"]
    except ImportError:
        pass
    request = urllib.request.Request(url, headers={"User-Agent": "growovo-profile"})
    with urllib.request.urlopen(request, timeout=20) as response:
        raw = response.read(limit)
    return raw.decode("utf-8", "replace")


def _fetch_json(url):
    try:
        from core import cdp as _cdp
        acq = _cdp.runtime_module("acquisition")
        rec = acq.fetch_json(
            url, access_basis="public_product_profile", user_agent="growovo-profile",
            timeout=20, opener=urllib.request.urlopen,
        )
        return rec["metadata"]["value"]
    except ImportError:
        return json.loads(_fetch(url))


def _first_paragraph(text):
    for block in re.split(r"\n\s*\n", str(text or "")):
        clean = " ".join(block.split())
        if clean and not clean.startswith("#") and len(clean) > 20:
            return clean[:300]
    return ""


def _title(page):
    found = re.search(r"<title[^>]*>(.*?)</title>", str(page or ""), re.S | re.I)
    return re.sub(r"\s+", " ", found.group(1)).strip() if found else ""


def _description(page):
    for pattern in (r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']',
                    r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\'](.*?)["\']'):
        found = re.search(pattern, str(page or ""), re.S | re.I)
        if found:
            return re.sub(r"\s+", " ", found.group(1)).strip()[:300]
    return ""


def urls_in(text):
    return [value.rstrip(".,;") for value in _URL.findall(str(text or ""))]


def as_catalog(profile, base=None):
    """Turn one product profile into the catalog shape the strategy compiler expects."""
    base = base or {}
    product = {
        "id": profile["id"],
        "name": profile["name"],
        "aliases": list(profile.get("aliases") or []),
        "url": profile.get("url") or "",
        "outcomes": profile.get("outcomes") or {},
        "audience": profile.get("audience") or {},
        "assets": profile.get("assets") or {},
        "original_themes": list(profile.get("original_themes") or []),
    }
    return {
        "schema": "growovo.product-catalog/1",
        "family": {"id": profile["id"], "name": profile["name"],
                   "aliases": list(profile.get("aliases") or [])},
        "accounts": dict(base.get("accounts") or {}),
        "defaults": {"products": [profile["id"]],
                     "max_originals_per_wave_per_product": 1,
                     "github_replies_per_wave": 1,
                     "quality_floor": 70},
        "products": [product],
        "_path": (profile.get("source") or {}).get("path") or "",
    }


def resolve(data_dir, *, text="", catalog=None, products="", repo="", profile_path=""):
    """Resolve who this brief serves, or say that the context is missing."""
    if profile_path:
        payload = json.loads(Path(profile_path).read_text(encoding="utf-8"))
        profile = normalize(payload, source={"kind": "file", "path": str(profile_path)})
        return _known(profile, "profile", catalog)
    if repo:
        profile = from_repo(repo)
        return _known(profile, "repo", catalog)
    stored = load(data_dir)
    if stored is not None:
        return _known(stored, "profile", catalog)
    if products:
        return {"status": "known", "mode": "catalog", "profile": None,
                "product_ids": [value.strip().lower() for value in str(products).split(",") if value.strip()],
                "catalog": catalog, "missing": [], "source": "argument"}
    if catalog:
        from core import campaign_brief
        ids, source = campaign_brief._match_products(text, catalog, "")
        if source != "default":
            return {"status": "known", "mode": "catalog", "profile": None,
                    "product_ids": ids, "catalog": catalog, "missing": [],
                    "source": source}
    for url in urls_in(text):
        if "github.com/" in url or url.startswith("http"):
            try:
                profile = from_url(url)
            except Exception:
                continue
            return _known(profile, "url", catalog)
    return {
        "status": "needs_product_context",
        "mode": "unknown",
        "profile": None,
        "product_ids": [],
        "catalog": catalog,
        "missing": ["product"],
        "question": "你要推广的是哪个产品？给我产品链接、仓库路径，或一份产品档案。",
        "next": [
            "mkt brief \"<目标>\" --repo /path/to/repo",
            "mkt brief \"<目标>\" --profile product-profile.json",
        ],
        "source": "none",
    }


def _known(profile, mode, catalog):
    if profile.get("kind") == "family":
        ids = list(profile.get("products") or [])
        return {"status": "known", "mode": "family", "profile": profile,
                "product_ids": ids, "catalog": catalog,
                "missing": profile.get("missing") or [], "source": mode}
    return {"status": "known", "mode": "profile", "profile": profile,
            "product_ids": [profile["id"]],
            "catalog": as_catalog(profile, catalog),
            "missing": profile.get("missing") or [], "source": mode}
