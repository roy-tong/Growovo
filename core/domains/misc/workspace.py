#!/usr/bin/env python3
"""工作区 data 目录唯一解析入口（F-PKG-04）。

优先级：显式 --workspace > MKT_WORKSPACE > 兼容 MKT_HOME > 用户数据目录。
默认路径永不落在 site-packages 或安装目录内；MKT_WORKSPACE 与 MKT_HOME
同时设置且指向不同目录（未传显式路径）时抛出 WorkspaceConflictError，阻止写入。
文档契约/模板从工作区或随 wheel 打包的包资源读取。
"""
from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path

ENV = "MKT_HOME"
ENV_WORKSPACE = "MKT_WORKSPACE"

SUBDIRS = ("plans", "queues", "outcomes", "experiments", "state", "shots",
           "context", "work", "deliverables", "sop", "metrics", "policies")


class WorkspaceConflictError(ValueError):
    reason_code = "WORKSPACE_ENV_CONFLICT"

    def __init__(self, mkt_workspace, mkt_home, resolved_workspace, resolved_home):
        self.mkt_workspace = mkt_workspace
        self.mkt_home = mkt_home
        self.resolved_workspace = str(resolved_workspace)
        self.resolved_home = str(resolved_home)
        super().__init__(
            f"{ENV_WORKSPACE} ({mkt_workspace!r} -> {resolved_workspace}) 与 "
            f"{ENV} ({mkt_home!r} -> {resolved_home}) 指向不同目录；"
            "请统一两个变量或显式传 --workspace，已阻止写入以免账本分裂。"
        )

    def to_dict(self):
        return {
            "status": "error",
            "reason_code": self.reason_code,
            "message": str(self),
            "mkt_workspace": self.mkt_workspace,
            "mkt_home": self.mkt_home,
            "mkt_workspace_resolved": self.resolved_workspace,
            "mkt_home_resolved": self.resolved_home,
        }


def _abs(raw, env) -> Path:
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p.resolve()


def default_user_data_dir(env=None) -> Path:
    env = os.environ if env is None else env
    xdg = str(env.get("XDG_DATA_HOME") or "").strip()
    root = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return (root / "growovo" / "data").resolve()


def _legacy_repo_data(base=None) -> Path:
    root = Path(base) if base else Path(__file__).resolve().parents[3]
    return (root / "data").resolve()


def resolve_with_source(workspace=None, *, base=None, env=None):
    env = os.environ if env is None else env
    raw_explicit = str(workspace or "").strip()
    mws = str(env.get(ENV_WORKSPACE) or "").strip()
    mhome = str(env.get(ENV) or "").strip()

    migration_notice = None
    legacy_env = False
    if raw_explicit:
        path = _abs(raw_explicit, env)
        source = "explicit"
    else:
        if mws and mhome:
            p_ws = _abs(mws, env)
            p_home = _abs(mhome, env)
            if p_ws != p_home:
                raise WorkspaceConflictError(mws, mhome, p_ws, p_home)
        if mws:
            path = _abs(mws, env)
            source = ENV_WORKSPACE
        elif mhome:
            path = _abs(mhome, env)
            source = ENV
            legacy_env = True
            migration_notice = (
                f"当前使用兼容环境变量 {ENV}（{path}）；建议改用 {ENV_WORKSPACE}。"
            )
        else:
            cwd = Path.cwd()
            cand = (cwd / "data").resolve()
            if "site-packages" in cand.parts or not os.access(str(cwd), os.W_OK):
                path = default_user_data_dir(env)
                source = "user_data"
            else:
                path = cand
                source = "cwd_data"

    legacy_data = _legacy_repo_data(base)
    if source == "user_data" and legacy_data != path and legacy_data.is_dir():
        has_ledger = (legacy_data / "ledger.jsonl").is_file()
        has_quota = (legacy_data / "policies" / "account-quotas.json").is_file()
        if has_ledger or has_quota:
            migration_notice = (
                f"发现旧账本/策略目录 {legacy_data}，当前默认工作区为 {path}（用户数据目录）。"
                "请先核对账号、配额、审核记录与队列，再用 `mkt workspace migrate --from ... --to ...` "
                "预演迁移并确认 --apply；未核对前不会自动迁移或覆盖。"
            )
    if path in legacy_data.parents or path == legacy_data:
        # Explicit choice of legacy path is allowed but reported as legacy.
        if source == "explicit":
            pass

    return {
        "path": path,
        "source": source,
        "legacy_env": legacy_env,
        "legacy_data_dir": legacy_data if (legacy_data.is_dir() and legacy_data != path) else None,
        "migration_notice": migration_notice,
    }


