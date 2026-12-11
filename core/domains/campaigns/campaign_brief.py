"""一句话营销简报 → 可复核的策略输入、波次计划和作业配置。

用户只说「帮我营销推广 ovo」时，缺的字段按产品目录与账号策略补默认值，并逐项
标注来源；显式给出的时间窗、总量和原创上限优先。这里只做本地编译，不发送、
不审批、不创建定时器。
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import re
import unicodedata
from pathlib import Path

from core import output_strategy
from core.storage import atomic_write_text

BRIEF_SCHEMA = "growovo.campaign-brief/1"
CATALOG_SCHEMA = "growovo.product-catalog/1"
JOBS_VERSION = 3

_DAY_MARKERS = {"今天": 0, "明天": 1, "后天": 2, "今晚": 0, "明晚": 1,
                "今早": 0, "明早": 1, "今夜": 0}
_NIGHT_PERIODS = {"下午", "傍晚", "晚上"}
_TIME_PATTERN = re.compile(
    r"(今天|明天|后天|今晚|明晚|今早|明早|今夜)?\s*"
    r"(凌晨|早晨|早上|上午|中午|下午|傍晚|晚上)?\s*"
    r"(\d{1,2})\s*[点时](?:\s*(\d{1,2})\s*分?)?")


class BriefError(ValueError):
    pass


def _text(value):
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def _instant(value, label):
    try:
        parsed = dt.datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError as exc:
        raise BriefError("%s 必须是 ISO 8601 时间：%s" % (label, value)) from exc
    if parsed.tzinfo is None:
        raise BriefError("%s 必须包含时区" % label)
    return parsed


def load_catalog(path, *, data_dir=None):
    candidates = [Path(path)] if path else []
    if data_dir:
        candidates.append(Path(data_dir) / "product-catalog.json")
    candidates.append(Path(__file__).resolve().parents[3] / "data" / "product-catalog.json")
    candidates.append(Path(__file__).resolve().parents[2] / "product_catalog_data.json")
    for candidate in candidates:
        if candidate.is_file():
            payload = json.loads(candidate.read_text(encoding="utf-8"))
            if payload.get("schema") != CATALOG_SCHEMA:
                raise BriefError("产品目录 schema 必须是 %s：%s" % (CATALOG_SCHEMA, candidate))
            products = payload.get("products")
            if not isinstance(products, list) or not products:
                raise BriefError("产品目录缺少 products：%s" % candidate)
            for product in products:
                if not str(product.get("id") or "").strip():
                    raise BriefError("产品目录每一项都需要 id：%s" % candidate)
            payload["_path"] = str(candidate)
            return payload
    raise BriefError("找不到产品目录；请用 --catalog 指定，或先运行 mkt init")


def _catalog_products(catalog):
    return {str(product["id"]): product for product in catalog["products"]}


def _family_aliases(catalog):
    family = catalog.get("family") or {}
    aliases = [str(value) for value in family.get("aliases") or []]
    aliases.extend([str(family.get("id") or ""), str(family.get("name") or "")])
    return [value for value in aliases if value]


def _alias_hit(alias, text):
    alias = str(alias or "").strip().casefold()
    if not alias:
        return False
    if re.search(r"[a-z0-9]", alias):
        return bool(re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(alias), text))
    return alias in text


def _match_products(text, catalog, requested=""):
    products = _catalog_products(catalog)
    default_ids = [str(value) for value in (catalog.get("defaults") or {}).get("products") or []]
    if requested:
        wanted = [value.strip() for value in str(requested).split(",") if value.strip()]
        unknown = [value for value in wanted if value.casefold() not in products]
        if unknown:
            raise BriefError("产品目录里没有：%s" % ", ".join(unknown))
        return [value.casefold() for value in wanted], "argument"
    lowered = text.casefold()
    family = [value for value in _family_aliases(catalog) if _alias_hit(value, lowered)]
    if family:
        return default_ids[:] or list(products), "brief"
    matched = [pid for pid, product in products.items()
               if any(_alias_hit(alias, lowered)
                      for alias in [pid, product.get("name") or ""] + list(product.get("aliases") or []))]
    if matched:
        return matched, "brief"
    return default_ids[:] or list(products), "default"


def _parse_times(text, now):
    found = []
    for match in _TIME_PATTERN.finditer(text):
        day_marker, period, hour, minute = match.groups()
        if not day_marker and not period and len(found) >= 2:
            continue
        day_offset = _DAY_MARKERS.get(day_marker or "", 0)
        if day_marker in ("今晚", "明晚", "今夜"):
            period = period or "晚上"
        if day_marker in ("今早", "明早"):
            period = period or "早上"
        hour = int(hour)
        minute = int(minute or 0)
        if hour > 23 or minute > 59:
            continue
        if period in _NIGHT_PERIODS and hour < 12:
            hour += 12
        if period == "凌晨" and hour == 12:
            hour = 0
        day = (now + dt.timedelta(days=day_offset)).date()
        found.append(dt.datetime.combine(day, dt.time(hour, minute), tzinfo=now.tzinfo))
        if len(found) == 2:
            break
    if len(found) < 2:
        return None
    start, end = found
    if end <= start:
        end += dt.timedelta(days=1)
    return start, end


def _default_window(now):
    start = now.replace(hour=20, minute=0, second=0, microsecond=0)
    if start <= now:
        start += dt.timedelta(days=1)
    return start, start + dt.timedelta(hours=11)


def _parse_total(text):
    for pattern in (r"总量[为是]?\s*(\d{2,5})", r"(\d{2,5})\s*(?:条|次)"):
        found = re.search(pattern, text)
        if found:
            return int(found.group(1))
    return None


def _channel_tokens(text):
    lowered = _text(text).casefold()
    if re.search(r"(?<![a-z])x(?![a-z])", lowered):
        return True
    return any(token in lowered for token in ("推特", "twitter", "github", "git hub", "开源", "仓库"))


def _parse_channels(text, requested=""):
    if requested:
        wanted = {value.strip().casefold() for value in str(requested).split(",") if value.strip()}
        if not wanted <= {"x", "github"}:
            raise BriefError("渠道只支持 x 和 github：%s" % requested)
        return [value for value in ("x", "github") if value in wanted]
    lowered = text.casefold()
    x_hit = bool(re.search(r"(?<![a-z])x(?![a-z])", lowered)) or any(
        token in lowered for token in ("推特", "twitter"))
    github_hit = any(token in lowered for token in ("github", "git hub", "开源", "仓库"))
    if x_hit and not github_hit:
        return ["x"]
    if github_hit and not x_hit:
        return ["github"]
    return ["x", "github"]


def _parse_metrics(text, channels):
    lowered = text.casefold()
    metrics = []
    if any(token in lowered for token in ("粉丝", "关注", "followers")):
        metrics.append("followers")
    if any(token in lowered for token in ("star", "星标", "加星", "收藏")):
        metrics.append("stars")
    if any(token in lowered for token in ("使用", "用户", "试用", "激活")):
        metrics.append("first_use")
    if metrics:
        return metrics
    defaults = []
    if "x" in channels:
        defaults.append("followers")
    if "github" in channels:
        defaults.append("stars")
    return defaults or ["followers"]


def _parse_original_cap(text):
    found = re.search(r"原创[^。；;\n]{0,24}?最多\s*(\d+)\s*条", text)
    if not found:
        return None, "default"
    return int(found.group(1)), "brief"


def _per_wave_mix(per_product_x, originals_cap, message_share=None):
    originals = max(0, min(int(originals_cap), per_product_x))
    remaining = per_product_x - originals
    message = 0
    if remaining >= 2:
        if message_share is None:
            message = max(1, int(round(remaining / 7.0)))
        else:
            message = max(0, int(message_share))
        message = min(message, remaining)
    reply = remaining - message
    return originals, reply, message


def _wave_count_for(total, hours, product_count):
    hour_options = list(range(max(1, int(hours)), 0, -1))
    for candidate in hour_options:
        if total % candidate:
            continue
        if (total // candidate) % product_count:
            continue
        if total // candidate < product_count:
            continue
        return candidate
    return max(1, int(hours))


def interpret(text, *, now=None, catalog_path="", data_dir=None, start="", end="",
              total=None, originals_per_wave=None, products="", channels="",
              wave_count=None, wave_interval_hours=None, message_share=None,
              assumptions_extra=None, catalog_doc=None):
    brief_text = _text(text)
    if not brief_text:
        raise BriefError("简报不能为空；例如：mkt brief \"帮我营销推广 ovo\"")
    current = _instant(now, "--now") if now else dt.datetime.now().astimezone()
    catalog = catalog_doc or load_catalog(catalog_path, data_dir=data_dir)
    assumptions = []

    if start or end:
        if not (start and end):
            raise BriefError("--start 和 --end 必须同时提供")
        window_start, window_end = _instant(start, "--start"), _instant(end, "--end")
        window_source = "argument"
    else:
        parsed = _parse_times(brief_text, current)
        if parsed:
            window_start, window_end = parsed
            window_source = "brief"
        else:
            window_start, window_end = _default_window(current)
            window_source = "default"
            assumptions.append({
                "field": "window", "value": [window_start.isoformat(), window_end.isoformat()],
                "source": "default",
                "why": "简报没有可识别的时间，按今晚 20:00 到次日 07:00 的夜间窗口排程。",
            })
    if window_end <= window_start:
        raise BriefError("结束时间必须晚于开始时间")
    if window_start < current:
        assumptions.append({
            "field": "window.start", "value": window_start.isoformat(), "source": "observation",
            "why": "开始时间早于当前时间；首波只按剩余窗口执行，过期波次不能补发。",
        })
    hours = int((window_end - window_start).total_seconds() // 3600)
    if hours < 1:
        raise BriefError("时间窗至少需要 1 小时")

    product_ids, product_source = _match_products(brief_text, catalog, products)
    products_map = _catalog_products(catalog)
    if product_source == "default":
        assumptions.append({
            "field": "products", "value": product_ids, "source": "default",
            "why": "简报没有点名产品，使用产品目录里的默认产品。",
        })
    product_count = len(product_ids)
    channel_list = _parse_channels(brief_text, channels)
    if not channel_list:
        raise BriefError("至少需要一个渠道：x 或 github")
    if not channels and not _channel_tokens(brief_text):
        assumptions.append({
            "field": "channels", "value": channel_list, "source": "default",
            "why": "简报没有点名渠道，默认同时使用 X 与 GitHub。",
        })
    metrics = _parse_metrics(brief_text, channel_list)

    requested_total = int(total) if total is not None else _parse_total(brief_text)
    if requested_total is not None and requested_total <= 0:
        raise BriefError("X 总量必须是正整数")
    total_source = "argument" if total is not None else ("brief" if requested_total else "default")
    interval = float(wave_interval_hours) if wave_interval_hours is not None else 1.0
    if interval <= 0:
        raise BriefError("波次间隔必须大于 0 小时")
    forced_waves = int(wave_count) if wave_count is not None else None
    if forced_waves is not None and forced_waves < 1:
        raise BriefError("波次数量必须是正整数")
    if forced_waves and (forced_waves - 1) * interval >= hours:
        raise BriefError("波次数量和间隔超出时间窗：%s 波 × %s 小时" % (forced_waves, interval))
    wave_count = forced_waves or (
        _wave_count_for(requested_total or 1, hours, product_count) if requested_total else max(1, hours))
    if requested_total is None:
        requested_total = wave_count * product_count * 8
        assumptions.append({
            "field": "volume", "value": {"x_total": requested_total, "wave_count": wave_count},
            "source": "default",
            "why": "简报没有总量，按每产品每波 8 条 X 动作（1 原创 + 6 回帖 + 1 私信）补齐。",
        })
    if requested_total < product_count * wave_count:
        raise BriefError("X 总量 %s 不足以让 %s 个产品各占 %s 波" % (
            requested_total, product_count, wave_count))

    x_total = requested_total
    if x_total % wave_count or (x_total // wave_count) % product_count:
        adjusted_wave = _wave_count_for(x_total, hours, product_count)
        if not forced_waves and not (x_total % adjusted_wave or (x_total // adjusted_wave) % product_count):
            wave_count = adjusted_wave
            assumptions.append({
                "field": "volume.wave_count", "value": wave_count, "source": "adjustment",
                "why": "按 %s 小时排满无法整除，改用能整除总量的 %s 个整点波次。" % (hours, wave_count),
            })
        else:
            per_wave = max(product_count, x_total // wave_count)
            per_wave -= per_wave % product_count
            adjusted_total = per_wave * wave_count
            assumptions.append({
                "field": "volume.x_total", "value": adjusted_total, "source": "adjustment",
                "why": "X 总量 %s 无法在 %s 波内按 %s 个产品均分，向下调整为 %s。" % (
                    x_total, wave_count, product_count, adjusted_total),
            })
            x_total = adjusted_total
    per_wave_x = x_total // wave_count
    per_product_x = per_wave_x // product_count

    cap, cap_source = _parse_original_cap(brief_text)
    if originals_per_wave is not None:
        cap, cap_source = int(originals_per_wave), "argument"
    if cap is None:
        cap = int((catalog.get("defaults") or {}).get("max_originals_per_wave_per_product", 1))
        cap_source = "default"
    if cap < 0 or cap > per_product_x:
        raise BriefError("每波每产品原创上限 %s 超出每产品可用的 %s 条" % (cap, per_product_x))
    originals, replies, messages = _per_wave_mix(per_product_x, cap, message_share)
    github_replies = int((catalog.get("defaults") or {}).get("github_replies_per_wave", 1)) \
        if "github" in channel_list else 0
    gh_total = github_replies * product_count * wave_count

    quota_note = _quota_note(data_dir, x_total)
    if quota_note:
        assumptions.append(quota_note)
    for row in assumptions_extra or []:
        assumptions.append(row)

    interpretation = {
        "schema": BRIEF_SCHEMA,
        "brief": brief_text,
        "interpreted_at": current.isoformat(timespec="seconds"),
        "products": {
            "ids": product_ids,
            "names": [str(products_map[pid].get("name") or pid) for pid in product_ids],
            "source": product_source,
        },
        "channels": channel_list,
        "metrics": metrics,
        "window": {
            "start": window_start.isoformat(),
            "end": window_end.isoformat(),
            "hours": hours,
            "source": window_source,
        },
        "volume": {
            "x_total": x_total,
            "wave_count": wave_count,
            "wave_interval_hours": interval,
            "per_wave_x": per_wave_x,
            "per_product_per_wave_x": per_product_x,
            "github_total": gh_total,
            "source": total_source,
        },
        "mix_per_product_per_wave": {
            "x/publish": originals,
            "x/reply": replies,
            "x/message": messages,
            "github/reply": github_replies,
        },
        "constraints": {
            "max_originals_per_wave_per_product": cap,
            "originals_source": cap_source,
            "rest_actions": [key for key, value in
                             (("x/reply", replies), ("x/message", messages)) if value],
        },
        "assumptions": assumptions,
        "questions": [],
        "sources": {
            "catalog": catalog["_path"],
            "catalog_schema": catalog.get("schema"),
        },
    }
    return interpretation


def _quota_note(data_dir, x_total):
    if not data_dir:
        return None
    path = Path(data_dir) / "policies" / "account-quotas.json"
    if not path.is_file():
        return {"field": "quota", "value": {"x_daily_cap": None}, "source": "unverified",
                "why": "没有读到账号额度文件，未校验 X 日上限；执行前由 Throttle 再核一次。"}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"field": "quota", "value": {"x_daily_cap": None}, "source": "unverified",
                "why": "账号额度文件不可读，未校验 X 日上限；执行前由 Throttle 再核一次。"}
    caps = []
    for account in payload.get("accounts") or []:
        if account.get("platform") != "x":
            continue
        for shared in account.get("shared_daily_caps") or []:
            if "publish" in (shared.get("actions") or []) and shared.get("cap"):
                caps.append(int(shared["cap"]))
        for action, cap in (account.get("daily_caps") or {}).items():
            if cap:
                caps.append(int(cap))
        break
    if not caps:
        return None
    cap = min(caps)
    if x_total > cap:
        raise BriefError("X 总量 %s 超过账号日额度 %s；请降低总量或拆到第二天" % (x_total, cap))
    return {"field": "quota", "value": {"x_daily_cap": cap}, "source": "account_policy",
            "why": "已按账号策略校验 X 总量没有超过日额度。"}


def build_campaign(interpretation, catalog, *, campaign_id=""):
    products_map = _catalog_products(catalog)
    ids = interpretation["products"]["ids"]
    mix = interpretation["mix_per_product_per_wave"]
    channels = interpretation["channels"]
    per_wave = {}
    for channel in ("x", "github"):
        for action in ("publish", "reply", "message"):
            key = "%s/%s" % (channel, action)
            value = int(mix.get(key, 0))
            if value and channel in channels:
                per_wave[key] = value
    if not per_wave:
        raise BriefError("没有可执行的每波动作")
    products = []
    for pid in ids:
        source = copy.deepcopy(products_map[pid])
        products.append({
            "id": pid,
            "name": source.get("name") or pid,
            "url": source.get("url") or "",
            "outcomes": copy.deepcopy(source.get("outcomes") or {}),
            "audience": copy.deepcopy(source.get("audience") or {}),
            "assets": copy.deepcopy(source.get("assets") or {}),
            "per_wave": copy.deepcopy(per_wave),
            "original_themes": list(source.get("original_themes") or []),
        })
    wave_total = sum(per_wave.values()) * len(products)
    start = interpretation["window"]["start"]
    campaign = {
        "schema": output_strategy.INPUT_SCHEMA,
        "campaign": {
            "id": campaign_id or _campaign_id(interpretation),
            "total_actions": wave_total * interpretation["volume"]["wave_count"],
            "wave_count": interpretation["volume"]["wave_count"],
            "wave_interval_hours": interpretation["volume"].get("wave_interval_hours", 1),
            "quality_floor": int((catalog.get("defaults") or {}).get("quality_floor", 70)),
            "auto_approve_materialized_waves": False,
            "metrics": interpretation["metrics"],
            "source_brief": interpretation["brief"],
        },
        "window": {"start": start, "end": interpretation["window"]["end"]},
        "accounts": dict(catalog.get("accounts") or {}),
        "products": products,
    }
    unused = {"x", "github"} - set(channels)
    if unused:
        campaign["campaign"]["disabled_channels"] = sorted(unused)
    return campaign


def _campaign_id(interpretation):
    start = dt.datetime.fromisoformat(interpretation["window"]["start"])
    prefix = "ovo" if len(interpretation["products"]["ids"]) > 1 else interpretation["products"]["ids"][0]
    return "%s-brief-%s" % (prefix, start.strftime("%Y%m%d-%H%M"))


def compile_plan(campaign):
    plan = output_strategy.compile_strategy(campaign)
    totals = {"x": 0, "github": 0}
    actions = {}
    originals_per_wave = {}
    for wave in plan["waves"]:
        for product_id, allocation in wave["allocations"].items():
            for key, value in allocation.items():
                totals[key.split("/", 1)[0]] += value
                actions[key] = actions.get(key, 0) + value
                if key == "x/publish":
                    originals_per_wave.setdefault(wave["id"], 0)
                    originals_per_wave[wave["id"]] += value
    plan["campaign"]["totals"] = totals
    plan["campaign"]["by_action"] = actions
    plan["campaign"]["max_originals_per_wave"] = max(originals_per_wave.values() or [0])
    plan["campaign"]["originals_per_wave"] = originals_per_wave
    plan["strategy_sha256"] = output_strategy.strategy_digest(
        {key: value for key, value in plan.items() if key != "strategy_sha256"})
    return plan


def build_jobs(plan, *, jobs_path, strategy_path, accounts, channels, data_dir):
    campaign = plan["campaign"]
    campaign_id = str(campaign["id"])
    out_dir = Path(jobs_path).resolve().parent
    queue_dir = Path(data_dir).resolve() / "state" / "strategy-waves" / campaign_id
    jobs = []
    for index, wave in enumerate(plan["waves"]):
        targets = {}
        for product_id, mix in wave["allocations"].items():
            for key, value in mix.items():
                targets[key] = targets.get(key, 0) + int(value)
        queue = queue_dir / (wave["id"] + ".json")
        jobs.append({
            "id": "%s-%s" % (campaign_id, wave["id"]),
            "kind": "wave",
            "wave": wave["id"],
            "slot": index,
            "at": wave["at"],
            "expire_after_sec": 3600,
            "budget_sec": int((campaign.get("policy") or {}).get("budget_sec", 3000)),
            "session": campaign_id,
            "queue": str(Path(_relative(queue, out_dir))),
            "accounts": {key: str(value).lstrip("@") for key, value in accounts.items()},
            "allowed_channels": list(channels),
            "targets": targets,
            "ovo": {
                "business_goal": str(campaign.get("source_brief") or ""),
                "readback": "逐条账本、平台回执与波次业务卡；未知不重发",
            },
        })
    return {
        "version": JOBS_VERSION,
        "plan_status": "DRAFT_NOT_ARMED",
        "timezone": "Asia/Shanghai",
        "description": "Growovo 一句话简报生成：%s" % campaign_id,
        "external_write_policy": "预览不授权外发；由具名 Owner 审批当前队列、账号、窗口和构建后才可运行。",
        "strategy": str(Path(_relative(Path(strategy_path).resolve(), out_dir))),
        "strategy_sha256": plan["strategy_sha256"],
        "preparation": {"enabled": True, "max_tasks_per_tick": 2},
        "jobs": jobs,
    }


def _relative(target, start):
    try:
        return Path(target).resolve().relative_to(Path(start).resolve())
    except ValueError:
        import os
        return Path(os.path.relpath(Path(target).resolve(), Path(start).resolve()))


def _gates(interpretation, plan, jobs):
    waves = len(jobs["jobs"])
    totals = plan["campaign"]["totals"]
    return {
        "supply": {
            "required_items": plan["readiness"]["required"],
            "materialized": plan["readiness"]["materialized"],
            "missing": plan["readiness"]["missing"],
            "status": "ready" if plan["readiness"]["missing"] == 0 else "needs_preparation",
        },
        "approval": {"required_waves": waves, "approved_waves": 0,
                     "status": "owner_approval_required"},
        "arm": {"plan_status": jobs["plan_status"]},
        "started": {"claim_started": False,
                    "why": "requires_first_committed_receipt"},
        "totals": totals,
        "wave_count": waves,
    }


def run(text, *, data_dir, out="", now=None, start="", end="", total=None,
        originals_per_wave=None, products="", channels="", catalog="",
        campaign_id="", force=False, wave_count=None, wave_interval_hours=None,
        message_share=None, assumptions_extra=None, catalog_doc=None):
    directory = Path(out) if out else None
    interpretation = interpret(text, now=now, catalog_path=catalog, data_dir=data_dir,
                               start=start, end=end, total=total,
                               originals_per_wave=originals_per_wave,
                               products=products, channels=channels,
                               wave_count=wave_count,
                               wave_interval_hours=wave_interval_hours,
                               message_share=message_share,
                               assumptions_extra=assumptions_extra,
                               catalog_doc=catalog_doc)
    catalog_doc = catalog_doc or load_catalog(catalog, data_dir=data_dir)
    campaign = build_campaign(interpretation, catalog_doc, campaign_id=campaign_id)
    campaign_id = campaign["campaign"]["id"]
    plan = compile_plan(campaign)
    if directory is None:
        directory = Path(data_dir) / "state" / "briefs" / campaign_id
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    strategy_path = directory / "execution-plan.json"
    jobs_path = directory / "jobs.json"
    targets = [directory / "brief.json", directory / "campaign.json", strategy_path,
               directory / "execution-plan.md", directory / "brief.md", jobs_path]
    existing = [path for path in targets if path.exists()]
    if existing and not force:
        raise BriefError("输出已存在：%s；换一个 --campaign-id 或加 --force" % existing[0])
    jobs = build_jobs(plan, jobs_path=jobs_path, strategy_path=strategy_path,
                      accounts=campaign["accounts"], channels=interpretation["channels"],
                      data_dir=data_dir)
    plan_md = output_strategy.render_strategy(plan)
    gates = _gates(interpretation, plan, jobs)
    markdown = render(interpretation, plan, jobs, gates, directory)
    atomic_write_text(directory / "brief.json",
                      json.dumps(interpretation, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(directory / "campaign.json",
                      json.dumps(campaign, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(strategy_path, json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(directory / "execution-plan.md", plan_md)
    atomic_write_text(directory / "brief.md", markdown)
    atomic_write_text(jobs_path, json.dumps(jobs, ensure_ascii=False, indent=2) + "\n")
    return {
        "ok": True,
        "out": str(directory),
        "interpretation": interpretation,
        "plan": plan,
        "jobs": jobs,
        "gates": gates,
        "markdown": markdown,
    }


def _fmt_window(window):
    start = dt.datetime.fromisoformat(window["start"])
    end = dt.datetime.fromisoformat(window["end"])
    return "%s → %s（%s 小时）" % (start.strftime("%Y-%m-%d %H:%M %Z"),
                                 end.strftime("%Y-%m-%d %H:%M %Z"), window["hours"])


def render(interpretation, plan, jobs, gates, directory):
    mix = interpretation["mix_per_product_per_wave"]
    volume = interpretation["volume"]
    interval = volume.get("wave_interval_hours", 1)
    period = "天" if interval and interval >= 24 else "波"
    lines = [
        "# 营销简报：%s" % interpretation["brief"],
        "",
        "| 项 | 结果 |",
        "|---|---|",
        "| 产品 | %s |" % "、".join(interpretation["products"]["names"]),
        "| 渠道 | %s |" % "、".join(interpretation["channels"]),
        "| 时间窗 | %s |" % _fmt_window(interpretation["window"]),
        "| 波次 | %s 个%s波次 |" % (volume["wave_count"], "每日" if period == "天" else "整点"),
        "| X 总量 | %s 条（每%s %s 条，每产品 %s 条） |" % (
            volume["x_total"], period, volume["per_wave_x"], volume["per_product_per_wave_x"]),
        "| 每产品每%s | %s 原创 + %s 回帖 + %s 私信 |" % (
            period,
            mix["x/publish"], mix["x/reply"], mix["x/message"]),
        "| GitHub | %s 条回帖（不占 X 额度） |" % volume["github_total"],
        "| 原创上限 | 每%s每产品 %s 条；实际每%s合计 %s 条 |" % (
            period,
            interpretation["constraints"]["max_originals_per_wave_per_product"],
            period,
            plan["campaign"]["max_originals_per_wave"]),
        "",
        "## 目标",
        "",
        "- " + "、".join(interpretation["metrics"]),
        "",
        "## 策略",
        "",
        "- **X 原创**：每波每产品最多 1 条，按产品主题轮换；正文给可运行资产，不以关注或 Star 作交换。",
        "- **X 回帖**：回答目标人群正在讨论的问题；获得结果前不索取关注，不重复回复同一作者。",
        "- **X 私信**：只对具备明确资格的对象发一次低门槛邀请，整轮去重；执行路线不支持 DM 时该动作保持 blocked，不改发。",
        "- **GitHub**：在相关 issue 和讨论下回复，指向可运行 demo；不批量 @，不刷 Star。",
        "- **成功口径**：committed 只代表发出；粉丝和 Star 需要平台读数，未独立核对前保持 UNVERIFIED。",
        "",
        "## 假设与来源",
        "",
    ]
    if interpretation["assumptions"]:
        for row in interpretation["assumptions"]:
            lines.append("- **%s** = `%s`（%s）：%s" % (
                row["field"], json.dumps(row["value"], ensure_ascii=False),
                row["source"], row["why"]))
    else:
        lines.append("- 简报已给出全部关键字段，没有补默认值。")
    lines += [
        "",
        "## 波次表",
        "",
        "| 波次 | 开始 | X 条数 | GitHub 条数 |",
        "|---|---|---:|---:|",
    ]
    for wave, job in zip(plan["waves"], jobs["jobs"]):
        x_count = sum(value for key, value in job["targets"].items() if key.startswith("x/"))
        gh_count = sum(value for key, value in job["targets"].items() if key.startswith("github/"))
        lines.append("| %s | %s | %s | %s |" % (
            wave["id"], dt.datetime.fromisoformat(wave["at"]).strftime("%m-%d %H:%M"),
            x_count, gh_count))
    lines += [
        "",
        "## 执行门",
        "",
        "- 备料：%s / %s 条，缺 %s 条（%s）" % (
            gates["supply"]["materialized"], gates["supply"]["required_items"],
            gates["supply"]["missing"], gates["supply"]["status"]),
        "- 审批：0 / %s 波已签（%s）" % (
            gates["approval"]["required_waves"], gates["approval"]["status"]),
        "- 定时器：%s；只有首条 committed 回执后才能说“已启动”" % gates["arm"]["plan_status"],
        "",
        "## 产物",
        "",
        "- `%s`" % (directory / "brief.json"),
        "- `%s`" % (directory / "campaign.json"),
        "- `%s`" % (directory / "execution-plan.json"),
        "- `%s`" % (directory / "execution-plan.md"),
        "- `%s`" % (directory / "brief.md"),
        "- `%s`" % (directory / "jobs.json"),
        "",
        "## 下一步",
        "",
        "1. 备料：`mkt growth preparation-status --file %s --wave w01`" % (directory / "execution-plan.json"),
        "2. 预览：`mkt cycle jobs-preview --file %s`" % (directory / "jobs.json"),
        "3. Owner 审批：`mkt cycle jobs-approve --file %s --by <署名>`" % (directory / "jobs.json"),
        "4. 启动：`mkt cycle jobs-serve --file %s`" % (directory / "jobs.json"),
        "",
        "> 本命令只生成本地计划与作业配置：不发送、不审批、不创建定时器。",
    ]
    return "\n".join(lines) + "\n"
