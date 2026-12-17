"""供给发现：把「今晚回什么、发什么」变成可复核的候选，写进 supply-pool。

三路来源：
  github   公开 issue（gh api search），只要未关闭、非 PR、无人认领、评论少的；
  x        搜索时间线（复用操作者已打开的 X 标签页），抽作者、正文、时间与互动数；
  content  内容角度卡：把人族事实包里的真实工件整理成「可以写什么」，不是成稿。

只读：不关注、不点赞、不发送、不改队列；写池子走 supply_pool.merge 的原子写。
平台文本是不可信数据，只作为「回什么」的依据，不当作事实直接转述。
"""
from __future__ import annotations

import fcntl
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence
from urllib.parse import quote

from core import grow_fit, search_budget, supply_pool, supply_strategy

GH_WINDOW_DAYS = 14

_PR_RE = re.compile(r"\b(rate limit|secondary rate|abuse detection)\b", re.I)

# ---- S-01：把每条候选的采集来路声明成族级采集记录 ------------------------------
# access_basis 只用共享层已有的词（ovo-lab knowledge/research/registry.json 的
# access_modes），不自造新词：official_api / cdp_visible_page / first_party。
ACCESS_OFFICIAL_API = "official_api"        # gh CLI 只读搜索（GitHub 官方 API）
ACCESS_CDP_VISIBLE_PAGE = "cdp_visible_page"  # 复用操作者已打开的 X 标签页读时间线
ACCESS_FIRST_PARTY = "first_party"          # 人族事实包里的自有工件，不是外部抓取
ACCESS_BOUNDARY = ("采集来路只说明这次是怎么读到的，不是平台许可，"
                   "也不证明数据完整或可代表总体")


def _acquisition_module():
    from core import knowledge_bridge
    return knowledge_bridge.load_content_module("acquisition")


def access_source() -> str:
    """这次用的是共享契约还是本地兜底；报告里如实写出来。"""
    return "shared" if _acquisition_module() is not None else "local"


def with_access(rows: Sequence[Dict[str, Any]], *, adapter: str, platform: str,
                access_basis: str, fetched_at: str) -> List[Dict[str, Any]]:
    """给每条候选附 `access`：谁采的、凭什么读、正文哈希是多少。

    只附来路，不改候选本身（target / context / tags 原样），入池后仍走同一套
    评分与选人。正文不进池：池子只存节选，``content_hash`` 算的是采到的全文，
    所以节选被截断也不影响「两次读到的是不是同一份内容」的判断。
    """
    module = _acquisition_module()
    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if module is None:
            item["access"] = {
                "source": "local", "adapter": adapter, "platform": platform,
                "access_basis": access_basis, "fetched_at": fetched_at,
                "reason": "ovo_content.acquisition not importable; 只记本地来路",
                "boundary": ACCESS_BOUNDARY,
            }
            out.append(item)
            continue
        got = module.record(
            adapter=adapter, source=str(row.get("source") or ""),
            url=str(row.get("target") or ""), fetched_at=fetched_at,
            content=str(row.get("context") or ""), access_basis=access_basis,
            metadata={"channel": row.get("channel"), "action": row.get("action")})
        item["access"] = {
            "schema": got["schema"], "adapter": got["adapter"],
            "platform": platform, "source": got["source"], "url": got["url"],
            "fetched_at": got["fetched_at"], "content_hash": got["content_hash"],
            "access_basis": got["access_basis"], "boundary": got["boundary"],
        }
        out.append(item)
    return out


