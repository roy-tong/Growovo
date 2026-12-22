#!/usr/bin/env python3
"""Transport 通道注册表 —— 多种操作平台方式的显式抽象（05 §4，06 §4 通道储备库）。

ACTIVE 通道：当前架构内可用。
RESERVE 通道：已设计、未实现的备用路径——"当一条路走不通"时按降级决策表启用。
降级是内核内的确定性规则；规划层无权指定执行通道。
"""

TRANSPORTS = {
    # ---- ACTIVE ----
    "api": {
        "desc": "官方/开放 HTTP API（OAuth/PAT）",
        "credentials": "token（仅环境变量）",
        "risk": "中性（限额内）",
        "status": "PROVEN 读原语（github audit/inbox/search 实测）；写=UNVERIFIED",
        "tier": "ACTIVE",
    },
    "browser-attach": {
        "desc": "WebBridge 扩展桥接管操作者现有标签页（复用现有登录态，不默认新开页）",
        "credentials": "零（不读不存 cookie/token）",
        "risk": "高：真实指纹+真实会话，但不是平台许可路线；操作者自担风险",
        "status": "PROVEN（2026-11-20 夜间跑批：X 回复/原创、Discord 6 频道、GitHub 评论实测）",
        "tier": "ACTIVE",
    },
    "browser-cdp": {
        "desc": "CDP 接管真实浏览器（Playwright connect_over_cdp）",
        "credentials": "零（复用本机登录态）",
        "risk": "友好（真实指纹+真实会话）",
        "status": "PROVEN（X / Gmail web 已实测）",
        "tier": "ACTIVE",
    },
    "os-input": {
        "desc": "OS 级键鼠/Accessibility 模拟（macOS AppleScript/System Events）",
        "credentials": "零",
        "risk": "最像人；但无 DOM 选择器，必须截图留证",
        "status": "UNVERIFIED（transports/os_input.py 骨架）",
        "tier": "ACTIVE",
    },
    "protocol": {
        "desc": "应用层协议（SMTP 写 / IMAP 读）",
        "credentials": "app password（仅环境变量）",
        "risk": "中性（受服务商限额）",
        "status": "SMTP 写=PROVEN（1300 封量级模式）；IMAP 读=预留",
        "tier": "ACTIVE",
    },
    "hn-algolia": {
        "desc": "Hacker News 官方公开 API（Algolia，匿名只读）",
        "credentials": "零（无 token）",
        "risk": "读侧最低（公开只读端点）；只读，禁写",
        "status": "PROVEN（2026-10-14 实测，channels/hn.py search）",
        "tier": "ACTIVE",
    },
    "douyin-cli": {
        "desc": "抖音开放平台官方 CLI（douyin-open-cli，扫码授权）",
        "credentials": "本地登录态（CLI 管理，1 天有效；本仓库不读不存 token）",
        "risk": "低-中（官方开放平台通道；未报备商业合作/站外导流仍按平台规则处理）",
        "status": "读原语 PROVEN（2026-12-04 本机实测）；写原语 UNVERIFIED（首跑人工校准）",
        "tier": "ACTIVE",
    },
    # ---- RESERVE（06 文档 §4：一条路走不通时的备件库）----
    "webdriver": {
        "desc": "WebDriver 协议（Selenium/Playwright webdriver）驱动真实浏览器",
        "credentials": "零（复用登录态）",
        "risk": "中；连接协议与自动化指纹和 CDP 不同，可作 CDP 失联/被识别时的同族备件",
        "status": "RESERVE（未实现）",
        "tier": "RESERVE",
    },
    "rss-public": {
        "desc": "公共只读端点（Reddit .json、RSS/Atom、镜像站）",
        "credentials": "零",
        "risk": "读侧最低风险；只做 search/inbox 类只读，禁写",
        "status": "RESERVE（未实现）",
        "tier": "RESERVE",
    },
    "esp-api": {
        "desc": "ESP 事务邮件 API（SendGrid/Postmark 等）",
        "credentials": "API key（仅环境变量）",
        "risk": "官方通道、送达率高于裸 SMTP；成本按量",
        "status": "RESERVE（未实现；email 写通道第二备件）",
        "tier": "RESERVE",
    },
    "mobile-appium": {
        "desc": "移动端 App 自动化（adb/Appium）",
        "credentials": "零（复用 App 登录态）",
        "risk": "App 端风控面与 Web 不同（部分平台更宽）；维护成本高",
        "status": "RESERVE（未实现）",
        "tier": "RESERVE",
    },
    "integration": {
        "desc": "官方集成/平台原生能力（原生定时发帖、Buffer 类官方 API 连接器）",
        "credentials": "OAuth 授权",
        "risk": "最低（平台自己的白名单路径）；能力有限，多为发布类",
        "status": "RESERVE（未实现）",
        "tier": "RESERVE",
    },
    "semi-auto-ui": {
        "desc": "半自动：agent 准备（找目标/填内容/截图）+ 人工确认点击",
        "credentials": "零",
        "risk": "零（人点的）；速度=人速",
        "status": "RESERVE（LinkedIn Tier B 已用此模式，泛化为全渠道最后兜底）",
        "tier": "RESERVE",
    },
}

