#!/usr/bin/env python3
"""Playbook：把平台日常运营从“单条动作”提升为可审核的工作闭环。

第一个 Playbook 是 GitHub Inbox Operations：
  读取授权的 GitHub issue/PR
  → 规则分流（bug / question / feature / PR / security / triage）
  → 生成可复核的 triage 计划
  → 人工或 Agent 提供候选回复
  → 构建标准队列（仍需 plan 审批 + dry-run + queue runner）
  → 由统一写路径执行并在目标平台回读

本模块只读写本地计划/队列，不直接发送任何消息。所有发送仍由 mkt queue run 的
Gate、暂停闸、日预算、人审和账本执行；不能绕过现有安全边界。

证据地位提醒（2026-11-03）：GitHub Inbox 是"第一个写进代码的 playbook"，不是
"第一个被证据支持的 playbook"。Askovo 同日的客户研究（1,699 条公开讨论、50 条
入库证据）里没有一条维护者抱怨 issue/PR 分诊负担——这个痛点目前是假设。首个有
语料支持的执行路径是 Reddit 意图信号（docs/playbooks/战术/）。本模块保留可用，
但在拿到真实客户样本前不应作为对外主打能力宣传。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from core.queue import lint_queue

SCHEMA_VERSION = "1.0"
_PLAYBOOK = "github-inbox"
_NAME_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
_SECURITY_RE = re.compile(
    r"\b(security|vulnerab|exploit|cve-|credential|secret leak|data leak|"
    r"unauthori[sz]ed access|rce|xss|csrf)\b", re.I)
_QUESTION_RE = re.compile(
    r"(\?|？|\bhow\b|\bwhat\b|\bwhy\b|\bcan i\b|\bhelp\b|怎么|如何|为什么|是否|请问)",
    re.I)
_BUG_LABELS = {"bug", "regression", "defect", "crash"}
_FEATURE_LABELS = {"enhancement", "feature", "feature-request", "improvement"}


def _clean(value, limit=1200):
    return str(value or "").replace("\x00", "").strip()[:limit]


def _labels(row):
    return {str(x).strip().lower() for x in (row.get("labels") or []) if str(x).strip()}


def _priority(row, default="P2"):
    age = row.get("age_days")
    try:
        age = int(age)
    except (TypeError, ValueError):
        age = None
    if row.get("zero_reply") and age is not None and age >= 7:
        return "P0"
    if row.get("zero_reply") or (age is not None and age >= 3):
        return "P1"
    return default


def triage_github_inbox(rows, repo):
    """对 GitHub issue/PR 行做确定性分流；不生成最终回复文本。

    disposition:
      reply_candidate  可以进入候选回复（仍需排队审批）
      review            PR/需要代码审查，交给人
      escalate         安全、敏感或权限问题，不公开自动回复
      triage_only       仅记录，暂不回复
    """
    if not _NAME_RE.match(str(repo or "").strip()):
        raise ValueError("repo 应为 owner/repo")
    if not isinstance(rows, list):
        raise ValueError("rows 必须是数组")
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            number = int(row.get("n"))
        except (TypeError, ValueError):
            continue
        title = _clean(row.get("title"), 200)
        body = _clean(row.get("body"))
        labels = _labels(row)
        kind = "PR" if str(row.get("kind", "")).upper() == "PR" else "issue"
        blob = f"{title}\n{body}"
        if _SECURITY_RE.search(blob) or labels.intersection({"security", "vulnerability"}):
            disposition, action = "escalate", "按 SECURITY.md 私下处理，不公开自动回复"
            default_priority = "P0"
        elif kind == "PR":
            disposition, action = "review", "人工审查代码与测试，再决定评论"
            default_priority = "P1"
        elif labels.intersection(_BUG_LABELS):
            disposition, action = "reply_candidate", "先复现或要求最小复现，再给出状态"
            default_priority = "P1"
        elif labels.intersection(_FEATURE_LABELS):
            disposition, action = "reply_candidate", "确认场景与替代方案，不做未承诺的路线图承诺"
            default_priority = "P2"
        elif _QUESTION_RE.search(blob):
            disposition, action = "reply_candidate", "引用文档/已知限制，回答问题"
            default_priority = "P1"
        else:
            disposition, action = "triage_only", "补充标签或等待更多信息"
            default_priority = "P2"
        priority = "P0" if disposition == "escalate" else _priority(row, default_priority)
        items.append({
            "id": f"gh-{number}",
            "number": number,
            "kind": kind,
            "title": title,
            "author": _clean(row.get("author"), 80),
            "labels": sorted(labels),
            "created": _clean(row.get("created"), 30),
            "age_days": row.get("age_days"),
            "zero_reply": bool(row.get("zero_reply")),
            "url": _clean(row.get("url"), 300),
            "disposition": disposition,
            "priority": priority,
            "suggested_action": action,
            "draft_required": disposition == "reply_candidate",
            "draft_status": "missing" if disposition == "reply_candidate" else "not_required",
        })
    items.sort(key=lambda x: (x["priority"], -(x["age_days"] or 0), x["number"]))
    counts = {}
    for item in items:
        counts[item["disposition"]] = counts.get(item["disposition"], 0) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "growovo.playbook.plan",
        "playbook": _PLAYBOOK,
        "repo": repo,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "counts": counts,
        "items": items,
    }


def plan_path(data_dir, campaign):
    return Path(data_dir) / "playbooks" / _PLAYBOOK / f"{campaign}.json"


def save_plan(data_dir, plan, *, campaign):
    if not str(campaign or "").strip():
        raise ValueError("campaign 不能为空（计划必须能归属）")
    plan = dict(plan)
    plan["campaign"] = campaign
    path = plan_path(data_dir, campaign)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return plan, path


def load_drafts(path):
    """读取候选回复：{id|number: body} 或 {drafts:[{id,body}, ...]}。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("drafts"), (dict, list)):
        data = data["drafts"]
    if isinstance(data, list):
        pairs = []
        for row in data:
            if isinstance(row, dict) and row.get("id") is not None:
                pairs.append((row.get("id"), row.get("body")))
    elif isinstance(data, dict):
        pairs = list(data.items())
    else:
        raise ValueError("drafts 必须是对象映射或 {drafts:[...]}")
    out = {}
    for key, value in pairs:
        raw = str(key).strip()
        if raw.startswith("gh-"):
            raw = raw[3:]
        try:
            number = int(raw)
        except ValueError:
            continue
        body = str(value or "").strip()
        if body:
            out[number] = body
    return out


