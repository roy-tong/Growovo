#!/usr/bin/env python3
"""共享平台知识的读取桥：把 ovo_content 的平台规则包接进 Growovo。

为什么单独一层
--------------
``platform_strategy`` 之前把平台口径（正文上下限、必查门禁、级别）直接写在
本仓库里；同一份口径在 ovo-lab 的 ``knowledge/platforms`` 也有一份，两边各自
演进就会给出不同的业务结果。这一层只做两件事：**读共享知识包**、**报告与本地
策略卡的差异**，不改执行语义。

边界
----
知识包是数据，不是平台许可，也不是增长结论；它不决定发不发、发给谁。
共享包不可用时保持本地策略卡，并如实报告回落，不静默切换。
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

PRODUCT_PREFIX = "growovo."
BOUNDARY = "知识包只提供平台口径；发布权限、账号授权与增长结果都不由它决定"

#: 本产品声明支持的共享知识包版本区间 ``[min, max_exclusive)``（日期版本）。
#: 升级知识包时先改这里再改实现；包版本落在区间外不阻断执行，但要在
#: ``info()`` 里如实报告 ``compatible: False``，不能假装验过。
KNOWLEDGE_PACK_RANGE = {"min": "2026.11.30", "max_exclusive": "2027.06.01"}
COMPAT_BOUNDARY = "版本声明只说明本产品声明支持这一段包，不证明每条规则都被实现覆盖"

_module: Optional[Any] = None
_resolved = False
_pack: Optional[Dict[str, Any]] = None
_extra_modules: Dict[str, Any] = {}
_extra_missing: set = set()


def _candidate_roots() -> List[Path]:
    roots: List[Path] = []
    env = os.environ.get("OVO_LAB_HOME")
    if env:
        roots.append(Path(env).expanduser())
    for parent in Path(__file__).resolve().parents:
        for name in ("ovo-lab", "ovo-acceptance"):
            candidate = parent / name
            if (candidate / "ovo_content" / "platforms.py").is_file():
                roots.append(candidate)
    return roots


def shared_platforms():
    """返回 ``ovo_content.platforms``；不可用时返回 None。"""
    global _module, _resolved
    if _resolved:
        return _module
    _resolved = True
    try:
        from ovo_content import platforms as module  # type: ignore
        _module = module
        return _module
    except ImportError:
        pass
    for root in _candidate_roots():
        text = str(root)
        added = text not in sys.path
        if added:
            sys.path.insert(0, text)
        try:
            from ovo_content import platforms as module  # type: ignore
            _module = module
            return _module
        except ImportError:
            if added and text in sys.path:
                sys.path.remove(text)
    return None


def load_pack() -> Optional[Dict[str, Any]]:
    global _pack
    if _pack is not None:
        return _pack
    module = shared_platforms()
    if module is None:
        return None
    try:
        _pack = module.load_pack()
    except Exception:  # noqa: BLE001 知识包坏了不能把内容门禁变成失败
        return None
    return _pack


def _topic(rule_id: str) -> str:
    parts = str(rule_id).split(".")
    return ".".join(parts[2:]) if len(parts) > 2 else str(rule_id)


def rules(platform: str) -> Dict[str, Dict[str, Any]]:
    """该平台属于 Growovo 的规则，按 ``topic``（如 ``limit.body``）索引。"""
    pack = load_pack()
    if pack is None:
        return {}
    module = shared_platforms()
    out: Dict[str, Dict[str, Any]] = {}
    compiler = load_content_module("policy")
    if compiler is not None:
        compiled = compiler.compile_policy({
            "platform": str(platform or "").strip().lower(),
            "artifact_type": "social_post", "intent": "product_adoption",
        }, pack)
        for rule in compiled.get("applied") or []:
            rule_id = str(rule.get("rule_id") or "")
            if rule_id.startswith(PRODUCT_PREFIX):
                out[_topic(rule_id)] = dict(
                    rule, platform=str(platform or "").strip().lower(),
                    source_refs=[str(rule.get("source") or "")])
        return out
    for rule in module.iter_rules(pack):
        rule_id = str(rule.get("rule_id") or "")
        if not rule_id.startswith(PRODUCT_PREFIX):
            continue
        if str(rule.get("platform") or "") != str(platform or "").strip().lower():
            continue
        out[_topic(rule_id)] = rule
    return out


def _load_content_module(name: str):
    """从任何找得到的地方导入 ``ovo_content.<name>``；找不到返回 None。"""
    if name in _extra_modules:
        return _extra_modules[name]
    if name in _extra_missing:
        return None
    try:
        module = importlib.import_module("ovo_content." + name)
        _extra_modules[name] = module
        return module
    except ImportError:
        pass
    for root in _candidate_roots():
        text = str(root)
        added = text not in sys.path
        if added:
            sys.path.insert(0, text)
        try:
            module = importlib.import_module("ovo_content." + name)
            _extra_modules[name] = module
            return module
        except ImportError:
            if added and text in sys.path:
                sys.path.remove(text)
    _extra_missing.add(name)
    return None


def load_content_module(name: str):
    """公开给其它 core 模块（例如 ``transports``）复用同一套导入与回落逻辑。"""
    return _load_content_module(name)


def compatibility(version: str = "") -> Dict[str, Any]:
    """当前包版本是否落在本产品声明支持的区间里。

    ``unknown`` 表示「没比对成」（共享比对模块不可用或版本读不出来），既不算
    兼容也不算不兼容——不要把它读成通过。
    """
    module = _load_content_module("compat")
    if not version:
        # 直接从包读版本，不回问 ``info()``——否则包版本为空时会互相递归。
        pack = load_pack() or {}
        version = str((pack.get("registry") or {}).get("pack_version") or "")
    if module is None:
        return {"state": "unknown", "version": str(version or ""),
                "reason": "ovo_content.compat not importable; 本次未比对包版本",
                "boundary": COMPAT_BOUNDARY}
    return module.compare(version,
                          KNOWLEDGE_PACK_RANGE["min"],
                          KNOWLEDGE_PACK_RANGE["max_exclusive"])


def info() -> Dict[str, Any]:
    """这次运行用的是哪一版知识：shared / local，含版本与摘要。"""
    module = shared_platforms()
    pack = load_pack()
    if module is None or pack is None:
        return {"source": "local", "pack_version": "", "digest": "",
                "reason": "ovo_content not importable; using local platform strategy",
                "compatible": None,
                "compatibility": {"state": "unknown",
                                  "reason": "未加载共享包，无从比对版本",
                                  "boundary": COMPAT_BOUNDARY},
                "boundary": BOUNDARY}
    registry = pack.get("registry") or {}
    version = str(registry.get("pack_version") or "")
    compat = compatibility(version)
    return {"source": "shared",
            "pack_version": version,
            "digest": module.pack_digest(pack),
            "declared_range": dict(KNOWLEDGE_PACK_RANGE),
            "compatible": compat.get("state") == "compatible",
            "compatibility": compat,
            "boundary": BOUNDARY}


def _limit_pairs(rule: Dict[str, Any], key: str) -> Optional[Dict[str, Any]]:
    value = rule.get("value") or {}
    return value if isinstance(value, dict) else None


def overlay_limits(limits: Dict[str, Any], rules_by_topic: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """把 ``limit.*`` 规则折成 strategy 的 ``limits`` 字段（共享口径优先）。"""
    out = dict(limits or {})
    body = _limit_pairs(rules_by_topic.get("limit.body") or {}, "body")
    if body:
        if "min" in body:
            out["body_min"] = body["min"]
        if "max" in body:
            out["body_max"] = body["max"]
    title = _limit_pairs(rules_by_topic.get("limit.title") or {}, "title")
    if title and "max" in title:
        out["title_max"] = title["max"]
    images = _limit_pairs(rules_by_topic.get("limit.images") or {}, "images")
    if images:
        if "min" in images:
            out["images_min"] = images["min"]
        if "max" in images:
            out["images_max"] = images["max"]
    tags = _limit_pairs(rules_by_topic.get("limit.hashtags") or {}, "hashtags")
    if tags and "max" in tags:
        out["hashtag_max"] = tags["max"]
    return out


def drift(strategy: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """本地策略卡与共享知识包的差异；只报告，不自动改本地。"""
    rows: List[Dict[str, Any]] = []
    for platform in sorted(strategy):
        shared = rules(platform)
        if not shared:
            continue
        spec = strategy.get(platform) or {}
        local_limits = spec.get("limits") or {}
        merged = overlay_limits(local_limits, shared)
        for field in sorted(merged):
            if field in local_limits and merged[field] != local_limits[field]:
                rows.append({"platform": platform, "kind": "limit_differs", "field": field,
                             "local": local_limits[field], "shared": merged[field]})
        shared_gates = {topic.split(".", 1)[1]: rule for topic, rule in shared.items()
                        if topic.startswith("gate.")}
        local_by_code = {str(g.get("code")): g for g in spec.get("gates") or []}
        for code, rule in sorted(shared_gates.items()):
            local = local_by_code.get(code)
            value = rule.get("value") or {}
            if local is None:
                rows.append({"platform": platform, "kind": "missing_locally", "code": code,
                             "shared": value})
                continue
            level = value.get("level")
            if level and level != local.get("level"):
                rows.append({"platform": platform, "kind": "level_differs", "code": code,
                             "local": local.get("level"), "shared": level})
    return rows


def usage_module():
    """返回 ``ovo_acceptance.capability_usage``；不可用返回 None（不抛错）。"""
    try:
        from ovo_acceptance import capability_usage as module  # type: ignore
        return module
    except ImportError:
        pass
    env = os.environ.get("OVO_ACCEPTANCE_HOME") or os.environ.get("OVO_LAB_HOME")
    roots = [Path(env).expanduser()] if env else []
    for parent in Path(__file__).resolve().parents:
        for name in ("ovo-lab", "ovo-acceptance"):
            candidate = parent / name
            if (candidate / "ovo_acceptance" / "capability_usage.py").is_file():
                roots.append(candidate)
    for root in roots:
        text = str(root)
        added = text not in sys.path
        if added:
            sys.path.insert(0, text)
        try:
            from ovo_acceptance import capability_usage as module  # type: ignore
            return module
        except ImportError:
            if added and text in sys.path:
                sys.path.remove(text)
    return None


def record_usage(path, *, status: str = "ok", fallback: str = "",
                 detail: str = "") -> Dict[str, Any]:
    """把这次「接上共享包 / 回落到本地」记进能力使用日志。

    记录是运维遥测，不是业务结果；共享层不可用时返回原因，不假装记过。
    """
    module = usage_module()
    if module is None:
        return {"recorded": False, "reason": "ovo_acceptance not importable"}
    try:
        row = module.record(Path(path), capability="platform_knowledge_pack",
                            product="growovo", status=status,
                            fallback=fallback, detail=detail)
    except (OSError, ValueError) as exc:  # 记不了日志不能把取策略变成失败
        return {"recorded": False, "reason": "record failed: %s" % exc}
    return {"recorded": True, "row": row}
