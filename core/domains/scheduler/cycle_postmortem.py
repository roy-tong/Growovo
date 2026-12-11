#!/usr/bin/env python3
"""夜间循环收尾复盘：把一波真实回执变成可归档的复盘记录，而不是聊天里的一段总结。

为什么要有这一层
----------------
AGENTS.md 要求大型任务收尾时把「逐波回执、失败分类、业务读数、未决项和优化项」
写进案例库。之前只有 ``cycle report``（当波汇总）和 ``cycle receipts``（账本核对），
复盘结论留在会话里：换一个 agent、换一周之后，没人知道当时为什么少发了 37 条，
也没人知道那条结论有没有证据。

这一层只做三件事：**读已有回执**、**把失败归类**、**把未决项和优化项摊开**。
它不发送、不重试、不改策略、不写账本；唯一写入是复盘文件本身。

边界
----
- ``committed`` 只证明平台动作回执，不证明粉丝、star、注册或激活增长；
  没有独立业务观察时业务读数记 ``not_included``，不用 0 冒充。
- 失败分类用的是既有原因码目录（``policy_lifecycle.CATALOG``）。目录里没有的
  原因码不猜类别，标 ``unregistered`` 并进入未决项。
- 优化项是**提议**，不是结论：每条都带证据与风险，且 ``auto_apply: False``。
- 复盘是当夜的记录，不覆盖：已存在时默认拒绝写入，``--force`` 才覆盖并记下 supersedes。
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA = "growovo.cycle-postmortem/1"
BOUNDARY = ("复盘只整理已有回执：committed 不等于业务增长；"
            "优化项是提议，不自动改策略、不自动重试、不写账本")

#: 波次级别的原因码（不是逐条拒绝原因），目录里没有，单列一张小表。
WAVE_REASONS: Dict[str, Dict[str, str]] = {
    "engine_error": {"stage": "wave", "category": "product"},
    "target_shortfall": {"stage": "wave", "category": "supply"},
    "non_committed_results": {"stage": "wave", "category": "mixed"},
    "deferred": {"stage": "wave", "category": "capacity"},
    "unattempted": {"stage": "wave", "category": "capacity"},
    "stopped": {"stage": "wave", "category": "platform"},
}

#: 没有原因码时，用执行结果状态兜底分类。这些状态是引擎真实产出的；
#: 表里没有的状态才会进未决项——新增状态必须在这里登记，否则复盘无法归因。
RESULT_CATEGORY: Dict[str, Dict[str, str]] = {
    "failed": {"stage": "execute", "category": "platform"},
    "blocked": {"stage": "execute", "category": "policy"},
    "indeterminate": {"stage": "execute", "category": "unknown"},
    "gone": {"stage": "execute", "category": "candidate"},
    "target_rejected": {"stage": "execute", "category": "candidate"},
    "unavailable_or_unrenderable": {"stage": "execute", "category": "platform"},
}

MAX_EXAMPLES = 5


def _now(now: Optional[Any] = None) -> str:
    if now is None:
        return datetime.now().astimezone().isoformat(timespec="seconds")
    if isinstance(now, datetime):
        return now.isoformat(timespec="seconds")
    return str(now)


def _classify(reason: str, result: str = "") -> Dict[str, Any]:
    """原因码 -> (阶段, 类别, 是否已登记)。未登记的不猜，标 unregistered。"""
    from core import policy_lifecycle

    for table in (policy_lifecycle.CATALOG, WAVE_REASONS):
        if reason and reason in table:
            row = dict(table[reason])
            row["classified"] = True
            return row
    if not reason and result in RESULT_CATEGORY:
        row = dict(RESULT_CATEGORY[result])
        row["classified"] = False
        return row
    return {"stage": "unclassified", "category": "unregistered", "classified": False}


def receipts(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """逐波回执：目标、排程、尝试、committed、缺口，原样带过不重算。"""
    out = []
    for wave in report.get("waves") or []:
        if not isinstance(wave, dict):
            continue
        business = wave.get("business_result") if isinstance(wave.get("business_result"), dict) else {}
        out.append({
            "wave": wave.get("wave"),
            "status": wave.get("status"),
            "ok": bool(wave.get("ok")),
            "target": wave.get("target", 0),
            "planned": wave.get("planned", 0),
            "attempted": wave.get("attempted", 0),
            "committed": wave.get("committed", 0),
            "deferred": wave.get("deferred", 0),
            "unattempted": wave.get("unattempted", 0),
            "results": wave.get("results") or {},
            "reasons": wave.get("reasons") or [],
            "warnings": wave.get("warnings") or [],
            "elapsed_sec": wave.get("elapsed_sec", 0),
            "business_result": business.get("status") or "missing",
        })
    return out


def failures(report: Dict[str, Any]) -> Dict[str, Any]:
    """失败分类：逐条的原因码与波次级原因码分开记，合起来才知道缺口长什么样。"""
    counts: Counter = Counter()
    waves_for: Dict[str, set] = defaultdict(set)
    examples: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    meta: Dict[str, Dict[str, Any]] = {}

    for row in report.get("exceptions") or []:
        if not isinstance(row, dict):
            continue
        result = str(row.get("result") or "")
        reason = str(row.get("reason") or "")
        key = reason or ("result:%s" % result if result else "unknown")
        counts[key] += 1
        waves_for[key].add(str(row.get("wave") or ""))
        if key not in meta:
            meta[key] = _classify(reason, result)
            meta[key]["kind"] = "exception"
        if len(examples[key]) < MAX_EXAMPLES:
            examples[key].append({
                "wave": row.get("wave"), "channel": row.get("channel"),
                "action": row.get("action"), "result": result,
                "error": str(row.get("error") or "")[:160],
            })

    wave_counts: Counter = Counter()
    for wave in report.get("waves") or []:
        if not isinstance(wave, dict):
            continue
        for reason in wave.get("reasons") or []:
            key = str(reason)
            wave_counts[key] += 1
            waves_for[key].add(str(wave.get("wave") or ""))
            if key not in meta:
                row = _classify(key, "")
                row["kind"] = "wave"
                meta[key] = row

    rows = []
    for key in sorted(set(counts) | set(wave_counts)):
        rows.append({
            "reason": key,
            "count": counts.get(key, 0),
            "wave_hits": wave_counts.get(key, 0),
            "waves": sorted(w for w in waves_for.get(key, set()) if w),
            "stage": meta.get(key, {}).get("stage", "unclassified"),
            "category": meta.get(key, {}).get("category", "unregistered"),
            "classified": bool(meta.get(key, {}).get("classified")),
            "kind": meta.get(key, {}).get("kind", "exception"),
            "examples": examples.get(key, []),
        })

    by_category: Counter = Counter()
    for row in rows:
        by_category[row["category"]] += row["count"] + row["wave_hits"]
    return {
        "rows": rows,
        "by_category": dict(sorted(by_category.items())),
        # 有原因码但目录里查不到，才是分类缺口；用结果状态兜底的行不算。
        "unclassified": [row["reason"] for row in rows
                         if not row["classified"] and not row["reason"].startswith("result:")],
        "unregistered": [row["reason"] for row in rows if row["category"] == "unregistered"],
        "total_exceptions": sum(counts.values()),
        "note": "分类沿用 policy_lifecycle.CATALOG；没登记的代码不猜类别。",
    }


def business(report: Dict[str, Any]) -> Dict[str, Any]:
    """业务读数：直接带过独立观察的比对结果，不拿 committed 顶替。"""
    got = report.get("business_outcomes")
    block = got if isinstance(got, dict) else {"status": "not_included", "metrics": {}}
    return {
        "status": block.get("status") or "not_included",
        "attribution": block.get("attribution") or "not_claimed",
        "metrics": block.get("metrics") or {},
        "note": block.get("note") or "",
        "readings_gap": block.get("status") not in ("valid", "ok", "PASS"),
    }


def open_items(report: Dict[str, Any], failure_block: Dict[str, Any],
               business_block: Dict[str, Any]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []

    unregistered = failure_block.get("unregistered") or []
    if unregistered:
        items.append({
            "id": "unregistered-reason-codes",
            "kind": "classification_gap",
            "detail": "原因码不在 policy_lifecycle.CATALOG，复盘无法归因：%s"
                      % "、".join(unregistered),
            "evidence": "failures.unregistered",
        })

    engine = [str(wave.get("wave")) for wave in report.get("waves") or []
              if isinstance(wave, dict) and not wave.get("ok")]
    if engine:
        items.append({
            "id": "engine-errors",
            "kind": "engine_error",
            "detail": "这些波次 ok=false：%s；按事故回填 incidents.jsonl，不重试" % "、".join(engine),
            "evidence": "waves[].ok",
        })

    if report.get("errors"):
        items.append({
            "id": "unreadable-wave-files",
            "kind": "data_integrity",
            "detail": "%d 个波次文件无法解析：%s" % (
                len(report["errors"]),
                "；".join(str(item.get("path")) for item in report["errors"][:MAX_EXAMPLES])),
            "evidence": "report.errors",
        })

    if business_block.get("readings_gap"):
        items.append({
            "id": "business-readings",
            "kind": "business_gap",
            "detail": "业务读数状态 %s：%s" % (business_block.get("status"),
                                          business_block.get("note") or "无独立观察"),
            "evidence": "business.status",
        })

    misses = ((report.get("content") or {}).get("planned_gate_misses") or {})
    if misses:
        items.append({
            "id": "content-gate-misses",
            "kind": "content_gate",
            "detail": "内容门禁未达标的波次数：%s" % json.dumps(misses, ensure_ascii=False),
            "evidence": "report.content.planned_gate_misses",
        })

    pending = ((report.get("inbox") or {}).get("latest_pending_text") or 0)
    if pending:
        items.append({
            "id": "inbox-pending-text",
            "kind": "queue_gap",
            "detail": "还有 %d 条入站消息缺正文，不能当成已回复" % pending,
            "evidence": "report.inbox.latest_pending_text",
        })

    totals = report.get("totals") or {}
    if totals.get("unattempted"):
        items.append({
            "id": "unattempted-actions",
            "kind": "capacity",
            "detail": "排程了但没尝试的动作 %d 条；要么补供给，要么下调目标" % totals["unattempted"],
            "evidence": "totals.unattempted",
        })

    if report.get("dry_run_wave_count"):
        items.append({
            "id": "dry-run-waves-excluded",
            "kind": "note",
            "detail": "%d 个 dry-run 波次未计入复盘" % report["dry_run_wave_count"],
            "evidence": "report.dry_run_wave_count",
        })
    return items


def optimizations(failure_block: Dict[str, Any], business_block: Dict[str, Any],
                  report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """优化项：每条都挂在证据上，且显式 auto_apply=False。"""
    out: List[Dict[str, Any]] = []
    categories = failure_block.get("by_category") or {}

    if failure_block.get("unregistered"):
        out.append({
            "id": "register-reason-codes",
            "proposal": "把未登记的原因码补进 policy_lifecycle.CATALOG（含阶段与类别）",
            "evidence": "failures.unregistered",
            "risk": "登记错了会把候选问题读成策略问题，需附一条真实回执样例",
        })
    if categories.get("candidate"):
        out.append({
            "id": "tighten-preparation",
            "proposal": "候选问题占比最高（%d）：先修备料与正文，不要靠加量补" % categories["candidate"],
            "evidence": "failures.by_category.candidate",
            "risk": "备料收紧会降低单波动作数，目标要同步下调",
        })
    if categories.get("capacity"):
        out.append({
            "id": "rebalance-supply",
            "proposal": "容量类缺口 %d：按渠道补供给或下调该渠道目标" % categories["capacity"],
            "evidence": "failures.by_category.capacity",
            "risk": "补供给前要确认账号额度仍够，否则只是把缺口推到配额",
        })
    if categories.get("policy"):
        out.append({
            "id": "review-policy-hits",
            "proposal": "策略类拦截 %d：用 mkt strategy lifecycle 排复审顺序，别直接放宽"
                      % categories["policy"],
            "evidence": "failures.by_category.policy",
            "risk": "命中次数不是业务贡献，放宽前要看真实业务读数",
        })
    if business_block.get("readings_gap"):
        out.append({
            "id": "record-business-observations",
            "proposal": "补一次 baseline/final 独立观察（粉丝、star、注册、激活），再谈增长结论",
            "evidence": "business.status",
            "risk": "没有观察就只能停在执行层结论，不能写进对外案例",
        })
    if (report.get("totals") or {}).get("preplanning_shortfall"):
        out.append({
            "id": "close-supply-plan-gap",
            "proposal": "计划动作数少于目标 %d：先修排程供给，再谈执行失败"
                      % report["totals"]["preplanning_shortfall"],
            "evidence": "totals.preplanning_shortfall",
            "risk": "把排程缺口和执行失败混在一起会误判引擎质量",
        })
    for row in out:
        row["auto_apply"] = False
    return out


DIGEST_EXCLUDED = ("generated_at", "digest", "supersedes")


def _digest(payload: Dict[str, Any]) -> str:
    body = {key: value for key, value in payload.items() if key not in DIGEST_EXCLUDED}
    text = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build(data_dir: Any, night: str = "", *, now: Optional[Any] = None,
          case_id: str = "", operator: str = "",
          scheduled_only: bool = False, source_paths=None) -> Dict[str, Any]:
    """读波次回执并生成复盘记录；不改队列、不改账本、不发请求。"""
    from core import cycle_report

    data_dir = Path(data_dir)
    report = cycle_report.build_report(data_dir, night=str(night or ""),
                                       scheduled_only=scheduled_only, source_paths=source_paths)
    failure_block = failures(report)
    business_block = business(report)
    items = open_items(report, failure_block, business_block)
    payload: Dict[str, Any] = {
        "schema": SCHEMA,
        "night": report.get("night"),
        "generated_at": _now(now),
        "case_id": str(case_id or ""),
        "operator": str(operator or ""),
        "source": {
            "report_schema": report.get("schema_version"),
            "waves": report.get("wave_count", 0),
            "files": report.get("source_files") or [],
            "scheduled_only": bool(scheduled_only),
        },
        "receipts": receipts(report),
        "totals": report.get("totals") or {},
        "task_outcome": report.get("task_outcome") or {},
        "failures": failure_block,
        "business": business_block,
        "open_items": items,
        "optimizations": optimizations(failure_block, business_block, report),
        "status": "attention" if items else "complete",
        "boundary": BOUNDARY,
    }
    payload["digest"] = _digest(payload)
    return payload


def default_path(data_dir: Any, night: str) -> Path:
    return Path(data_dir) / "state" / "postmortem" / ("%s.json" % night)


def write(data_dir: Any, payload: Dict[str, Any], *, out: str = "",
          overwrite: bool = False) -> Dict[str, Any]:
    """写复盘文件；已存在且 digest 不同则拒绝，除非显式 overwrite。"""
    target = Path(out) if out else default_path(data_dir, str(payload.get("night") or "unknown"))
    target.parent.mkdir(parents=True, exist_ok=True)
    record = dict(payload)
    # 写入前重算一次：调用方改过字段（例如补 case_id）时 digest 必须跟着变，
    # 否则文件内容与 digest 对不上，后续复盘无法判断是否同一份。
    record["digest"] = _digest(record)
    previous = None
    if target.is_file():
        try:
            previous = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
        same = isinstance(previous, dict) and previous.get("digest") == record["digest"]
        if not same and not overwrite:
            raise ValueError(
                "%s 已存在且内容不同；复盘不覆盖：确认要点 --force（会记下 supersedes）" % target)
    if previous and previous.get("digest") and previous.get("digest") != record["digest"]:
        record["supersedes"] = {"path": str(target), "digest": previous.get("digest")}
    text = json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    return {"ok": True, "path": str(target), "digest": record.get("digest"),
            "status": record.get("status"), "open_items": len(record.get("open_items") or []),
            "optimizations": len(record.get("optimizations") or []),
            "read_only_except_this_file": True}


def render(payload: Dict[str, Any]) -> str:
    totals = payload.get("totals") or {}
    lines = ["复盘 %s：%d 波，目标 %s / 排程 %s / 尝试 %s / committed %s"
             % (payload.get("night"), len(payload.get("receipts") or []),
                totals.get("target", 0), totals.get("planned", 0),
                totals.get("attempted", 0), totals.get("committed", 0))]
    if payload.get("case_id"):
        lines.append("  案例：%s" % payload["case_id"])
    failures_block = payload.get("failures") or {}
    if failures_block.get("rows"):
        lines.append("  失败分类：")
        for row in failures_block["rows"]:
            flag = "" if row.get("classified") else "（未登记）"
            lines.append("    %-28s 逐条 %3d / 波次 %2d  [%s/%s]%s"
                         % (row["reason"], row["count"], row["wave_hits"],
                            row["stage"], row["category"], flag))
    business_block = payload.get("business") or {}
    lines.append("  业务读数：%s（attribution=%s）"
                 % (business_block.get("status"), business_block.get("attribution")))
    if business_block.get("note"):
        lines.append("    %s" % business_block["note"])
    items = payload.get("open_items") or []
    lines.append("  未决项：%d" % len(items))
    for item in items:
        lines.append("    - [%s] %s" % (item["kind"], item["detail"]))
    proposals = payload.get("optimizations") or []
    lines.append("  优化项（提议，未自动执行）：%d" % len(proposals))
    for row in proposals:
        lines.append("    - %s（风险：%s）" % (row["proposal"], row["risk"]))
    lines.append("\n边界：%s" % payload.get("boundary", BOUNDARY))
    return "\n".join(lines)