def build_reply_queue(plan, drafts, out_path, *, force=False):
    """只把 reply_candidate 且有草稿的项变成标准队列；不发送。"""
    repo = plan.get("repo")
    if not _NAME_RE.match(str(repo or "")):
        return None, ["计划缺少合法 repo"], {}
    campaign = str(plan.get("campaign") or "").strip()
    if not campaign:
        return None, ["计划缺少 campaign"], {}
    out_path = Path(out_path)
    if out_path.exists() and not force:
        return None, [f"{out_path} 已存在（加 --force 覆盖）"], {}
    items, missing, ignored = [], [], []
    for item in plan.get("items") or []:
        if item.get("disposition") != "reply_candidate":
            if item.get("number") in drafts:
                ignored.append(item.get("number"))
            continue
        body = drafts.get(item.get("number"))
        if not body:
            missing.append(item.get("number"))
            continue
        items.append({
            "id": item["id"],
            "target": f"issue:{repo}#{item['number']}",
            "body": body,
            "title_ref": item.get("title", ""),
        })
    if not items:
        return None, ["没有可入队的回复草稿（reply_candidate 为空或全部缺草稿）"], {
            "missing": missing, "ignored": ignored}
    queue = {
        "campaign": campaign,
        "channel": "github",
        "action": "reply",
        "playbook": _PLAYBOOK,
        "items": items,
    }
    errs = lint_queue(queue, path=out_path)
    if errs:
        return None, errs, {"missing": missing, "ignored": ignored}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(queue, ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")
    return queue, [], {
        "missing": missing,
        "ignored": ignored,
        "items": len(items),
    }


def render_markdown(plan):
    lines = [
        f"# GitHub Inbox Playbook · {plan.get('repo')}",
        "",
        f"- campaign：`{plan.get('campaign') or '未指定'}`",
        f"- 生成时间：{plan.get('generated_at')}",
        f"- 分流：{json.dumps(plan.get('counts') or {}, ensure_ascii=False)}",
        "",
        "| 优先级 | 事项 | 类型 | 分流 | 建议 | 草稿 |",
        "|---|---|---|---|---|---|",
    ]
    for item in plan.get("items") or []:
        lines.append(
            "| {p} | #{n} {title} | {k} | {d} | {a} | {s} |".format(
                p=item.get("priority", ""), n=item.get("number", ""),
                title=str(item.get("title", "")).replace("|", "\\|"),
                k=item.get("kind", ""), d=item.get("disposition", ""),
                a=str(item.get("suggested_action", "")).replace("|", "\\|"),
                s=item.get("draft_status", "")))
    lines += [
        "",
        "下一步：为 `reply_candidate` 提供候选回复 JSON，再构建队列；",
        "队列仍需 `mkt plan approve`、dry-run 和 `mkt queue run --go`。",
        "本 Playbook 不会自动发送，也不会自动修改 issue 标签。",
        "",
    ]
    return "\n".join(lines)

# ---------------------------------------------------------------------------
# Playbook 注册表：以前只有 github-inbox 一个，现在把 Reddit 意图信号战术也做成对象。
# 结构是数据，不是流程——执行仍走 mkt intent 与 mkt queue 两条既有路径。
# ---------------------------------------------------------------------------
PLAYBOOKS: Dict[str, Dict[str, Any]] = {
    "xiaohongshu-daily-two": {
        "name": "小红书每天两篇：快速涨粉与完整场景产品",
        "channel": "xiaohongshu",
        "status": "proposed",
        "evidence": "2026-11-05用户指定；经验研究形成试验候选，尚无本账号对照结果",
        "caution": "策略注册不等于发布授权或平台允许；互动领取A须核实适用性，不自动执行；收入非北极星",
        "steps": ["核对粉丝基线与账号条件", "7份母材料生成14篇不同切口", "A互动领取/B公开弱CTA/C首次任务协助分组",
                  "完整场景产品验收", "经既有授权路径发布并回读", "观察净增粉丝、取关、真实使用与自愿推荐"],
        "quota": {"posts_per_day_min": 2, "posts_per_week_min": 14},
        "primary_metric": "net_followers_7d_14d",
        "guide": "docs/playbooks/战术/xiaohongshu-daily-two.md",
        "strategy_file": "docs/playbooks/战术/xiaohongshu-daily-two.json",
        "auto_execute": False,
    },
    "github-inbox": {
        "name": "GitHub Inbox 分流",
        "channel": "github",
        "evidence": "自家交付链数据（77 次提交 → 30 次合并）",
        "status": "usable",
        "steps": ["读授权仓库的 issue/PR", "规则分流（bug/question/feature/PR/security）",
                  "生成可复核的 triage 计划", "人写候选回复", "建队列（仍需审批）", "回读确认"],
        "caution": ("客户研究里没有维护者抱怨 issue 分诊负担的样本（1699 条筛选、50 条入库），"
                    "这个痛点是假设，不是需求；对外宣传前先拿到真实客户样本"),
    },
    "reddit-intent": {
        "name": "Reddit 意图信号四周",
        "channel": "reddit",
        "evidence": "自家 r/SaaS 判 AI 删帖事故 + 四周演练（被删率 19% → 判不通）",
        "status": "usable",
        "steps": ["第 0 周：账号门槛、目标 sub、信号词典",
                  "第 1 周：居民期，只答问题不提产品",
                  "第 2 周：≥20 条有效触达（最多 2 条带产品且披露）",
                  "第 3 周：只跟进，不加新量",
                  "第 4 周：三选一判定（通/不确定/不通）"],
        "quota": {"actions_per_week": 20, "min_sample": 40, "deleted_max": 0.15,
                  "response_pass": 0.10, "response_maybe": 0.03},
        "caution": "AI 生成正文会被 AutoModerator 直接拦；被删不要重发",
    },
    "x-reply-guy": {
        "name": "X 高价值回帖四周",
        "channel": "x",
        "evidence": ("自家实测（2026-11）：回帖触达明显大于原创帖；"
                     "外部追踪 300 个小账号 84% 靠回帖涨到一万粉（teract.ai）；"
                     "X 开源算法回复权重约 9 倍于点赞"),
        "status": "usable",
        "steps": ["第 1 周：建 10-15 个目标账号清单（自己粉丝量 5-20 倍），开通知",
                  "第 2 周：每天 15-20 条高质量回复，只回 30 分钟内、回复数少于 20 的帖子",
                  "第 3 周：不加新量，把回应过的人跟完",
                  "第 4 周：三选一判定（继续/调参/停），人判不自动判"],
        "quota": {"daily_min": 15, "daily_cap": 20, "per_target_daily_max": 2,
                  "per_hour_max": 20, "reply_within_minutes": 30,
                  "skip_if_post_replies_over": 20, "min_sample": 80,
                  "deleted_max": 0.15, "response_pass": 0.10, "response_maybe": 0.03},
        "primary_metric": "profile_visits_per_week",
        "guide": "docs/playbooks/战术/x-reply-guy-4周.md",
        "registry": "core/tactics.py",
        "auto_execute": False,
        "caution": "回复永不放外链；手写为主，X 反对自动化，批量脚本回复是封号路径",
    },
}


def list_playbooks() -> List[Dict[str, Any]]:
    """列出可用的 playbook（含证据状态与风险提示）。"""
    return [{"id": k, **v} for k, v in PLAYBOOKS.items()]


def playbook_spec(name: str) -> Optional[Dict[str, Any]]:
    spec = PLAYBOOKS.get(name)
    return {"id": name, **spec} if spec else None