# 渠道 → 动作 → 降级链（首选在前，含 RESERVE 备件）。"*" 为该渠道缺省。
CHANNEL_TRANSPORTS = {
    "x": {"*": ["browser-attach", "browser-cdp", "webdriver", "api", "semi-auto-ui"]},
    "email": {
        "message": ["protocol", "esp-api", "browser-cdp", "semi-auto-ui"],
        "publish": ["protocol", "esp-api", "browser-cdp", "semi-auto-ui"],
        "reply": ["protocol", "esp-api", "browser-cdp", "semi-auto-ui"],
        "inbox": ["browser-attach", "browser-cdp", "protocol"],   # protocol=IMAP（预留）
        "*": ["browser-attach", "browser-cdp"],
    },
    "reddit": {
        "search": ["rss-public", "browser-cdp", "api"],
        "*": ["browser-attach", "browser-cdp", "api", "semi-auto-ui"],
    },
    "linkedin": {"*": ["browser-attach", "browser-cdp", "semi-auto-ui"]},  # 无个人 API；半自动即兜底
    "github": {"*": ["api", "browser-attach", "semi-auto-ui"]},  # api 即写读主通道；限额耗尽/无 token 时人工 web UI 兜底
    "discord": {"*": ["browser-attach", "semi-auto-ui"]},  # 无官方 bot 授权；只走操作者会话
    "hn": {
        # search 走 Algolia 公开只读 API；读回复、提交、回复默认走 WebBridge 后台页（可显式 legacy CDP）。
        "search": ["hn-algolia", "browser-cdp"],
        "*": ["browser-attach", "browser-cdp", "semi-auto-ui"],
    },
    "douyin": {
        # 官方 CLI 是唯一写通道；浏览器半自动只做人工兜底，不伪装成可执行路线。
        "*": ["douyin-cli", "semi-auto-ui"],
    },
    "desktop": {"*": ["os-input", "semi-auto-ui"]},
}


def chain(channel, action):
    """渠道×动作的降级链（ACTIVE 与 RESERVE 混列，按优先序）；未知渠道返回空列表。"""
    m = CHANNEL_TRANSPORTS.get(channel, {})
    return m.get(action) or m.get("*", [])


def active_chain(channel, action):
    """只返回 ACTIVE 状态的通道（当前可直接执行的）。"""
    return [t for t in chain(channel, action) if TRANSPORTS.get(t, {}).get("tier") == "ACTIVE"]


def primary(channel, action):
    c = chain(channel, action)
    return c[0] if c else None


def known(name):
    return name in TRANSPORTS


ROUTE_ALIASES = {
    "official_api": "api",
    "official-api": "api",
    "github_app": "api",
    "cdp": "browser-cdp",
    "legacy_cdp": "browser-cdp",
    "legacy-cdp": "browser-cdp",
    "browser_attach": "browser-attach",
    "webbridge": "browser-attach",
    "gmail_api": "gmail-api",
}


def canonical_route(name):
    """Return the stable route identity used by dispatch and receipt comparison."""
    normalized = str(name or "").strip().lower()
    return ROUTE_ALIASES.get(normalized, normalized)


# ---- S-04：把本产品的通道注册表声明给族级执行契约 --------------------------------------
# 家族契约只认四类适配器；这里是对本产品自身通道的诚实归类，不是平台许可声明。
ADAPTER_KINDS = {
    "api": "official_api",
    "integration": "official_api",
    "esp-api": "official_api",
    "protocol": "official_api",       # SMTP/IMAP 是标准协议，不是平台私有 API
    "rss-public": "external_service",
    "hn-algolia": "external_service",   # HN 的官方公开 API 由 Algolia 托管，不是账号 API
    "douyin-cli": "official_api",      # 抖音开放平台官方命令行，走官方 OpenAPI
    "webdriver": "browser_attested",
    "browser-attach": "browser_attested",
    "browser-cdp": "browser_attested",
    "os-input": "browser_attested",
    "semi-auto-ui": "browser_attested",
    "mobile-appium": "browser_attested",
}

# 动作 → 族级能力（家族层只有 search/read/publish/reply/readback 五种）。
ACTION_CAPABILITY = {
    "publish": "publish",
    "quote": "publish",
    "article": "publish",
    "message": "publish",
    "reply": "reply",
    "engage": "reply",
    "search": "search",
    "read": "read",
    "inbox": "read",
    # audit / stats 都是只读原语：GitHub audit 走 api 已实测，X stats 读页面 DOM 并截图留证。
    "audit": "read",
    "stats": "read",
}