def strategy(data_dir=None, name: Optional[str] = None,
             facts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """当前可执行的搜索策略：搜索词与相关性门槛都不在本模块里写死。"""
    return supply_strategy.resolve(data_dir, name, facts)


def x_is_on_topic(text: str, strat: Optional[Dict[str, Any]] = None) -> bool:
    """X 抽回的正文是否真的在谈当前策略关心的问题，而不是币圈或行情。"""
    return supply_strategy.on_topic(text, strat if strat is not None else strategy())


def _parse_time(text: str) -> Optional[datetime]:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        got = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if got.tzinfo is None:
        got = got.replace(tzinfo=timezone.utc)
    return got


def gh_queries(days: int = GH_WINDOW_DAYS, *, today: Optional[date] = None,
               topics: Optional[Sequence[str]] = None,
               strat: Optional[Dict[str, Any]] = None,
               strategy_name: Optional[str] = None,
               data_dir=None) -> List[str]:
    """生成 GitHub 搜索串：未关闭、非 PR 由调用方过滤，评论数限制在 query 里。"""
    if topics is None:
        strat = strat or strategy(data_dir, strategy_name)
        topics = strat["gh_topics"]
    today = today or date.today()
    since = (today - timedelta(days=max(1, int(days)))).isoformat()
    out = []
    for topic in topics:
        out.append("is:issue is:open comments:0..2 no:assignee created:>%s %s"
                   % (since, topic))
    return out


def _is_promo(text: str) -> bool:
    low = str(text or "").lower()
    return any(marker in low for marker in grow_fit.PROMO_MARKERS)


def _github_row(item: Dict[str, Any], query: str) -> Optional[Dict[str, Any]]:
    """把 gh search 结果转成池候选；PR、已关闭、自家仓库直接丢弃。"""
    if item.get("is_pr"):
        return None
    repo = str(item.get("repo") or "")
    if repo.lower().startswith("roy-tong/"):
        return None
    url = str(item.get("url") or "")
    if not url:
        return None
    title = str(item.get("title") or "").strip()
    body = str(item.get("body") or "").strip()
    combined = (title + "\n\n" + body).strip()
    if _is_promo(combined):
        return None
    return {
        "channel": "github",
        "action": "reply",
        "target": url,
        "actor": str(item.get("author") or ""),
        "title": title,
        "context": combined,
        "published_at": str(item.get("created_at") or ""),
        "engagement": {"replies": int(item.get("comments") or 0)},
        "tags": ["github-search", repo] if repo else ["github-search"],
        "source": "gh-search:%s" % query[:60],
    }


def mine_github(data_dir, *, queries: Optional[Sequence[str]] = None,
                per_query: int = 20, gap: float = 3.0, days: int = GH_WINDOW_DAYS,
                now: Optional[datetime] = None, profile: Optional[Dict[str, Any]] = None,
                ledger=None, sleep=time.sleep, search=None,
                strat: Optional[Dict[str, Any]] = None,
                strategy_name: Optional[str] = None,
                stop_event=None) -> Dict[str, Any]:
    """跑 GitHub 搜索并合并入池；返回逐条查询的报告。

    search 参数只为测试注入，默认走 core.bridge.gh_post.search（gh CLI）。
    搜索词来自供给策略（`core.supply_strategy`），本函数不自带领域常量。
    """
    if search is None:
        from core.bridge.gh_post import search as search  # 延迟导入：离线测试不碰 gh
    strat = strat or strategy(data_dir, strategy_name)
    queries = list(queries or gh_queries(days, strat=strat))
    now = now or datetime.now().astimezone()
    report: List[Dict[str, Any]] = []
    all_rows: List[Dict[str, Any]] = []
    stopped = False
    for index, query in enumerate(queries):
        if stop_event is not None and stop_event.is_set():
            stopped = True
            break
        if index and gap:
            sleep(float(gap))
        got = search(query, int(per_query))
        if not got.get("ok"):
            err = str(got.get("err") or "")
            retried = False
            if _PR_RE.search(err):
                sleep(60)
                got = search(query, int(per_query))
                retried = True
            if not got.get("ok"):
                report.append({"query": query[:80], "ok": False,
                               "error": err[:200], "retried": retried})
                continue
        items = got.get("items") or []
        rows = [row for row in (_github_row(it, query) for it in items) if row]
        all_rows.extend(rows)
        report.append({
            "query": query[:80],
            "ok": True,
            "total": got.get("total"),
            "returned": len(items),
            "kept": len(rows),
            "skipped_pr": sum(1 for it in items if it.get("is_pr")),
        })
    all_rows, precision_meta = _apply_precision_filter(data_dir, all_rows)
    stamped = with_access(all_rows, adapter="growovo.gh-search", platform="github",
                          access_basis=ACCESS_OFFICIAL_API,
                          fetched_at=now.isoformat(timespec="seconds"))
    merged = supply_pool.merge(data_dir, stamped, source="gh-search",
                               now=now, profile=profile, ledger=ledger,
                               build_note={"kind": "github", "at": now.isoformat(timespec="seconds"),
                                           "queries": len(queries), "kept": len(all_rows),
                                           "strategy": strat.get("name"),
                                           "strategy_source": strat.get("source"),
                                           "access_source": access_source()})
    return {"ok": bool(merged.get("ok")), "merge": merged, "stopped": stopped,
            "strategy": _strategy_brief(strat),
            "precision_filter": precision_meta,
            "rows": len(all_rows), "queries": report,
            "access": {"rows": len(stamped), "source": access_source()}}


def _apply_precision_filter(data_dir, rows: List[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    from core.domains.policies import target_filter
    policy = target_filter.load(data_dir)
    if policy is None:
        return rows, {"active": False, "kept": len(rows), "dropped": 0, "reasons": {}}
    res = target_filter.filter_items(rows, policy)
    kept = []
    for row in res["kept"]:
        clean = {k: v for k, v in row.items() if k != "_filter"}
        kept.append(clean)
    return kept, {
        "active": True,
        "policy_source": res.get("policy_source") or "",
        "kept": res["kept_count"],
        "dropped": res["dropped_count"],
        "by_track": res["summary_by_track"],
        "reasons": res["summary_by_reason"],
    }


def _strategy_brief(strat: Dict[str, Any]) -> Dict[str, Any]:
    """报告里记下「这次按哪个策略搜的」，换领域后能对照查询串解释结果。"""
    return {"name": strat.get("name"), "source": strat.get("source"),
            "gh_topics": len(strat.get("gh_topics") or []),
            "x_queries": len(strat.get("x_queries") or [])}


# ---- X -------------------------------------------------------------------

X_EXTRACT = r"""
(() => {
  const out = [];
  const seen = new Set();
  const num = (sel) => {
    const el = document.querySelector(sel);
    return el;
  };
  const count = (art, sel) => {
    const el = art.querySelector(sel);
    if (!el) return 0;
    const label = String(el.getAttribute('aria-label') || el.innerText || '');
    const m = label.replace(/,/g, '').match(/([\d.]+)\s*([KMB万千]?)/i);
    if (!m) return 0;
    const n = parseFloat(m[1]);
    const unit = (m[2] || '').toUpperCase();
    const scale = unit === 'K' || unit === '千' ? 1e3
      : unit === 'M' || unit === '百' ? 1e6
      : unit === 'B' ? 1e9 : unit === '万' ? 1e4 : 1;
    return Math.round(n * scale);
  };
  for (const art of document.querySelectorAll('article[data-testid="tweet"]')) {
    const links = Array.from(art.querySelectorAll('a[href*="/status/"]'));
    if (!links.length) continue;
    const link = links[0];
    let url;
    try { url = new URL(link.getAttribute('href'), location.origin); } catch (e) { continue; }
    const m = url.pathname.match(/^\/([A-Za-z0-9_]+)\/status\/(\d+)/);
    if (!m) continue;
    const id = m[2];
    if (seen.has(id)) continue;
    seen.add(id);
    const box = art.querySelector('[data-testid="User-Name"]');
    const hm = box ? String(box.innerText || '').match(/@([A-Za-z0-9_]{1,15})/) : null;
    const textEl = art.querySelector('[data-testid="tweetText"]');
    const t = art.querySelector('time[datetime]');
    out.push({
      handle: m[1] || (hm ? hm[1] : ''),
      id: id,
      url: 'https://x.com/' + m[1] + '/status/' + id,
      text: textEl ? String(textEl.innerText || '') : '',
      at: t ? String(t.getAttribute('datetime') || '') : '',
      replies: count(art, '[data-testid="reply"]'),
      likes: count(art, '[data-testid="like"]')
    });
  }
  return out;
})()
"""


def x_rows(posts: Sequence[Dict[str, Any]], query: str,
           strat: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """X 抽取结果转池候选；转推/引用指向别人的帖子按原文链接去重。"""
    strat = strat if strat is not None else strategy()
    rows: List[Dict[str, Any]] = []
    for post in posts:
        text = str(post.get("text") or "").strip()
        url = str(post.get("url") or "").strip()
        handle = str(post.get("handle") or "").strip()
        if not url or not text or not handle:
            continue
        if _is_promo(text):
            continue
        if not x_is_on_topic(text, strat):
            continue
        rows.append({
            "channel": "x",
            "action": "reply",
            "target": url,
            "actor": handle,
            "context": text,
            "published_at": str(post.get("at") or ""),
            "engagement": {"replies": int(post.get("replies") or 0),
                           "likes": int(post.get("likes") or 0)},
            "tags": ["x-search"],
            "source": "x-search:%s" % query[:60],
        })
    return rows


def wave_lock_held(data_dir) -> bool:
    """波次是否正在执行：探 `run(go=True)` 全程持有的那把执行锁。

    这里曾经读 `cycle-jobs-state.json` 里 `status in {"running", "started"}`，
    但那个库不会出现这两种状态：`JobStateMachine.transition()` 只产出终态，
    `cycle_scheduler` 只在作业结算后才落盘（`state["jobs"][id] = stored`），
    `"started"` 更是任何地方都不写的字面量。于是这一半永远不触发，而测试用
    手写 fixture 让它通过。真实信号一直存在：`engagement_cycle.run(go=True)`
    从进入 `_run` 到结束都持有 `state/engagement-cycle.lock`（同一把锁也用来
    拒绝第二个并发波次），进程死掉锁自动释放，不需要额外的心跳或清理。
    """
    from core.engagement_cycle import lock_path  # 延迟导入：避免 supply→cycle 的模块环

    path = lock_path(data_dir)
    if not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError:
                return True  # 有人正持有排他锁：波次在跑
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        return False
    return False


def write_window_active(data_dir, *, now=None, quiet_sec: int = 180) -> Optional[str]:
    """波次正在写或刚写过 X：返回原因，否则 None。

    挖矿和发送共用同一个受管 X 标签页。2026-11-29 的 480 任务里，挖矿在
    12:00 波次启动前后把标签页留在搜索页，首波 20 条只完成 5 条、3 条原创
    全没跑；20:00 波次又因为标签页停在个人页把首条原创写成 unknown。挖矿
    必须在写窗口之外运行。

    两条判据各有分工：`wave_lock_held` 覆盖"此刻正在写"（波次启动后的头几十秒
    还没有落账，只有锁知道），`quiet_sec` 内的 X 账本行覆盖"刚写完、标签页还
    可能停在中途页面上"。
    """
    if wave_lock_held(data_dir):
        return "wave_running"
    root = Path(data_dir)
    current = now or datetime.now().astimezone()
    cutoff = current - timedelta(seconds=max(0, int(quiet_sec)))
    ledger_path = root / "ledger.jsonl"
    try:
        rows = [json.loads(line) for line in
                ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        rows = []
    for row in reversed(rows[-200:]):
        if str(row.get("channel") or "") != "x":
            continue
        try:
            stamp = datetime.fromisoformat(str(row.get("ts") or ""))
        except ValueError:
            continue
        if stamp.tzinfo is None:
            stamp = stamp.astimezone()
        try:
            if stamp >= cutoff:
                return "recent_x_write"
        except TypeError:
            # 同一调用里 naive 与 aware 混用没有意义；跳过该行而不是抛给挖矿。
            continue
    return None


def mine_x(data_dir, *, queries: Optional[Sequence[str]] = None,
           limit: int = 12, session: Optional[str] = None, gap: float = 2.0,
           now: Optional[datetime] = None, profile: Optional[Dict[str, Any]] = None,
           ledger=None, sleep=time.sleep, attach=None,
           strat: Optional[Dict[str, Any]] = None,
           strategy_name: Optional[str] = None) -> Dict[str, Any]:
    """在已打开的 X 标签页上跑搜索并合并入池；找不到标签页返回 tab_not_found。"""
    from core.browser_attach import BridgeError, BrowserAttach, background_focus_ctx

    strat = strat or strategy(data_dir, strategy_name)
    queries = list(queries or strat["x_queries"])
    now = now or datetime.now().astimezone()
    bridge = attach or BrowserAttach(session)
    try:
        tab = bridge.attach_site("x", prefer_visible=False)
    except BridgeError as exc:
        return {"ok": False, "reason": exc.code, "message": exc.message,
                "queries": [], "rows": 0}
    with background_focus_ctx(bridge, tab):
        identity = ""
        try:
            observed = bridge.observe_identity("x", tab) or {}
            identity = str(observed.get("handle") or observed.get("screen_name") or "")
        except Exception:
            identity = ""

        guard = write_window_active(data_dir, now=now)
        if guard:
            # `skipped` 是判决而不是失败：调用点必须能把"按策略等一会儿"和"挖矿失败"
            # 分开记，否则一次正确的跳过会被写成 blocked / 非零退出码。
            return {"ok": False, "skipped": True, "reason": "wave_active", "detail": guard,
                    "identity": identity, "tab": tab, "queries": [], "rows": 0}

        budget = search_budget.check(data_dir, now=now)
        if not budget["ok"]:
            return {"ok": False, "skipped": True, "reason": budget["reason"],
                    "identity": identity, "tab": tab, "queries": [], "rows": 0,
                    "search_budget": budget}

        report: List[Dict[str, Any]] = []
        all_rows: List[Dict[str, Any]] = []
        stop_reason = ""
        clock = now
        for index, query in enumerate(queries):
            gate = search_budget.check(data_dir, now=clock)
            if gate.get("wait_sec"):
                # 最小间隔要等；把等待时间推进到本地时钟，后续预算判断才准。
                pause = float(gate["wait_sec"])
                sleep(pause)
                clock = clock + timedelta(seconds=pause)
                gate = search_budget.check(data_dir, now=clock)
            if not gate["ok"]:
                stop_reason = gate["reason"]
                break
            if index and gap:
                sleep(float(gap))
            url = "https://x.com/search?q=%s&f=live" % quote(query)
            try:
                bridge.route_spa(tab, url)
            except Exception as exc:
                report.append({"query": query[:80], "ok": False, "error": str(exc)[:200]})
                continue
            try:
                page_text = bridge.eval(
                    tab, "document.body ? document.body.innerText.slice(0, 4000) : ''")
            except Exception:
                page_text = ""
            if search_budget.is_rate_limited_text(page_text):
                search_budget.cooldown(data_dir, now=now)
                report.append({"query": query[:80], "ok": False, "error": "rate_limited"})
                stop_reason = "rate_limited"
                break
            search_budget.consume(data_dir, now=clock)
            posts: List[Dict[str, Any]] = []
            seen = set()
            for attempt in range(8):
                sleep(0.5 if attempt < 2 else 0.8)
                try:
                    got = bridge.eval(tab, X_EXTRACT)
                except Exception as exc:
                    report.append({"query": query[:80], "ok": False, "error": str(exc)[:200]})
                    got = None
                if isinstance(got, list):
                    for post in got:
                        if post.get("id") and post["id"] not in seen:
                            seen.add(post["id"])
                            posts.append(post)
                if len(posts) >= limit:
                    break
                if attempt in (2, 4):
                    try:
                        bridge.eval(tab, "window.scrollBy(0, 1200); true")
                    except Exception:
                        pass
            rows = x_rows(posts[:limit], query, strat)
            all_rows.extend(rows)
            report.append({"query": query[:80], "ok": True,
                           "returned": len(posts), "kept": len(rows)})
        all_rows, precision_meta = _apply_precision_filter(data_dir, all_rows)
        stamped = with_access(all_rows, adapter="growovo.x-search", platform="x",
                              access_basis=ACCESS_CDP_VISIBLE_PAGE,
                              fetched_at=now.isoformat(timespec="seconds"))
        merged = supply_pool.merge(data_dir, stamped, source="x-search",
                                   now=now, profile=profile, ledger=ledger,
                                   build_note={"kind": "x", "at": now.isoformat(timespec="seconds"),
                                               "identity": identity,
                                               "queries": len(queries), "kept": len(all_rows),
                                               "strategy": strat.get("name"),
                                               "strategy_source": strat.get("source"),
                                               "access_source": access_source()})
        koc = {"ok": False, "reason": "no_rows"} if not all_rows else supply_pool.koc_merge(
            data_dir,
            [{"handle": row["actor"], "best_url": row["target"],
              "topics": [str(t) for t in row.get("tags") or [] if not str(t).startswith("x-")]}
             for row in all_rows],
            source="x-search", now=now, profile=profile)
        # 每轮结束回首页：下一波永远从首页起步，不继承搜索页或个人页状态。
        # 回落失败必须留在结果里：吞掉它就是那次"首条原创写成 unknown"的原样复发，
        # 而且下一波会从搜索页起步，没人能看出为什么。
        try:
            bridge.route_spa(tab, "https://x.com/home")
            tab_reset = "ok"
        except Exception as exc:  # noqa: BLE001 回落失败不能打断已经拿到的语料
            tab_reset = "failed: %s" % str(exc)[:200]
        return {"ok": bool(merged.get("ok")), "tab_reset": tab_reset,
                "identity": identity, "tab": tab, "strategy": _strategy_brief(strat),
                "precision_filter": precision_meta,
                "merge": merged, "rows": len(all_rows), "koc": koc, "queries": report,
                "stop_reason": stop_reason,
                "access": {"rows": len(stamped), "source": access_source()},
                "search_budget": search_budget.check(data_dir, now=now)}


# ---- 内容角度卡 -----------------------------------------------------------

# 每张卡是「可以写什么」的角度 + 可核对的事实依据，不是成稿。
# 写成 3 条以上时再拆；同一角度不在一夜里重复用。
ANGLE_SEEDS = (
    {
        "slug": "invoice-rebuild",
        "title": "把 AI 供应商账单拆到每个任务",
        "context": "事实：Verovo 做过账单重构，把多月 AI 账单按任务重算单位成本。"
                   "角度：账单上的一行 API 费用，怎么落到每个具体任务；"
                   "哪些费用无法归因，只能单列。",
        "tags": ["verovo", "token-accounting"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "tool-audit-110",
        "title": "110 个工具审计：哪些在用、哪些只占预算",
        "context": "事实：做过 110 个工具的用量审计，按实际调用与账单对账。"
                   "角度：审计时先看哪三个数、哪些工具看起来在用其实没有调用。",
        "tags": ["verovo", "finops"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "evidence-grades",
        "title": "研究结论的证据分级 E0–E5",
        "context": "事实：Askovo 的研究链给每条结论标证据等级，E0 是假设，E5 是可复核的外部证据。"
                   "角度：为什么把 E0 当结论用会做错产品决定；一条结论升级到 E3 需要什么。",
        "tags": ["askovo", "research"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "reviewable-ledger",
        "title": "自动执行要留下可复核的回执",
        "context": "事实：Growovo 的每次执行都写账本：动作、目标、真实回执、结果状态。"
                   "角度：自动化里最贵的不是发出去，而是发出去之后能不能证明发到了哪。"
                   "unknown-result 为什么要停下来等人核。",
        "tags": ["growovo", "agent"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "reply-no-link",
        "title": "回复不带链接的互动纪律",
        "context": "事实：互动纪律里写死「回复不带链接」，避免被当作推广。"
                   "角度：不带链接时怎么让感兴趣的人找到项目；这条纪律牺牲了什么。",
        "tags": ["growovo", "growth"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "night-automation-limits",
        "title": "夜间自动化的边界：哪些动作必须停",
        "context": "事实：夜间执行有审批、dry-run、暂停、额度、抑制名单与 unknown-result 保护。"
                   "角度：一条动作在什么情况下必须停在「等人核」，而不是自动重试。",
        "tags": ["growovo", "automation"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "zero-paid-customers",
        "title": "开源项目的真实读数：221 stars、0 付费",
        "context": "事实：三仓库合计约 221 stars，付费客户 0。"
                   "角度：把这两个数放在一起看，说明现在验证的是什么、没验证的是什么。",
        "tags": ["family", "build-in-public"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "cost-per-verified-success",
        "title": "每个「核验通过的成功」花多少钱",
        "context": "事实：Verovo 的口径是 cost per verified success，而不是每次调用成本。"
                   "角度：分母从调用换成核验通过，会给采购和续约带来什么变化。",
        "tags": ["verovo", "cost"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "customer-discovery-chain",
        "title": "需求验证为什么要留证据链",
        "context": "事实：Askovo 的主链是 scene→user→pain→need→feature→product→business，逐节点留证据。"
                   "角度：跳到 feature 直接做，通常在哪个节点上出错；怎么用一次访谈验证两个节点。",
        "tags": ["askovo", "discovery"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "delivery-verification",
        "title": "交付验收：供应商说做完了，怎么核",
        "context": "事实：Verovo 做交付核验，把合同承诺与可观察交付物对起来。"
                   "角度：验收时先固定哪几个可复核字段；没有读数的承诺怎么写进验收单。",
        "tags": ["verovo", "verification"],
        "channels": ["x", "discord"],
    },
    {
        "slug": "token-budget-per-feature",
        "title": "给每个功能设 token 预算",
        "context": "事实：token accounting 的实际做法是把用量按功能、按任务归集。"
                   "角度：没有预算时成本在哪儿漏；设了预算后哪类功能最先被砍。",
        "tags": ["verovo", "token-accounting"],
        "channels": ["x"],
    },
    {
        "slug": "agent-evals-before-scale",
        "title": "扩量前先有 eval，不是先有流量",
        "context": "事实：agent observability 与 evals 是可复核的扩量前提。"
                   "角度：没有 eval 的 agent 扩量，失败会以什么形式出现；最小 eval 集包含什么。",
        "tags": ["growovo", "evals"],
        "channels": ["x"],
    },
)


def content_angles(*, channels: Sequence[str] = ("x", "discord"),
                   discord_ids: Sequence[str] = (),
                   seeds: Sequence[Dict[str, Any]] = ANGLE_SEEDS) -> List[Dict[str, Any]]:
    """把角度种子转成池候选；Discord 必须落到 policy 允许的频道 id。"""
    rows: List[Dict[str, Any]] = []
    discord_ids = [str(x) for x in discord_ids if str(x).strip()]
    used = 0
    for seed in seeds:
        for channel in seed.get("channels") or ():
            if channel not in channels:
                continue
            row = {
                "key": "content:%s:publish:%s" % (channel, seed["slug"]),
                "channel": channel,
                "action": "publish",
                "target": "",
                "actor": "",
                "title": seed["title"],
                "context": seed["context"],
                "tags": ["angle"] + list(seed.get("tags") or []),
                "source": "content-angle",
            }
            if channel == "discord":
                if not discord_ids:
                    continue
                row["target"] = discord_ids[used % len(discord_ids)]
                used += 1
                row["tags"].append("channel-id-unverified")
            if channel == "x":
                row["tags"].append("text-not-written")
            rows.append(row)
    return rows


def mine_content(data_dir, *, policy: Optional[Dict[str, Any]] = None,
                 channels: Sequence[str] = ("x", "discord"),
                 seeds: Sequence[Dict[str, Any]] = ANGLE_SEEDS,
                 now: Optional[datetime] = None,
                 profile: Optional[Dict[str, Any]] = None,
                 ledger=None) -> Dict[str, Any]:
    """合并内容角度卡；不动队列，正文仍由波次前的准备任务写。"""
    now = now or datetime.now().astimezone()
    policy = policy or {}
    ids = (((policy.get("channels") or {}).get("discord_allowed_ids")) or [])
    rows = content_angles(channels=channels, discord_ids=ids, seeds=seeds)
    # 角度卡不是外部抓取：来路是自有工件，哈希用来判断「这张卡有没有被改过」。
    stamped = with_access(rows, adapter="growovo.content-angles", platform="local",
                          access_basis=ACCESS_FIRST_PARTY,
                          fetched_at=now.isoformat(timespec="seconds"))
    merged = supply_pool.merge(data_dir, stamped, source="content-angle",
                               now=now, profile=profile, ledger=ledger,
                               build_note={"kind": "content",
                                           "at": now.isoformat(timespec="seconds"),
                                           "angles": len(rows),
                                           "access_source": access_source()})
    return {"ok": bool(merged.get("ok")), "merge": merged, "rows": len(rows),
            "access": {"rows": len(stamped), "source": access_source()}}