def resolve(workspace=None, *, base=None, env=None):
    return resolve_with_source(workspace, base=base, env=env)["path"]


def ensure(data_dir):
    d = Path(data_dir)
    for sub in SUBDIRS:
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


def describe(data_dir=None, *, workspace=None, env=None):
    info = resolve_with_source(workspace if data_dir is None else str(data_dir), env=env)
    labels = {
        "explicit": "显式路径",
        ENV_WORKSPACE: ENV_WORKSPACE,
        ENV: ENV,
        "user_data": "用户数据目录默认",
    }
    text = f"{info['path']}（来源：{labels.get(info['source'], info['source'])}）"
    if info.get("migration_notice"):
        text += "；" + info["migration_notice"]
    return text


def package_resource_root() -> Path:
    # core/domains/misc/workspace.py -> parents[2] == core package dir
    return Path(__file__).resolve().parents[2]


def document_path(name: str, data_dir=None) -> Path | None:
    """Locate a read-only contract/doc file from workspace or packaged resource (no '..' escapes)."""
    rel = Path(name)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"文档路径越界：{name}")
    candidates = []
    if data_dir:
        candidates.append(Path(data_dir) / rel)
    pkg = package_resource_root() / (rel if (package_resource_root() / rel).is_file() else name)
    candidates.append(pkg)
    repo_data = Path(__file__).resolve().parents[3] / "data" / rel
    candidates.append(repo_data)
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return None


def template_text(rel_path: str, data_dir=None) -> str:
    p = document_path(rel_path, data_dir)
    if p is None:
        raise FileNotFoundError(f"模板资源不存在：{rel_path}（已查工作区与随包资源）")
    return p.read_text(encoding="utf-8")


def _tree_inventory(src: Path) -> dict:
    counts = {}
    sha256_map = {}
    import hashlib

    for item in sorted(src.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(src).as_posix()
        if any(part in ("profiles", ".git", "__pycache__") for part in item.relative_to(src).parts):
            continue
        counts[rel.split("/", 1)[0]] = counts.get(rel.split("/", 1)[0], 0) + 1
        sha256_map[rel] = hashlib.sha256(item.read_bytes()).hexdigest()
    return {"file_count": sum(counts.values()), "groups": counts, "sha256": sha256_map}


def migrate_workspace(src, dst, *, apply: bool = False) -> dict:
    """Dry-run by default; explicit apply copies via staging, verifies hashes and rolls back on error."""
    s = Path(src).expanduser().resolve()
    d = Path(dst).expanduser().resolve()
    if not s.is_dir():
        raise ValueError(f"源工作区不存在：{s}")
    if s == d or s in d.parents or d in s.parents:
        raise ValueError(f"源与目标目录重叠，拒绝迁移：{s} -> {d}")
    inv = _tree_inventory(s)
    report = {
        "from": str(s), "to": str(d), "dry_run": not apply,
        "file_count": inv["file_count"], "groups": inv["groups"],
        "notes": [
            "迁移前请人工核对账号（account-quotas.json）、配额、审核记录（approvals）与队列（queues）。",
            "迁移只复制文件账本与策略，不复制浏览器 profiles，不自动切换环境变量。",
        ],
        "rollback_ready": True,
    }
    if not apply:
        return report
    if d.exists() and any(d.iterdir()):
        raise ValueError(f"目标目录非空，拒绝覆盖：{d}")
    staging = d.parent / (".%s.staging-%s" % (d.name, uuid.uuid4().hex[:8]))
    staging.mkdir(parents=True, exist_ok=False)
    created_target = False
    try:
        for item in s.rglob("*"):
            rel_parts = item.relative_to(s).parts
            if any(part in ("profiles", ".git", "__pycache__") for part in rel_parts):
                continue
            out = staging / item.relative_to(s)
            if item.is_dir():
                out.mkdir(parents=True, exist_ok=True)
            elif item.is_file():
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, out)
        new_inv = _tree_inventory(staging)
        if new_inv["sha256"] != inv["sha256"]:
            raise RuntimeError("staging copy checksum mismatch; aborting migration")
        d.parent.mkdir(parents=True, exist_ok=True)
        os.replace(str(staging), str(d))
        created_target = True
        return report
    except Exception:
        if created_target and d.exists():
            shutil.rmtree(str(d), ignore_errors=True)
        raise
    finally:
        if staging.exists():
            shutil.rmtree(str(staging), ignore_errors=True)
