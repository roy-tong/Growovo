#!/usr/bin/env python3
"""渠道注册表 —— 能力声明（架构文档 §2.3）。

status 三级（02 §6.2，诚实交付）：
  PROVEN     在真实账号跑通过（或模式来源已跑通且未改动逻辑）
  PORTED     模式已验证、框架化封装后未整跑（首跑清单见 03 文档 §5）
  UNVERIFIED 选择器/流程按公开 UI 编写，未实测；强制 dry-run 门槛
"""
REGISTRY = {
    "x": {
        "status": "PROVEN",
        "note": "vendor 引入 x-ops-automation，选择器与纪律为真实账号实测；"
                "stats 为 UNVERIFIED 读原语（read_stats：截图留证、首周人工对数后升级）",
        "actions": {"publish", "reply", "quote", "article", "message", "engage", "search", "inbox", "stats"},
        "transports": {"cdp", "browser-attach"},
    },
    "email": {
        "status": "PORTED",
        "note": "SMTP 写（newoutreach 模式）+ WebBridge/CDP 读（scan_inbox 模式）；默认 WebBridge 后台页",
        "actions": {"publish", "reply", "message", "inbox"},
        "transports": {"smtp", "browser-attach", "cdp"},
    },
    "reddit": {
        "status": "UNVERIFIED",
        "note": "old.reddit 选择器未实测；默认 WebBridge 后台页（--legacy-cdp 可退回调试浏览器）；engage 禁用；publish 日≤3",
        "actions": {"publish", "reply", "message", "search", "inbox"},
        "transports": {"browser-attach", "cdp", "api"},
    },
    "linkedin": {
        "status": "UNVERIFIED",
        "note": "写流程 UNVERIFIED，首跑需显式技术确认；默认 WebBridge 后台页（--legacy-cdp 可退回调试浏览器）；平台规则仅提示",
        "actions": {"publish", "reply", "message", "search", "inbox"},
        "transports": {"browser-attach", "cdp"},
    },
    "github": {
        # 安全语义按写原语取级（MCP 实跑门禁用）；读原语已在真实仓库实测
        "status": "UNVERIFIED",
        "note": "api 通道首发渠道；读原语 audit/search/inbox PROVEN（2026-10-12 实测）；"
                "reply 走统一写路径，首跑需人工盯 + 复核公开可见；凭据走 MKT_GITHUB_TOKEN",
        "actions": {"reply", "publish", "search", "inbox", "audit"},
        "transports": {"api", "browser-attach"},
    },
    "discord": {
        "status": "PROVEN",
        "action_status": {"reply": "UNVERIFIED"},
        "note": "WebBridge browser-attach 接管操作者已登录的 Discord Web 标签页；"
                "2026-11-20 夜间 6 频道实测；无官方 bot 授权路径，不做无人值守机器人；"
                "reply 目标须 channel_id:message_id，回读 serverId 作回执",
        "actions": {"publish", "reply", "inbox"},
        "transports": {"browser-attach"},
    },
    "hn": {
        # 安全语义按写原语取级；读原语 search 已于 2026-10-14 实测（Algolia 匿名只读）
        "status": "UNVERIFIED",
        "note": "发布与回复默认走 WebBridge 后台页（--legacy-cdp 可退回 CDP），搜索走 Algolia 公共 API"
                "（匿名只读，2026-10-14 实测）；publish 日≤1（Show HN 稀缺纪律），"
                "标题 ≤80 字符；engage/message 不实现（无 DM、投票操纵红线同 Reddit）",
        "actions": {"publish", "reply", "search", "inbox"},
        "transports": {"browser-attach", "cdp", "api"},
    },
    "douyin": {
        # 读原语（auth status / video list / comment list / search）2026-12-04 本机实测；
        # 写原语（video publish / comment create / comment reply）UNVERIFIED，首跑人工校准。
        "status": "UNVERIFIED",
        "note": "官方 douyin-open-cli（开放平台扫码授权，登录态 1 天有效）；"
                "投稿与评论走官方 OpenAPI，写操作必须 --yes，dry-run 只做本地预览；"
                "超时或 WRITE_OUTCOME_UNKNOWN 先回读，不自动重试；"
                "未报备商业合作、站外导流、AIGC 未标识按平台风控处理",
        "actions": {"publish", "reply", "search", "inbox"},
        "transports": {"douyin-cli"},
    },
}
