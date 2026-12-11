"""Immutable per-attempt runtime fingerprints for real engagement waves."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Dict


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _file_sha256(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def source_fingerprint(source_dir) -> Dict[str, Any]:
    root = Path(source_dir)
    files = [root / "mkt.py"]
    files.extend((root / "core").rglob("*.py"))
    files.extend((root / "channels").rglob("*.py"))
    digest = hashlib.sha256()
    count = 0
    for path in sorted({p for p in files if p.is_file() and "__pycache__" not in p.parts}):
        relative = str(path.relative_to(root))
        raw = path.read_bytes()
        digest.update(relative.encode("utf-8") + b"\0")
        digest.update(str(len(raw)).encode("ascii") + b"\0")
        digest.update(raw)
        count += 1
    return {"algorithm": "sha256-path-length-content", "sha256": digest.hexdigest(),
            "file_count": count}


def git_snapshot(source_dir) -> Dict[str, Any]:
    root = Path(source_dir)
    result = {"available": False, "head": None, "dirty": None,
              "status_sha256": None, "status_entries": None}
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(root),
                              capture_output=True, text=True, timeout=10, check=False)
        if head.returncode != 0:
            return result
        status = subprocess.run(["git", "status", "--porcelain"], cwd=str(root),
                                capture_output=True, text=True, timeout=10, check=False)
        if status.returncode != 0:
            return result
        lines = [line for line in status.stdout.splitlines() if line.strip()]
        result.update(available=True, head=head.stdout.strip(), dirty=bool(lines),
                      status_sha256=_sha256_bytes(status.stdout.encode("utf-8")),
                      status_entries=len(lines))
    except (OSError, subprocess.TimeoutExpired):
        return result
    return result


def write_manifest(data_dir, *, source_dir, queue_path, policy: Dict[str, Any],
                   night: str, wave: str, campaign: str, session: str,
                   preflight: Dict[str, Any], now=None, attempt_id: str = "",
                   policy_load: Dict[str, Any] | None = None) -> Dict[str, Any]:
    data_dir = Path(data_dir)
    source_dir = Path(source_dir)
    queue_path = Path(queue_path)
    current = now or dt.datetime.now().astimezone()
    attempt = attempt_id or current.strftime("%Y%m%dT%H%M%S%f")
    safe_attempt = re.sub(r"[^A-Za-z0-9_.-]", "-", attempt)
    safe_wave = re.sub(r"[^A-Za-z0-9_.-]", "-", wave)
    policy_path = data_dir / "policies" / "engagement-cycle.json"
    policy_sha = _file_sha256(policy_path) if policy_path.is_file() else _sha256_bytes(
        json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    from core.effective_policy import EffectivePolicy
    git = git_snapshot(source_dir)
    source = source_fingerprint(source_dir)
    auth_files = []
    for path in sorted((data_dir / "policies").glob("owner-attested-*.json")):
        auth_files.append({"name": path.name, "sha256": _file_sha256(path)})
    if git["dirty"] is True:
        live_status = "unreleased_workspace"
    elif git["dirty"] is False:
        live_status = "committed_workspace"
    else:
        live_status = "git_state_unknown"
    manifest = {
        "schema_version": "growovo.run-manifest/1",
        "attempt_id": attempt,
        "created_at": current.isoformat(timespec="seconds"),
        "night": night, "wave": wave, "campaign": campaign,
        "bridge_session": session,
        "code": dict(git, source=source, live_status=live_status),
        "source_sha256": source["sha256"],
        "policy_sha256": policy_sha,
        # 这一波的节奏究竟来自用户配的策略文件，还是来自内置缺省——
        # 没有这个字段，一次"策略写坏→回落默认"的波次在事后无法与正常波次区分。
        "policy_load": dict(policy_load or {"status": "unknown", "path": str(policy_path),
                                            "defaults": None, "error": ""}),
        "effective_policy_sha256": EffectivePolicy.compile(policy).sha256,
        "queue_sha256": _file_sha256(queue_path) if queue_path.is_file() else None,
        "authorization_files": auth_files,
        "preflight": preflight,
        "note": "指纹证明运行输入的一致性，不证明平台许可、外部交付或业务转化；未保存授权正文。",
    }
    directory = data_dir / "state" / ("engagement-%s" % night)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ("manifest-%s-%s.json" % (safe_wave, safe_attempt))
    from core.engagement_cycle import _atomic_write_text
    _atomic_write_text(path, json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True))
    manifest["manifest_path"] = str(path)
    return manifest


class SourceVersionChanged(RuntimeError):
    def __init__(self, expected, actual):
        super().__init__("source code changed between waves")
        self.expected = expected
        self.actual = actual


def _source_baseline_path(data_dir, night):
    from core.storage import AtomicJSONStore
    data_dir = Path(data_dir)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(night or "")):
        raise ValueError("night 格式不正确")
    return data_dir / "state" / ("night-source-%s.json" % night), AtomicJSONStore


def source_baseline_status(data_dir, *, night, source_dir):
    """Read the source epoch without creating or changing it."""
    from core.storage import StorageError
    path, store = _source_baseline_path(data_dir, night)
    current = source_fingerprint(source_dir)["sha256"]
    if not path.is_file():
        return {"schema_version": "growovo.source-baseline/1", "night": night,
                "status": "not_initialized", "source_sha256": current,
                "baseline_sha256": None, "history": [], "path": str(path)}
    try:
        record = store(path).load()
    except (OSError, StorageError, ValueError) as exc:
        return {"schema_version": "growovo.source-baseline/1", "night": night,
                "status": "invalid", "source_sha256": current,
                "baseline_sha256": None, "history": [], "path": str(path),
                "error": str(exc)[:300]}
    baseline = str(record.get("source_sha256") or "") or None
    return {"schema_version": "growovo.source-baseline/1", "night": night,
            "status": "current" if baseline == current else "changed",
            "source_sha256": current, "baseline_sha256": baseline,
            "history": list(record.get("history") or []), "path": str(path)}


def assert_source_stable(data_dir, *, night, source_dir):
    from core.storage import atomic_write_text
    status = source_baseline_status(data_dir, night=night, source_dir=source_dir)
    if status["status"] in {"changed", "invalid"}:
        raise SourceVersionChanged(status["baseline_sha256"] or "invalid-baseline",
                                   status["source_sha256"])
    if status["status"] == "not_initialized":
        path = Path(status["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps({
            "schema_version": "growovo.source-baseline/1", "night": night,
            "source_sha256": status["source_sha256"], "history": [],
        }, ensure_ascii=False, sort_keys=True))
    return status["source_sha256"]


def rotate_source_baseline(data_dir, *, night, source_dir, by, reason, expected_current,
                           interactive=None):
    """Owner-attested baseline rotation; never called by a scheduled agent.

    轮换的含义是「我看过这次源码变更，它是可接受的」。--by 只是署名，脚本也能
    填一个人名——之前正是这样：驱动器在探测到 ``source_version_changed`` 之后
    自动调用 ``baseline-rotate --by "roy (drive.py auto: ...)"``，把源码变更
    门禁推平，然后用一个没审过的队列副本继续发。所以这里要求调用方处在交互
    终端里，并把「怎么被署名的」写进历史：非交互调用只能被拒绝。

    同一晚基线已经等于当前指纹时也拒绝——那时轮换不改变任何东西，只会在历史
    里留下一条「又一次看过」，让真正的变更混在噪声里。
    """
    from core.storage import atomic_write_text
    operator = str(by or "").strip()
    detail = str(reason or "").strip()
    expected = str(expected_current or "").strip()
    if not operator or not detail:
        raise ValueError("source baseline rotation requires by and reason")
    if interactive is None:
        interactive = sys.stdin.isatty()
    status = source_baseline_status(data_dir, night=night, source_dir=source_dir)
    if status["status"] == "not_initialized":
        raise ValueError("source_baseline_not_initialized")
    if not interactive:
        raise ValueError(
            "baseline_rotation_requires_interactive_owner（轮换要在终端里由人执行；"
            "脚本自动轮换等于替人签署一次没被看过的源码变更）")
    current = status["source_sha256"]
    if expected != current:
        raise ValueError("expected_current does not match the current source fingerprint")
    if status["status"] == "current":
        raise ValueError("source_baseline_already_current")
    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    history = list(status.get("history") or [])
    history.append({"previous_source_sha256": status["baseline_sha256"],
                    "source_sha256": current, "by": operator, "reason": detail,
                    "rotated_at": now, "attested_via": "tty" if interactive else "declared"})
    atomic_write_text(Path(status["path"]), json.dumps({
        "schema_version": "growovo.source-baseline/1", "night": night,
        "source_sha256": current, "history": history,
    }, ensure_ascii=False, sort_keys=True))
    return {"schema_version": "growovo.source-baseline/1", "action": "rotated",
            "night": night, "source_sha256": current,
            "previous_source_sha256": status["baseline_sha256"],
            "by": operator, "reason": detail, "history": history,
            "path": status["path"]}
