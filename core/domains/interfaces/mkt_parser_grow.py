"""Grow loop CLI subparser registrations extracted from mkt.py."""
from __future__ import annotations

import argparse
from pathlib import Path


def register(sub, ns):
    cmd_grow = ns.cmd_grow
    sp = sub.add_parser("grow", help="结果闭环：给事实和目标，自动执行、读数、交付日/周结果")
    gsub = sp.add_subparsers(dest="action", required=True)

    a = gsub.add_parser("detail",
                        help="单次运行详情页：只读投影 + 自包含 HTML（P0 页面）")
    a.add_argument("id", help="run_id")
    a.add_argument("--on", default="", help="按哪天判断新鲜度（默认今天）")
    a.add_argument("--html", default="", help="导出完全自包含 HTML（拒绝覆盖）")
    a.add_argument("--json", action="store_true", help="输出结构化投影 JSON")

    a = gsub.add_parser("reply",
                        help="回复统一入口：授权导入、人工改判、DNC、队列（只登记不发送）")
    rsub = a.add_subparsers(dest="reply_action", required=True)
    a = rsub.add_parser("import", help="导入授权回复文件（CSV/JSONL）；重复导入不新增")
    a.add_argument("file", help="回复文件路径（CSV/JSONL/JSON）")
    a.add_argument("--account", required=True, help="接收回复的账号 id")
    a.add_argument("--channel", default="email",
                   choices=["email", "x", "linkedin", "reddit", "github",
                            "discord", "hn"])
    a.add_argument("--by", required=True, help="导入人署名")
    a.add_argument("--authorization", required=True,
                   help="授权引用（工单/邮件/批次）")
    a.add_argument("--run", default="", help="关联 run id（关联不上进未关联队列）")
    a.add_argument("--ignore-unmapped", action="store_true",
                   help="忽略未映射列（默认拒绝，避免静默丢字段）")
    a.add_argument("--auto-dnc-structured", action="store_true",
                   help="结构化退订（如 List-Unsubscribe）直接登记 DNC")
    a.add_argument("--dry-run", action="store_true", help="只预演，不落盘")
    a.add_argument("--json", action="store_true")
    a = rsub.add_parser("link", help="给未关联回复补登 run/action_ref（追加版本，不改原文）")
    a.add_argument("reply_case_id")
    a.add_argument("--run", required=True, help="关联 run id")
    a.add_argument("--action-ref", default="", help="关联动作引用")
    a.add_argument("--by", required=True, help="补登人署名")
    a.add_argument("--authorization", required=True,
                   help="授权引用（工单/邮件/批次）")
    a.add_argument("--json", action="store_true")
    a = rsub.add_parser("review", help="人工改判分类候选（追加版本，保留原候选）")
    a.add_argument("reply_case_id")
    a.add_argument("--by", required=True)
    a.add_argument("--label", required=True,
                   choices=["interested", "not_interested", "unsubscribe",
                            "OOO", "question", "unknown"])
    a.add_argument("--note", default="")
    a.add_argument("--json", action="store_true")
    a = rsub.add_parser("dnc", help="确认退订并登记 DNC（写入抑制集；不提供解除）")
    a.add_argument("reply_case_id")
    a.add_argument("--by", required=True)
    a.add_argument("--reason", default="")
    a.add_argument("--json", action="store_true")
    a = rsub.add_parser("list", help="只读：统一回复队列")
    a.add_argument("--run", default="")
    a.add_argument("--state", default="", help="unresolved/dnc_pending 或精确状态")
    a.add_argument("--limit", type=int, default=0)
    a.add_argument("--json", action="store_true")
    a = rsub.add_parser("show", help="只读：单个回复案例与版本历史")
    a.add_argument("reply_case_id")
    a.add_argument("--json", action="store_true")

    a = gsub.add_parser("platforms", help="第一期能自动执行的平台白名单")
    a = gsub.add_parser("handoff-verovo", help="导出操作/业务事件/Askovo 上下文为 Verovo 未入账证据包")
    a.add_argument("id", help="run_id 或 campaign_id")
    a.add_argument("--out", required=True, help="新文件路径；拒绝覆盖")
    a = gsub.add_parser("launch", help="一条命令：预检→编译策略→生成执行计划与内容需求单")
    a.add_argument("id"); a.add_argument("--facts", required=True, help="产品事实包 JSON")
    a.add_argument("--goal", required=True, help="目标 id，如 awareness.followers")
    a.add_argument("--channels", default="x,email")
    a.add_argument("--target", type=float, default=None)
    a.add_argument("--window", type=int, default=None, help="目标窗口天数")
    a.add_argument("--actions-per-week", type=int, default=20)
    a.add_argument("--actions", default="", help="主渠道动作，逗号分隔：reply,publish（默认 reply）")
    a.add_argument("--account", default="", help="账号 id（账号库里的 id，用于健康闸）")
    a.add_argument("--handle", default="", help="X 账号 handle，用于每日自动读数")
    a.add_argument("--audience", default="us-west", help="受众时区目录 id")
    a.add_argument("--owner", default="", help="结果单收件邮箱")
    a.add_argument("--on", default="", help="启动日（默认今天）")
    a.add_argument("--skip-probe", action="store_true",
                   help="跳过环境探针，只建计划（首次实跑前先 doctor）")

    a = gsub.add_parser("agent", help="启用本机 Codex 自动找目标、生成、审稿和补队列")
    a.add_argument("id"); a.add_argument("--disable", action="store_true")
    a = gsub.add_parser("produce", help="立即生成并审稿补队列，不发送")
    a.add_argument("id"); a.add_argument("--on", default="")
    a.add_argument("--max-items", type=int, default=3)

    a = gsub.add_parser("start",
                        help="九步启动向导（不带 id）；带 id 时兼容旧版 v1 闭环")
    a.add_argument("id", nargs="?", default="",
                   help="旧版 v1 闭环 id（不填 = 走九步向导）")
    a.add_argument("--facts", required=True, help="产品事实包 JSON")
    a.add_argument("--goal", required=True, help="目标 id，如 awareness.followers")
    a.add_argument("--channels", default="")
    a.add_argument("--target", type=int, default=None)
    a.add_argument("--window", type=int, default=None, help="目标窗口天数")
    a.add_argument("--actions-per-week", type=int, default=None)
    a.add_argument("--owner", default=""); a.add_argument("--on", default="")
    a.add_argument("--go", action="store_true", default=None,
                   help="显式实跑标记；省略也默认 live，--dry-run 或 --preview 可预览（互斥）")
    a.add_argument("--run-id", default="", help="向导建的 run id（默认按产品名+日期）")
    a.add_argument("--action", dest="wizard_action", default="message",
                   help="向导的主渠道动作（默认 message）")
    a.add_argument("--account", default="", help="授权账号 id（账号健康/身份检查）")
    a.add_argument("--handle", default="", help="X handle（读数）")
    a.add_argument("--audience", default="us-west")
    a.add_argument("--schedule", choices=["foreground", "scheduled"],
                   default="foreground", help="前台常驻或生成计划任务文件")
    a.add_argument("--delivery", choices=["local", "email"], default="local",
                   help="日报订阅：默认本地文件；email 需单独授权")
    a.add_argument("--email-owner", default="")
    a.add_argument("--authorize-email", action="store_true",
                   help="单独授权邮件投递（向导本身不发送）")
    a.add_argument("--source-system", action="append", default=[],
                   help="已授权的业务事件来源（可重复）")
    a.add_argument("--dry-run", action="store_true",
                   help="只出九步计划，不写文件（默认行为，显式写更清楚）")
    a.add_argument("--apply", action="store_true", help="真的建计划（仍不 arm）")
    a.add_argument("--json", action="store_true")

    a = gsub.add_parser("tick", help="一步日循环：配额执行+自动读数+日结果+周结算（供 cron）")
    a.add_argument("id"); a.add_argument("--on", default="")
    a.add_argument("--deliver", action="store_true", help="同时投递周结果单（默认只落盘）")
    a = gsub.add_parser("arm", help="显式开闸（必须人署名；检查授权/账号健康/阻塞告警）")
    a.add_argument("id")
    a.add_argument("--by", default="", help="开闸人署名（必填；声明式身份）")
    a = gsub.add_parser("resume",
                        help="人工裁决后恢复 needs_attention/paused（必须署名；indeterminate 先裁决）")
    a.add_argument("id"); a.add_argument("--by", required=True)
    a.add_argument("--note", default="", help="处理了什么：哪条队列、结论、谁修的")
    a.add_argument("--after-reconciliation", default="",
                   help="已核对的事件 ID（mkt grow incident --list 里的 INC-…）")
    a = gsub.add_parser("incident",
                        help="运行告警：每条有唯一事件 ID 与人工恢复建议（只读）")
    a.add_argument("id"); a.add_argument("--list", action="store_true",
                                         help="列出告警（默认也是列）")
    a.add_argument("--on", default="")
    a.add_argument("--probe-login", action="store_true",
                   help="现场探测登录态（默认不碰浏览器）")
    a.add_argument("--json", action="store_true")
    a = gsub.add_parser("pause", help="一键暂停：下一轮 tick 不再选中任何条目")
    a.add_argument("id"); a.add_argument("--reason", default="")
    a.add_argument("--by", default="")
    a = gsub.add_parser("daily", help="今天的日结果（发布量/读数/供给/护栏）")
    a.add_argument("id"); a.add_argument("--on", default="")
    a = gsub.add_parser("decide", help="看完日结果后决定：继续任务 或 优化策略")
    a.add_argument("id"); a.add_argument("--action", dest="decision", required=True,
                                        choices=["continue", "optimize"])
    a.add_argument("--note", default="", help="为什么这样决定")
    a.add_argument("--by", default=""); a.add_argument("--on", default="")
    a.add_argument("--dry-run", action="store_true", help="只出提案，不落盘")
    a.add_argument("--json", action="store_true")
    a = gsub.add_parser("briefs", help="看内容需求单（agent 按这个生产）")
    a.add_argument("id")
    a = gsub.add_parser("stage", help="把内容写进按日队列（agent 供给入口，过门禁才落盘）")
    a.add_argument("id"); a.add_argument("--from", dest="from_file", required=True,
                                         help="内容文件：JSON 数组 / items / CSV(target,body)")
    a.add_argument("--date", default="", help="排期日 YYYY-MM-DD（默认今天）")
    a.add_argument("--channel", default="")
    a.add_argument("--action", dest="queue_action", default="")
    a.add_argument("--window", default="", help="如 20:00-23:00@us-west，缺省用全局窗口")
    a.add_argument("--by", default="agent")
    a.add_argument("--resolve-target", action="store_true",
                   help="target_text 缺失时打开原帖自动读取（只读）")
    a.add_argument("--strict", action="store_true",
                   help="结构分 <55 或未知公式时拒绝入队")
    a = gsub.add_parser("formulas", help="内容公式与配比（回复层/证明层）")
    a = gsub.add_parser("prospects", help="账号级候选：帖子契合度+作者主页+排序")
    a.add_argument("id")
    a.add_argument("--query", action="append", default=[],
                   help="搜索词，可重复；支持 since:/until: 操作符")
    a.add_argument("--limit", type=int, default=20)
    a.add_argument("--top", type=int, default=8)
    a.add_argument("--max-age-hours", type=float, default=48)
    a.add_argument("--min-likes", type=int, default=0)
    a.add_argument("--pages", type=int, default=1)
    a.add_argument("--no-enrich", action="store_true", help="不读作者主页（快，但账号分弱）")
    a.add_argument("--koc-only", action="store_true", help="只看 KOC（500–5k 粉丝）")
    a.add_argument("--all-accounts", action="store_true", help="不限 KOC，按总契合度排序")
    a.add_argument("--include-engaged", action="store_true",
                   help="包含已触达账号（默认排除，避免重复打扰）")
    a.add_argument("--min-followers", type=int, default=0)
    a.add_argument("--max-followers", type=int, default=0)
    a.add_argument("--exclude-seen-days", type=int, default=0,
                   help="排除最近 N 天已进过名单的 handle（0=不排除）")
    a.add_argument("--on", default=""); a.add_argument("--json", action="store_true")
    a = gsub.add_parser("koc", help="KOC 名单：已触达/未触达、分数与量级")
    a.add_argument("id"); a.add_argument("--json", action="store_true")
    a = gsub.add_parser("metrics", help="采集已发帖子的公开指标（查看/喜欢/回复）")
    a.add_argument("id"); a.add_argument("--days", type=int, default=7)
    a.add_argument("--limit", type=int, default=20)
    a.add_argument("--resolve", action="store_true",
                   help="先回原帖解析自己的帖子 URL 再采集")
    a.add_argument("--on", default=""); a.add_argument("--json", action="store_true")
    a = gsub.add_parser("learn", help="按公式/窗口归因，给出次日调参建议")
    a.add_argument("id"); a.add_argument("--on", default="")
    a.add_argument("--json", action="store_true")
    a = gsub.add_parser("targets", help="只读发现回复目标（X 搜索），产出候选清单")
    a.add_argument("id")
    a.add_argument("--query", action="append", default=[],
                   help="搜索词，可重复；支持 since:/until: 操作符")
    a.add_argument("--limit", type=int, default=10)
    a.add_argument("--max-age-hours", type=float, default=48)
    a.add_argument("--min-likes", type=int, default=0)
    a.add_argument("--min-replies", type=int, default=0)
    a.add_argument("--pages", type=int, default=1)
    a.add_argument("--on", default=""); a.add_argument("--json", action="store_true")
    a = gsub.add_parser("review", help="最近 N 天业务复盘（发布/读数/供给/决策/建议）")
    a.add_argument("id"); a.add_argument("--days", type=int, default=7)
    a.add_argument("--on", default=""); a.add_argument("--json", action="store_true")
    a = gsub.add_parser("daemon", help="前台常驻 tick（单实例锁；Ctrl-C 停止）")
    a.add_argument("id"); a.add_argument("--interval", type=int, default=30)
    a.add_argument("--no-deliver", action="store_true")
    a.add_argument("--once", action="store_true", help="只跑一轮（供测试/手动）")
    a = gsub.add_parser("events", help="授权产品事件：导入/清单/补 L1 回执（默认只校验不落盘）")
    esub = a.add_subparsers(dest="events_action", required=True)
    e = esub.add_parser("import", help="从 JSON/JSONL/CSV 导入产品事件（默认 dry-run）")
    e.add_argument("--from", dest="from_file", required=True,
                   help="事件文件：JSON 数组 / events 数组 / JSONL / CSV")
    e.add_argument("--allowed-source", action="append", default=[],
                   help="授权来源系统（source_system），可重复，如 product_export")
    e.add_argument("--by", default="", help="导入人署名（落盘必填，用于审计）")
    e.add_argument("--window-start", default="", help="只收该日期之后发生的事件")
    e.add_argument("--window-end", default="", help="只收该日期之前发生的事件")
    e.add_argument("--apply", action="store_true", help="真写入（默认只校验）")
    e.add_argument("--trusted-verifier", action="append", default=[],
                   help="操作员额外认可的核验方 id（可重复，追加到默认白名单）")
    e.add_argument("--json", action="store_true")
    e = esub.add_parser("list", help="已导入的产品事件与资格状态（只读）")
    e.add_argument("--id", default="", help="只看某个 run")
    e.add_argument("--json", action="store_true")
    e = esub.add_parser("sync", help="把账本 committed 记录补成 L1 凭证（默认 dry-run）")
    e.add_argument("--id", default=""); e.add_argument("--by", default="local-ledger")
    e.add_argument("--window-start", default=""); e.add_argument("--window-end", default="")
    e.add_argument("--apply", action="store_true"); e.add_argument("--json", action="store_true")

    a = gsub.add_parser("layers", help="三层结果汇总：L1 执行/L2 互动/L3 业务 + 激活归因（只读）")
    a.add_argument("id", nargs="?", default="", help="run id（不填=全部）")
    a.add_argument("--window-start", default=""); a.add_argument("--window-end", default="")
    a.add_argument("--json", action="store_true")

    a = gsub.add_parser("journey", help="一个人的进度归并：触达/回应/产品事件/抑制（只读）")
    a.add_argument("ref", help="邮箱、平台 ID 或 contact id，如 x:111")
    a.add_argument("--id", default="", help="只看某个 run")
    a.add_argument("--json", action="store_true")

    a = gsub.add_parser("qualify", help="人工改一条产品事件的资格（原事件不改，留审计；默认 dry-run）")
    a.add_argument("event_id", nargs="?", default="")
    a.add_argument("--list", action="store_true",
                   help="列出资格变更审计（可配 --event 过滤），只读")
    a.add_argument("--event", default="", help="--list：只看某条事件的变更历史")
    a.add_argument("--yes", action="store_true", help="计入")
    a.add_argument("--no", action="store_true", help="不计入")
    a.add_argument("--by", default="", help="谁判的（必填，审计用）")
    a.add_argument("--note", default="", help="依据（必填，如「内部测试账号」）")
    a.add_argument("--apply", action="store_true", help="真写入（默认只预演）")
    a.add_argument("--json", action="store_true")

    a = gsub.add_parser(
        "goal-exit",
        help="目标退出与个体旅程（G-NEXT-2）：契约/评估/停止记录（写入默认预演）")
    xsub = a.add_subparsers(dest="goal_exit_action", required=True)
    x = xsub.add_parser("contract", help="登记目标契约：什么算达成、观察窗口（默认只预演）")
    x.add_argument("--run", required=True, help="run id")
    x.add_argument("--goal-type", required=True,
                   choices=["signup", "activation", "paid"])
    x.add_argument("--target", type=int, default=1, help="目标事件条数（默认 1）")
    x.add_argument("--metric", default="", help="指标名（默认同事件类型）")
    x.add_argument("--label", default="", help="人读目标名")
    x.add_argument("--verify-state", default="",
                   help="只认该核验状态的事件，如 verified")
    x.add_argument("--window-start", required=True, help="观察窗口开始日 YYYY-MM-DD")
    x.add_argument("--window-end", required=True, help="观察窗口结束日 YYYY-MM-DD")
    x.add_argument("--attr-days", type=int, default=7, help="归因窗口天数（默认 7）")
    x.add_argument("--exit", action="append", default=[],
                   help="运行级退出声明 kind=source_ref[::subject_ref]，可重复")
    x.add_argument("--by", default="", help="登记人署名")
    x.add_argument("--note", default="")
    x.add_argument("--apply", action="store_true", help="真写入（默认只预演）")
    x.add_argument("--json", action="store_true")
    x = xsub.add_parser("evaluate", help="按契约评估一个对象（默认只算不落盘）")
    x.add_argument("--contract", required=True, help="契约 id（gec-…）")
    x.add_argument("--subject", required=True, help="邮箱、平台 ID 或 contact id")
    x.add_argument("--now", default="", help="按该时间判断（测试/复算）")
    x.add_argument("--apply", action="store_true",
                   help="真写入投影与停止记录（默认只预演）")
    x.add_argument("--json", action="store_true")
    x = xsub.add_parser("list", help="只读：目标契约清单")
    x.add_argument("--run", default="")
    x.add_argument("--json", action="store_true")
    x = xsub.add_parser("show", help="只读：单个契约与最新对象投影")
    x.add_argument("--contract", required=True)
    x.add_argument("--json", action="store_true")
    x = xsub.add_parser("view", help="只读：一个 run 的旅程视图（详情页同源）")
    x.add_argument("--run", required=True)
    x.add_argument("--limit", type=int, default=20)
    x.add_argument("--json", action="store_true")

    a = gsub.add_parser(
        "signal",
        help="信号证据包（G-NEXT-3）：登记/撤销/视图；写入默认预演")
    ssub = a.add_subparsers(dest="signal_action", required=True)
    sg = ssub.add_parser(
        "add", help="登记一条信号：来源、观察时间、原始摘录（默认只预演）")
    sg.add_argument("--source-family", required=True,
                   help="来源类别，如 reply / event / form / support")
    sg.add_argument("--source-ref", required=True, help="来源唯一引用（URL 或 ID）")
    sg.add_argument("--observed-at", default="",
                   help="来源观察时间（ISO8601）；缺失记 gap，不猜")
    sg.add_argument("--subject", default="", help="信号指向的对象（邮箱/账号 ID）")
    sg.add_argument("--identity-basis", default="",
                   choices=["", "verified_email", "account_id", "explicit_map"],
                   help="身份解析依据；不按相似名称或域名合并")
    sg.add_argument("--use", action="append", default=[],
                   choices=["personalization", "segmentation", "analysis"],
                   help="允许用途，可重复；默认仅 analysis")
    sg.add_argument("--consent", default="", help="同意记录引用（可空，空则记 gap）")
    sg.add_argument("--raw-file", default="", help="原始文本文件路径")
    sg.add_argument("--raw-text", default="", help="原始文本（与 --raw-file 二选一）")
    sg.add_argument("--raw-hash", default="", help="原始内容指纹（可选，自算优先）")
    sg.add_argument("--claim", action="append", default=[],
                   help="内容主张引用，可重复")
    sg.add_argument("--max-age-days", type=int, default=30,
                   help="信号有效期天数（默认 30）")
    sg.add_argument("--run", default="", help="关联 run id（可选）")
    sg.add_argument("--by", default="", help="登记人署名")
    sg.add_argument("--note", default="")
    sg.add_argument("--apply", action="store_true", help="真写入（默认只预演）")
    sg.add_argument("--json", action="store_true")
    sg = ssub.add_parser("list", help="只读：信号与预演视图（详情页同源）")
    sg.add_argument("--run", default="")
    sg.add_argument("--json", action="store_true")
    sg = ssub.add_parser("show", help="只读：单条信号及其权限")
    sg.add_argument("--signal", required=True)
    sg.add_argument("--json", action="store_true")
    sg = ssub.add_parser("revoke", help="撤销一个来源：此后其信号不可用于个性化")
    sg.add_argument("--source-family", required=True)
    sg.add_argument("--source-ref", required=True)
    sg.add_argument("--by", required=True, help="撤销人署名（必填）")
    sg.add_argument("--reason", default="", help="撤销原因")
    sg.add_argument("--apply", action="store_true", help="真写入（默认只预演）")
    sg.add_argument("--json", action="store_true")

    a = gsub.add_parser(
        "preview",
        help="变更预演（G-NEXT-3）：只读快照/stale 检查；不批准不执行")
    psub = a.add_subparsers(dest="preview_action", required=True)
    pv = psub.add_parser(
        "create", help="为一个 plan 生成变更预演快照（默认只预演，不写文件）")
    pv.add_argument("--plan", required=True, help="plan id")
    pv.add_argument("--change", action="append", default=[],
                   help="变更条目 op:kind:ref[:summary]，可重复")
    pv.add_argument("--permission", action="append", default=[],
                   help="执行所需权限，可重复（默认 plan.approve + plan.execute）")
    pv.add_argument("--approval-ref", default="",
                   help="已存在的审批引用（预演本身不产生审批）")
    pv.add_argument("--expires-at", default="", help="预演有效期（默认 24 小时）")
    pv.add_argument("--run", default="")
    pv.add_argument("--by", default="", help="生成人署名")
    pv.add_argument("--note", default="")
    pv.add_argument("--apply", action="store_true", help="真写入（默认只预演）")
    pv.add_argument("--json", action="store_true")
    pv = psub.add_parser("show", help="只读：一个预演的内容")
    pv.add_argument("--preview", required=True)
    pv.add_argument("--account", default="", help="按该账号检查")
    pv.add_argument("--workspace", default="", help="按该工作区检查")
    pv.add_argument("--json", action="store_true")
    pv = psub.add_parser("check", help="只读：预演是否仍 current/stale/过期")
    pv.add_argument("--preview", required=True)
    pv.add_argument("--account", default="")
    pv.add_argument("--workspace", default="")
    pv.add_argument("--json", action="store_true")
    pv = psub.add_parser("list", help="只读：预演清单、删除项与异常")
    pv.add_argument("--run", default="")
    pv.add_argument("--json", action="store_true")

    a = gsub.add_parser("experiment",
                        help="受控实验（G-04）：设计/批准/启动/观察/分析/清单；写入默认 dry-run")
    esub = a.add_subparsers(dest="experiment_action", required=True)
    e = esub.add_parser("design", help="预注册一个 GrowthExperiment（默认只校验）")
    e.add_argument("--id", dest="exp_id", required=True)
    e.add_argument("--hypothesis", required=True, help="假设：改什么、为什么")
    e.add_argument("--segment", required=True, help="目标人群/对象范围")
    e.add_argument("--mechanism", required=True, help="机制，如 content.mix_weights")
    e.add_argument("--baseline", required=True, help="对照或基线是什么")
    e.add_argument("--metric", required=True, help="主要指标")
    e.add_argument("--guardrail", required=True, help="护栏：什么情况算越界")
    e.add_argument("--start", required=True); e.add_argument("--end", required=True)
    e.add_argument("--min-sample", type=int, required=True,
                   help="预声明最小样本（少于它只能算探索）")
    e.add_argument("--limitations", required=True, help="分析局限")
    e.add_argument("--stop-conditions", required=True,
                   help="停止条件，逗号分隔")
    e.add_argument("--decision-rule", default="", help="判定规则（缺省按样本+护栏生成）")
    e.add_argument("--owner", default="")
    e.add_argument("--randomized", action="store_true", help="是否随机分组")
    e.add_argument("--assignment-ref", default="", help="随机分组记录在哪")
    e.add_argument("--apply", action="store_true"); e.add_argument("--json", action="store_true")
    e = esub.add_parser("approve", help="人审批准实验计划（绑定计划指纹）")
    e.add_argument("id"); e.add_argument("--by", required=True)
    e.add_argument("--note", default="")
    e.add_argument("--apply", action="store_true"); e.add_argument("--json", action="store_true")
    e = esub.add_parser("start", help="批准且计划未变才允许开跑")
    e.add_argument("id")
    e.add_argument("--apply", action="store_true"); e.add_argument("--json", action="store_true")
    e = esub.add_parser("observe", help="记一条观察（同一 evidence 只记一次）")
    e.add_argument("id"); e.add_argument("--note", required=True)
    e.add_argument("--value", type=float, default=None)
    e.add_argument("--evidence-ref", default=""); e.add_argument("--evidence-hash", default="")
    e.add_argument("--approximated", action="store_true")
    e.add_argument("--apply", action="store_true"); e.add_argument("--json", action="store_true")
    e = esub.add_parser("analyze", help="只读分析：口径、样本门槛、措辞（不自动下结论）")
    e.add_argument("id"); e.add_argument("--json", action="store_true")
    e = esub.add_parser("compare", help="冻结三种替代的比较上下文（§12.5；默认 dry-run）")
    e.add_argument("id")
    e.add_argument("--product", required=True)
    e.add_argument("--channels", default="x", help="渠道，逗号分隔")
    e.add_argument("--quota-actions", type=int, default=7,
                   help="冻结的每周动作配额")
    e.add_argument("--start", required=True); e.add_argument("--end", required=True)
    e.add_argument("--cost-basis", required=True, help="成本归集口径")
    e.add_argument("--apply", action="store_true"); e.add_argument("--json", action="store_true")
    e = esub.add_parser("metrics", help="§12.5 七项结果指标（只读；缺项 unknown）")
    e.add_argument("--run", default=""); e.add_argument("--start", default="")
    e.add_argument("--end", default="")
    e.add_argument("--json", action="store_true")
    e = esub.add_parser("list", help="实验清单（只读）")
    e.add_argument("--json", action="store_true")

    a = gsub.add_parser("change", help="策略改动（G-04）：清单/人审批准/回滚；写入默认 dry-run")
    csub = a.add_subparsers(dest="change_action", required=True)
    c = csub.add_parser("list", help="改动、批准与已应用证据（只读）")
    c.add_argument("id"); c.add_argument("--json", action="store_true")
    c = csub.add_parser("approve", help="批准当前提案里的某一项改动（按 change sha）")
    c.add_argument("id"); c.add_argument("--change", required=True,
                                         help="改动的 change_sha256（decide 输出里有）")
    c.add_argument("--by", required=True); c.add_argument("--on", default="")
    c.add_argument("--apply", action="store_true"); c.add_argument("--json", action="store_true")
    c = csub.add_parser("rollback", help="撤销上一次策略改动（不撤销已发外部动作）")
    c.add_argument("id"); c.add_argument("--change", default="",
                                         help="指定 change_id；缺省撤销最后一次")
    c.add_argument("--by", required=True); c.add_argument("--on", default="")
    c.add_argument("--apply", action="store_true"); c.add_argument("--json", action="store_true")

    a = gsub.add_parser("calibrate", help="读数人工对数：连续 7 个日历日（每日一计、缺日重置）后升级 PROVEN")
    a.add_argument("id"); a.add_argument("--followers", type=int, default=None,
                                         help="人在 X 后台手读到的粉丝数")
    a.add_argument("--mismatch", action="store_true", help="本次不一致")
    a.add_argument("--note", default=""); a.add_argument("--by", default="")
    a.add_argument("--on", default="")
    a = gsub.add_parser("status",
                        help="看进度：目标/配额/供给/心跳；--explain 给 C-01 状态解释")
    a.add_argument("id"); a.add_argument("--on", default="")
    a.add_argument("--explain", action="store_true",
                   help="C-01 状态解释：责任人/下一动作/阻断码/未决外部动作/告警")
    a.add_argument("--json", action="store_true")
    a = gsub.add_parser("report", help="结果单（默认最新一周）")
    a.add_argument("id"); a.add_argument("--week", type=int, default=None)
    a.add_argument("--on", default=""); a.add_argument("--json", action="store_true")
    a = gsub.add_parser("doctor", help="体检：环境/授权/读数/供给/心跳/队列")
    a.add_argument("id")
    a = gsub.add_parser("install", help="生成定时任务（launchd/cron），让 tick 自动跑")
    a.add_argument("id"); a.add_argument("--interval", type=int, default=30)
    a.add_argument("--load", action="store_true", help="同时装进 launchd（默认只生成文件）")

    a = gsub.add_parser("handoff",
                        help="Agent 主入口的伴随 GUI：只读风险摘要、handoff 生命周期与回链")
    hsub = a.add_subparsers(dest="handoff_action", required=True)
    c = hsub.add_parser("locate", help="只读：风险摘要、下一动作与 GUI 深链建议")
    c.add_argument("--run", default="", help="只看一个 run")
    c.add_argument("--limit", type=int, default=10)
    c.add_argument("--host", default="agent",
                   help="请求来源（agent/codex/claude-code/claude-desktop/remote）")
    c.add_argument("--companion-url", default="",
                   help="伴随 GUI 地址（如 http://127.0.0.1:8765）")
    c.add_argument("--json", action="store_true")
    c = hsub.add_parser("create",
                        help="创建 handoff（Agent 唤起 GUI 的上下文；不授予写权限）")
    c.add_argument("--object-type", required=True,
                   choices=["run", "reply_case", "ledger_ref"])
    c.add_argument("--object-id", required=True)
    c.add_argument("--entry-route", default="", help="缺省按对象类型生成")
    c.add_argument("--focus-ref", default="")
    c.add_argument("--action", dest="requested_action", default="",
                   choices=["reply.review", "reply.dnc", "run.pause",
                            "ledger.resolve", "run.resume"])
    c.add_argument("--allowed-action", action="append", default=[],
                   help="允许 GUI 执行的动作，可重复；缺省为 requested action")
    c.add_argument("--ttl", type=int, default=900, help="有效秒数")
    c.add_argument("--host", default="agent", help="请求来源")
    c.add_argument("--companion-url", default="")
    c.add_argument("--by", default="agent")
    c.add_argument("--json", action="store_true")
    c = hsub.add_parser("show", help="只读：handoff 状态与回执")
    c.add_argument("handoff_ref"); c.add_argument("--json", action="store_true")
    c = hsub.add_parser("list", help="只读：本机 handoff 列表")
    c.add_argument("--json", action="store_true")
    c = hsub.add_parser("revoke", help="撤销 handoff（保留历史，不删回执）")
    c.add_argument("handoff_ref"); c.add_argument("--by", required=True)
    c.add_argument("--reason", default=""); c.add_argument("--json", action="store_true")
    c = hsub.add_parser("resolve", help="回链：重新读取对象最新状态与处理回执")
    c.add_argument("handoff_ref"); c.add_argument("--json", action="store_true")

    a = gsub.add_parser("serve",
                        help="启动本机伴随 GUI（只读投影＋受控写；Ctrl-C 停止）")
    a.add_argument("--port", type=int, default=8765)
    a.add_argument("--dry-run", action="store_true", help="只打印路由清单，不启动")
    a.add_argument("--json", action="store_true", help="配合 --dry-run 输出路由 JSON")
    a.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    sp.set_defaults(fn=cmd_grow)