# 每个通道自己能做什么：按通道声明，不因为它在某条动作链里出现就推断它全能。
TRANSPORT_CAPABILITIES = {
    "api": {"search", "read", "publish", "reply", "readback"},
    # browser-attach 只读也只到「读当前页面/收件箱」，不做关键词搜索。
    "browser-attach": {"publish", "reply", "read", "readback"},
    "browser-cdp": {"search", "read", "publish", "reply", "readback"},
    "os-input": {"publish", "reply"},
    "protocol": {"publish", "reply", "read"},
    "webdriver": {"search", "read", "publish", "reply"},
    "rss-public": {"search", "read"},
    "hn-algolia": {"search", "read"},
    "douyin-cli": {"search", "read", "publish", "reply", "readback"},
    "esp-api": {"publish", "reply"},
    "mobile-appium": {"publish", "reply"},
    "integration": {"publish"},
    "semi-auto-ui": {"publish", "reply"},
}

SELECTION_BOUNDARY = ("选择顺序来自本产品的实测证据（rank）；声明不是平台许可，"
                      "选出来也不等于能发出去，账号授权与平台规则照旧")


def _execution_module():
    from core import knowledge_bridge
    return knowledge_bridge.load_content_module("execution")


def profiles(channel, action, *, tier="ACTIVE"):
    """把渠道×动作的降级链转成族级执行能力声明；链条先后即 rank。

    ``tier=None`` 保留 RESERVE 备件（只做盘点用），默认只声明 ACTIVE 通道，
    与实际能执行的集合一致。
    """
    cap = ACTION_CAPABILITY.get(action)
    rows = []
    for index, name in enumerate(chain(channel, action)):
        spec = TRANSPORTS.get(name)
        if not spec or (tier and spec.get("tier") != tier):
            continue
        caps = set(TRANSPORT_CAPABILITIES.get(name) or ())
        if cap and cap not in caps:
            # 链条里出现但没声明该能力：不当候选，也不假装能执行。
            continue
        rows.append({
            "adapter_id": name,
            "kind": ADAPTER_KINDS.get(name, "browser_attested"),
            "platform": str(channel or ""),
            "capabilities": sorted(caps),
            "permission": str(spec.get("credentials") or "unknown"),
            "note": "tier=%s; risk=%s; status=%s" % (
                spec.get("tier"), spec.get("risk"), spec.get("status")),
            "rank": index,
        })
    return rows


def selection(channel, action, *, tier="ACTIVE", required=None):
    """渠道×动作该走哪条通道：共享选择器在就用共享的，不在就本地按链条顺序。

    两种路径的选择结果必须一致（rank 就是链条顺序）；结果里如实写 ``source``。
    """
    cap = ACTION_CAPABILITY.get(action)
    rows = profiles(channel, action, tier=tier)
    wanted = [str(x) for x in (required or ([cap] if cap else []))]
    if cap is None:
        return {"schema": "", "source": "local", "channel": str(channel),
                "action": str(action), "selected": None, "fallbacks": [],
                "missing": [], "reason": "动作未登记族级能力：%s" % action,
                "boundary": SELECTION_BOUNDARY}
    module = _execution_module()
    if module is not None:
        settled = [module.profile(row["adapter_id"], row["kind"], row["platform"],
                                  row["capabilities"], permission=row["permission"],
                                  note=row["note"], rank=row["rank"])
                   for row in rows]
        got = module.select(settled, wanted)
        got.update(source="shared", channel=str(channel), action=str(action),
                   boundary=SELECTION_BOUNDARY)
        return got
    ready = [row for row in rows if set(wanted) <= set(row["capabilities"])]
    ready.sort(key=lambda row: (row["rank"], row["adapter_id"]))
    chosen = ready[0] if ready else None
    return {"schema": "", "source": "local", "channel": str(channel),
            "action": str(action), "selected": chosen, "fallbacks": ready[1:],
            "missing": ([] if chosen else sorted(wanted)),
            "reason": "ovo_content.execution not importable; 按本地链条顺序选择",
            "boundary": SELECTION_BOUNDARY}


def selected_transport(channel, action, *, tier="ACTIVE"):
    """选择结果里的通道名；选不出来返回空字符串（调用方据此如实报告）。"""
    got = selection(channel, action, tier=tier)
    return str((got.get("selected") or {}).get("adapter_id") or "")


def selection_map(pairs):
    """一批 (channel, action) 的选择摘要，供波次回执/能力公告直接落盘。"""
    out = {}
    for channel, action in pairs:
        key = "%s/%s" % (channel, action)
        if key in out:
            continue
        got = selection(channel, action)
        row = got.get("selected") or {}
        out[key] = {
            "selected": str(row.get("adapter_id") or ""),
            "kind": str(row.get("kind") or ""),
            "rank": row.get("rank"),
            "fallbacks": [str((f or {}).get("adapter_id") or "")
                          for f in got.get("fallbacks") or []],
            "missing": list(got.get("missing") or []),
            "source": got.get("source"),
            "ordering": got.get("ordering"),
        }
    return out
