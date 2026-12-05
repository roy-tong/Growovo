#!/usr/bin/env python3
"""抖音渠道 —— 官方 douyin-open-cli（开放平台扫码授权，官方 OpenAPI）。

验证等级：
  auth status / video list / comment list / search   读原语（本机 CLI 1.0.3 实测）
  video publish / comment create / comment reply     写原语 UNVERIFIED，首跑需人工校准

与浏览器渠道的差别：这是抖音开放平台的官方命令行通道，不是 CDP/WebBridge。
登录态由 douyin-open-cli 管理（扫码，1 天有效），本模块不读、不存 token；
二维码只交给发起登录的人。写操作必须显式 ``--yes``；``--dry-run`` 只做本地
预览，不证明服务端接受。超时或 ``WRITE_OUTCOME_UNKNOWN`` 结果未知，先回读
（video list / comment list），绝不自动重试写入。

风控边界（来自 docs/playbooks/国内/douyin.md 与 platform_risk）：
  - 未报备商业合作、站外导流、AIGC 未标识都是限流/处罚信号；发布前人工确认
  - 标题 ≤1000 字符（官方 video.publish text max_len）；评论不设自造上限
  - 写动作必须逐条确认目标与正文；``--yes`` 是执行开关，不代替用户确认
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from core.evidence import log
from core.gates import GateError, check_content
from core.ledger import Ledger
from core.safety import pause_file
from core.throttle import Throttle

DATA = Path(__file__).resolve().parents[1] / "data"
BIN = "douyin-open-cli"
STATUS = "UNVERIFIED"
TITLE_MAX = 1000  # 官方 video.publish：text max_len=1000

# 这些错误在发送前就能确定失败（未上传/未投稿），不是「结果未知」。
_NO_SEND_CODES = {
    "AUTH_REQUIRED", "PERMISSION_DENIED", "SCOPE_MISSING", "SCOPE_INSUFFICIENT",
    "INVALID_ARGUMENT", "INVALID_REQUEST", "NOT_FOUND", "UNSUPPORTED",
}


class DouyinError(RuntimeError):
    """抖音 CLI 调用失败（确定未产生外部写入）。"""


class DouyinAuthRequired(DouyinError):
    """本地没有可用登录态或授权范围不足。"""


class DouyinRejected(DouyinError):
    """服务端在发送前明确拒绝，可以安全重试修正后的请求。"""


class DouyinOutcomeUnknown(DouyinError):
    """写操作已发出但结果未知：先回读，禁止自动重试。"""


def cli_path() -> str:
    """解析本次任务固定使用的 douyin-open-cli 安装。"""
    override = str(os.environ.get("DOUYIN_OPEN_CLI_BIN") or "").strip()
    if override:
        return override
    found = shutil.which(BIN)
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / BIN
    if fallback.is_file():
        return str(fallback)
    raise DouyinError(
        "找不到 douyin-open-cli：按官方安装指南安装，或设置 DOUYIN_OPEN_CLI_BIN 指向已安装的二进制")


def _run(args, *, timeout=60, write=False):
    """执行一条 CLI 命令并解析统一 JSON 信封；stdout 只放业务结果。"""
    binary = cli_path()
    try:
        proc = subprocess.run(
            [binary, *[str(a) for a in args]],
            capture_output=True, text=True, timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise DouyinError(f"douyin-open-cli 不可执行：{binary}") from exc
    except subprocess.TimeoutExpired as exc:
        if write:
            raise DouyinOutcomeUnknown(
                f"douyin-open-cli 超时（{timeout}s）：写入结果未知，先回读，不要重试") from exc
        raise DouyinError(f"douyin-open-cli 超时（{timeout}s）") from exc
    except OSError as exc:
        raise DouyinError(f"douyin-open-cli 启动失败：{exc}") from exc

    payload = None
    if proc.stdout.strip():
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            payload = None
    ok = isinstance(payload, dict) and payload.get("ok") is not False
    if proc.returncode != 0 or not ok:
        error = (payload or {}).get("error") or {}
        code = str(error.get("code") or "").strip().upper()
        detail = str(error.get("message") or proc.stderr.strip() or f"exit {proc.returncode}")
        if code == "AUTH_REQUIRED":
            raise DouyinAuthRequired(detail)
        if code == "WRITE_OUTCOME_UNKNOWN":
            raise DouyinOutcomeUnknown(detail)
        if code in _NO_SEND_CODES:
            raise DouyinRejected(f"{code}: {detail}" if code else detail)
        if write:
            raise DouyinOutcomeUnknown(
                f"CLI 未返回可确认回执（exit {proc.returncode}）：写入结果未知，先回读")
        raise DouyinError(f"{code}: {detail}" if code else detail)
    if payload is None:
        # 读操作返回了非 JSON：保留原文，让调用方判断，不伪造结构。
        return {"raw": proc.stdout.strip()}
    return payload.get("data") or {}


def _first_id(payload, keys=("video_id", "item_id", "aweme_id", "comment_id", "commentId", "itemId")):
    """从响应里取第一个可用 ID；取不到返回空字符串，不编造。"""
    if not isinstance(payload, dict):
        return ""
    for key in keys:
        value = payload.get(key)
        if value not in (None, "", 0):
            return str(value)
    for value in payload.values():
        if isinstance(value, dict):
            got = _first_id(value, keys)
            if got:
                return got
    return ""


def _log_id(payload):
    """从 http_responses 里取平台 LogID；拿不到就留空。"""
    if not isinstance(payload, dict):
        return ""
    responses = payload.get("http_responses") or []
    if isinstance(responses, dict):
        responses = [responses]
    for row in responses:
        if not isinstance(row, dict):
            continue
        headers = row.get("headers") or {}
        for key, value in headers.items():
            if str(key).lower() == "x-tt-logid":
                return str(value)
    return ""


# ---------------------------------------------------------------- 读原语

def auth_status():
    """登录态、授权范围与是否需要重新扫码。只读。"""
    data = _run(["auth", "status"], timeout=30)
    return {
        "logged_in": bool(data.get("logged_in")),
        "credential_status": str(data.get("credential_status") or ""),
        "missing_scopes": [str(x) for x in data.get("missing_scopes") or []],
        "reauthorization_required": bool(data.get("reauthorization_required")),
        "reauthorization_reason": str(data.get("reauthorization_reason") or ""),
        "required_scopes": [str(x) for x in data.get("required_scopes") or []],
    }


def auth_begin():
    """生成登录二维码（非阻塞）；把 qr_image_path 直接展示给扫码的人。"""
    data = _run(["auth", "login", "--begin"], timeout=60)
    return {
        "status": str(data.get("status") or ""),
        "qr_image_path": str(data.get("qr_image_path") or ""),
        "expires_in_seconds": data.get("expires_in_seconds"),
        "retry_after_seconds": data.get("retry_after_seconds"),
        "detail": str(data.get("detail") or ""),
    }


def auth_complete():
    """用户扫码确认后收尾；仍 pending 时按 retry_after_seconds 等待。"""
    data = _run(["auth", "login", "--complete"], timeout=120)
    return {
        "status": str(data.get("status") or ""),
        "retry_after_seconds": data.get("retry_after_seconds"),
        "detail": str(data.get("detail") or ""),
    }


def auth_logout():
    """退出并删除本地登录态。"""
    return _run(["auth", "logout"], timeout=30, write=True)


def search(query, *, limit=10, sort_type=0, publish_time=0, out=None, log=log):
    """V3 综合搜索（只读）；结果同时写 JSON 文件。"""
    data = _run([
        "search", "all", "--keyword", str(query),
        "--count", str(int(limit)), "--sort-type", str(int(sort_type)),
        "--publish-time", str(int(publish_time)),
    ], timeout=60)
    target = Path(out) if out else (DATA / "douyin-search.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"query": str(query), "data": data},
                                 ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"抖音搜索「{query}」→ {target}")
    return data


def video_list(*, count=20, out=None):
    """查询自己已发布的作品（只读）。"""
    data = _run(["video", "list", "--count", str(int(count))], timeout=60)
    if out:
        target = Path(out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def comment_list(video_id, *, page_size=20, page_token="0", out=None):
    """查询作品评论（只读，串行翻页）。"""
    data = _run([
        "comment", "list", "--video-id", str(video_id),
        "--page-size", str(int(page_size)), "--page-token", str(page_token),
    ], timeout=60)
    if out:
        target = Path(out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


# ---------------------------------------------------------------- 写原语

def _video_source(target):
    """publish 的 target：本地视频文件，或 video_id:<加密媒体ID>（先上传）。"""
    raw = str(target or "").strip()
    if raw.startswith("video_id:"):
        media_id = raw.split(":", 1)[1].strip()
        if not media_id:
            raise DouyinError("video_id: 后缺少加密媒体 ID")
        return {"video_id": media_id}
    path = Path(raw).expanduser()
    if not raw or not path.is_file():
        raise DouyinError(
            f"投稿视频文件不存在：{raw or '（空）'}；target 用本地文件路径或 video_id:<加密媒体ID>")
    if path.stat().st_size <= 0:
        raise DouyinError(f"投稿视频文件为空：{path}")
    return {"file": str(path.resolve())}


def _video_id_from_target(target):
    """reply 的 target：视频 ID 或抖音视频链接。"""
    raw = str(target or "").strip()
    for prefix in ("video_id:", "video:"):
        if raw.startswith(prefix):
            raw = raw.split(":", 1)[1].strip()
    if raw.startswith("http"):
        match = re.search(r"/(?:video|note)/(\d+)", raw)
        if match:
            return match.group(1)
        raise DouyinError(f"抖音视频链接里找不到视频 ID：{target}")
    if raw.isdigit():
        return raw
    raise DouyinError(f"抖音评论目标应为视频 ID 或 https://www.douyin.com/video/<id>：{target}")


def _finish(ledger, rec, result, detail, *, submitted, ref="", payload=None):
    """账本终态：submitted 只表示平台受理，不表示审核通过或公开可见。"""
    log_id = _log_id(payload or {})
    rec.update(result=result, detail=detail, ref=ref, submitted=bool(submitted),
               execution_mode="official_cli", log_id=log_id)
    ledger.append(
        channel=rec["channel"], action=rec["action"], target=rec["target"],
        result=result, transport=rec["transport"], campaign=rec.get("campaign"),
        evidence=log_id, ref=ref, detail=detail, submitted=bool(submitted),
        execution_mode="official_cli", log_id=log_id,
    )
    return rec


def _account_ready():
    """真实发送前的登录态与授权范围预检；dry-run 不要求登录。"""
    try:
        state = auth_status()
    except DouyinAuthRequired as exc:
        return f"抖音未登录：{exc}；先运行 `mkt douyin auth --begin` 扫码（1 天有效）"
    except DouyinError as exc:
        return f"抖音登录态检查失败：{exc}"
    if not state["logged_in"]:
        return "抖音未登录或登录态已过期：先运行 `mkt douyin auth --begin` 扫码（1 天有效）"
    if state["missing_scopes"]:
        return ("抖音授权范围不足：缺少 " + "、".join(state["missing_scopes"][:6])
                + "；重新扫码授权后再试")
    return ""


def publish(title, *, target="", go=False, campaign="", ledger=None, data_dir=None,
            log=log, account=""):
    """视频投稿（video publish）。dry-run 只做本地预览，不请求平台。"""
    text = str(title or "").strip()
    data = Path(data_dir or DATA)
    ledger = ledger or Ledger(data / "ledger.jsonl")
    rec = {"channel": "douyin", "action": "publish", "campaign": campaign or "",
           "target": str(target or ""), "transport": "douyin-cli"}
    try:
        check_content(text, max_len=TITLE_MAX, label="抖音投稿标题")
        source = _video_source(target)
    except (GateError, DouyinError) as exc:
        return _finish(ledger, rec, "rejected", str(exc), submitted=False)
    if pause_file(data).exists():
        return _finish(ledger, rec, "rejected",
                       "全局暂停中（mkt pause --off 恢复）——写操作拒跑", submitted=False)
    dry_run = not go
    if not dry_run:
        blocker = _account_ready()
        if blocker:
            return _finish(ledger, rec, "rejected", blocker, submitted=False)
        try:
            Throttle(data / "state", account=account, strict=True).reserve(
                "douyin", "publish", 1)
        except Exception as exc:
            return _finish(ledger, rec, "rejected", f"日预算门禁: {exc}", submitted=False)

    args = ["video", "publish", "--title", text]
    if "video_id" in source:
        args += ["--video-id", source["video_id"]]
    else:
        args += ["--file", source["file"]]
    args.append("--dry-run" if dry_run else "--yes")
    payload = None
    try:
        payload = _run(args, timeout=600, write=not dry_run)
    except DouyinAuthRequired as exc:
        return _finish(ledger, rec, "rejected",
                       f"抖音登录态失效：{exc}；先 `mkt douyin auth --begin`", submitted=False)
    except DouyinRejected as exc:
        return _finish(ledger, rec, "failed", f"平台拒绝（未投稿）：{exc}", submitted=False)
    except DouyinOutcomeUnknown as exc:
        return _finish(ledger, rec, "indeterminate",
                       f"写入结果未知：{exc}；先 `mkt douyin videos` 回读，不要重试",
                       submitted=True)
    except DouyinError as exc:
        return _finish(ledger, rec, "failed", f"CLI 调用失败（未投稿）：{exc}", submitted=False)
    if dry_run:
        return _finish(ledger, rec, "dry-run",
                       "官方 CLI 本地预览：未上传、未投稿", submitted=False, payload=payload)
    ref = _first_id(payload)
    return _finish(
        ledger, rec, "committed",
        "投稿已提交；审核与公开可见性未确认，用 `mkt douyin videos` 回读",
        submitted=True, ref=ref, payload=payload)


def reply(text, *, target="", comment_id=None, go=False, campaign="", ledger=None,
          data_dir=None, log=log, account=""):
    """评论：无 comment_id 时创建一级评论，有则回复该评论。"""
    body = str(text or "").strip()
    data = Path(data_dir or DATA)
    ledger = ledger or Ledger(data / "ledger.jsonl")
    rec = {"channel": "douyin", "action": "reply", "campaign": campaign or "",
           "target": str(target or ""), "transport": "douyin-cli"}
    try:
        check_content(body, label="抖音评论正文")
        video_id = _video_id_from_target(target)
    except (GateError, DouyinError) as exc:
        return _finish(ledger, rec, "rejected", str(exc), submitted=False)
    if comment_id not in (None, ""):
        try:
            if int(comment_id) <= 0:
                raise ValueError
        except (TypeError, ValueError):
            return _finish(ledger, rec, "rejected",
                           f"comment-id 必须是正整数：{comment_id!r}", submitted=False)
    if pause_file(data).exists():
        return _finish(ledger, rec, "rejected",
                       "全局暂停中（mkt pause --off 恢复）——写操作拒跑", submitted=False)
    dry_run = not go
    if not dry_run:
        blocker = _account_ready()
        if blocker:
            return _finish(ledger, rec, "rejected", blocker, submitted=False)
        try:
            Throttle(data / "state", account=account, strict=True).reserve(
                "douyin", "reply", 1)
        except Exception as exc:
            return _finish(ledger, rec, "rejected", f"日预算门禁: {exc}", submitted=False)

    args = ["comment", "reply" if comment_id not in (None, "") else "create",
            "--video-id", video_id, "--text", body]
    if comment_id not in (None, ""):
        args += ["--comment-id", str(comment_id)]
    args.append("--dry-run" if dry_run else "--yes")
    try:
        payload = _run(args, timeout=120, write=not dry_run)
    except DouyinAuthRequired as exc:
        return _finish(ledger, rec, "rejected",
                       f"抖音登录态失效：{exc}；先 `mkt douyin auth --begin`", submitted=False)
    except DouyinRejected as exc:
        return _finish(ledger, rec, "failed", f"平台拒绝（未提交评论）：{exc}", submitted=False)
    except DouyinOutcomeUnknown as exc:
        return _finish(ledger, rec, "indeterminate",
                       f"评论结果未知：{exc}；先 `mkt douyin comments --video-id {video_id}` 回读，不要重试",
                       submitted=True)
    except DouyinError as exc:
        return _finish(ledger, rec, "failed", f"CLI 调用失败（未提交评论）：{exc}",
                       submitted=False)
    if dry_run:
        return _finish(ledger, rec, "dry-run",
                       "官方 CLI 本地预览：未提交评论", submitted=False, payload=payload)
    ref = _first_id(payload, keys=("comment_id", "commentId", "reply_id", "replyId"))
    return _finish(
        ledger, rec, "committed",
        "评论已提交；审核与公开可见性未确认，用 `mkt douyin comments` 回读",
        submitted=True, ref=ref, payload=payload)
