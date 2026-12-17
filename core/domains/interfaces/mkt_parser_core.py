"""Core CLI subparser registrations extracted from mkt.py."""
from __future__ import annotations

import argparse
from pathlib import Path


def register(sub, ns):
    add_execution_arguments = ns.add_execution_arguments
    cmd_action = ns.cmd_action
    cmd_artifact = ns.cmd_artifact
    cmd_brief = ns.cmd_brief
    cmd_campaign = ns.cmd_campaign
    cmd_check = ns.cmd_check
    cmd_collect = ns.cmd_collect
    cmd_contacts = ns.cmd_contacts
    cmd_content = ns.cmd_content
    cmd_cycle = ns.cmd_cycle
    cmd_demo = ns.cmd_demo
    cmd_doctor = ns.cmd_doctor
    cmd_exp = ns.cmd_exp
    cmd_init = ns.cmd_init
    cmd_ledger = ns.cmd_ledger
    cmd_link = ns.cmd_link
    cmd_next = ns.cmd_next
    cmd_opportunity = ns.cmd_opportunity
    cmd_outreach = ns.cmd_outreach
    cmd_pause = ns.cmd_pause
    cmd_plan = ns.cmd_plan
    cmd_policy = ns.cmd_policy
    cmd_proof = ns.cmd_proof
    cmd_queue = ns.cmd_queue
    cmd_report = ns.cmd_report
    cmd_result = ns.cmd_result
    cmd_review = ns.cmd_review
    cmd_review_ops = ns.cmd_review_ops
    cmd_runtime = ns.cmd_runtime
    cmd_signal_interpretation = ns.cmd_signal_interpretation
    cmd_status = ns.cmd_status
    cmd_strategy = ns.cmd_strategy
    cmd_supply = ns.cmd_supply
    cmd_validation = ns.cmd_validation
    cmd_value_chain = ns.cmd_value_chain
    cmd_voice = ns.cmd_voice
    cmd_work_demo = ns.cmd_work_demo
    sp = sub.add_parser("status", help="账本聚合")
    sp.add_argument("--format", choices=["json", "md"], default="json",
                    help="md = 给人看的表格")
    sp.set_defaults(fn=cmd_status)
    sp = sub.add_parser("check", help="CDP 会话检查（X/Gmail/Reddit/LinkedIn/HN 登录态）")
    sp.set_defaults(fn=cmd_check)
    sp = sub.add_parser("pause", help="全局暂停总闸（一切写操作拒跑）")
    sp.add_argument("--on", nargs="?", const=True, default=False,
                    help="暂停；可直接跟原因 `--on '原因'`，或 `--on --reason '原因'`")
    sp.add_argument("--off", action="store_true", help="恢复")
    sp.add_argument("--reason", default="")
    sp.set_defaults(fn=cmd_pause)
    sp = sub.add_parser("report", help="一页纸运营报告（近 24h 账本/异常/暂停态）")
    sp.add_argument("--hours", type=int, default=24)
    sp.add_argument("--format", choices=["json", "md"], default="json",
                    help="md = 给人看的报告")
    sp.set_defaults(fn=cmd_report)
    sp = sub.add_parser("demo", help="零网络零账号演示：计划校验→人审闸门→成功投递→三道拦截→账本与日结果卡")
    sp.set_defaults(fn=cmd_demo)
    sp = sub.add_parser("work-demo", help="零网络 GTM Work OS：上下文→工作单→SOP→交付→交接→KPI→plan/queue")
    sp.set_defaults(fn=cmd_work_demo)
    sp = sub.add_parser("doctor", help="环境体检：内核/数据/凭据/CDP/暂停态（--selftest 连跑单测）")
    sp.add_argument("--selftest", action="store_true", help="附带跑全部离线单测")
    sp.set_defaults(fn=cmd_doctor)

    sp = sub.add_parser("plan", help="计划：新建/校验/查看/列表/审批/撤销")
    sp.add_argument("action", choices=["new", "lint", "show", "list", "approve", "revoke"])
    sp.add_argument("--id", help="plan_id")
    sp.add_argument("--file", help="lint/show 直接指定计划文件")
    sp.add_argument("--goal", help="new：一句话目标（如「拿到 20 个激活」）")
    sp.add_argument("--hypothesis", help="new：可证伪假设")
    sp.add_argument("--beachhead", help="new：单一 beachhead（不铺多线）")
    sp.add_argument("--org"); sp.add_argument("--persona"); sp.add_argument("--audience")
    sp.add_argument("--channel", default="email")
    sp.add_argument("--wave-action", dest="wave_action", default="message")
    sp.add_argument("--size", type=int, default=10)
    sp.add_argument("--queue", help="new：队列路径（默认 data/queues/<id>-w1.json）")
    sp.add_argument("--metric"); sp.add_argument("--target"); sp.add_argument("--stop")
    sp.add_argument("--content-policy", dest="content_policy")
    sp.add_argument("--evidence-grade", dest="evidence_grade")
    sp.add_argument("--by", help="approve/revoke：审批人署名")
    sp.add_argument("--account", help="approve：绑定的实际执行账号")
    sp.add_argument("--workspace", help="approve：绑定的执行工作区")
    sp.add_argument("--note"); sp.add_argument("--days", type=int, help="批准有效期（天）")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(fn=cmd_plan)

    sp = sub.add_parser("queue", help="队列：编辑期门禁（lint）与模板生成（build）")
    sp.add_argument("action", choices=["lint", "build", "run"])
    sp.add_argument("path", nargs="?", help="lint/run：队列文件路径")
    sp.add_argument("--campaign"); sp.add_argument("--channel", default="email")
    sp.add_argument("--wave-action", dest="wave_action", default="message")
    sp.add_argument("--template", help="build：正文模板（{列名} 变量）")
    sp.add_argument("--subject-template", dest="subject_template",
                    help="build：邮件主题模板（可选，同样支持 {列名}）")
    sp.add_argument("--targets", help="build：目标 CSV（target/email + 变量列）")
    sp.add_argument("--out", help="build：输出路径（相对路径按工作台 data/ 解析；"
                                  "默认 data/queues/<campaign>.json）")
    sp.add_argument("--id-prefix", dest="id_prefix")
    sp.add_argument("--max-len", dest="max_len", type=int)
    sp.add_argument("--force", action="store_true")
    add_execution_arguments(sp)
    sp.add_argument("--routine", action="store_true", help="run：使用工作区日常营销常驻授权；其他安全门不变")
    sp.add_argument("--only", help="run：只跑指定 id/target")
    sp.add_argument("--allow-unverified", dest="allow_unverified", action="store_true",
                    help="run：UNVERIFIED 渠道实跑（首跑人工在场）")
    sp.add_argument("--resume-batch", dest="resume_batch", action="store_true",
                    help="run：人工核实上一批的未知回执/审计缺口后，清除批次阻塞标记继续")
    sp.add_argument("--transport", choices=["browser-attach"],
                    help="run：显式使用当前浏览器现有标签页；授权走 owner-attested")
    sp.set_defaults(fn=cmd_queue)

    sp = sub.add_parser("action", help="单条写动作（与队列同一套门禁/审批/账本）")
    sp.add_argument("channel",
                    choices=["x", "reddit", "linkedin", "github", "hn", "discord", "douyin"])
    sp.add_argument("action", choices=["publish", "reply", "quote", "article", "message", "engage"])
    sp.add_argument("--target", help="reply/quote/message 的目标（URL / issue:o/r#N）")
    sp.add_argument("--text"); sp.add_argument("--text-file")
    sp.add_argument("--title"); sp.add_argument("--url")
    sp.add_argument("--media", action="append", default=[], help="本地图片/视频路径，可重复")
    sp.add_argument("--subreddit"); sp.add_argument("--number", type=int)
    sp.add_argument("--campaign")
    sp.add_argument("--account", default="", help="执行账号；routine policy 按此精确匹配")
    add_execution_arguments(sp)
    sp.add_argument("--routine", action="store_true", help="使用日常营销常驻授权；付款/合同等不适用")
    sp.add_argument("--platform-user-id", default="",
                    help="平台用户 ID；策略声明 identity 时用于核对账号身份")
    sp.add_argument("--allow-unverified", dest="allow_unverified", action="store_true")
    sp.add_argument("--extra", nargs="*", help="透传 vendor（x message/engage）")
    sp.add_argument("--transport", choices=["browser-attach", "cdp"],
                    help="显式复用当前浏览器现有标签页；授权走 owner-attested；cdp 为旧调试浏览器")
    sp.add_argument("--legacy-cdp", action="store_true",
                    help="显式使用 9222/--cdp-url 调试浏览器（旧 vendor 通道；默认走 WebBridge 受管标签）")
    sp.add_argument("--session", default="", help="browser-attach：WebBridge 会话名；默认读 cycle 策略")
    sp.add_argument("--actor", default="", help="browser-attach：外部对象标识，用于每对象额度")
    sp.set_defaults(fn=cmd_action)

    sp = sub.add_parser("proof", help="Prove Anything：只读导出可复核增长证明包")
    proof_sub = sp.add_subparsers(dest="proof_action", required=True)
    a = proof_sub.add_parser("export", help="导出一个 run/campaign；不执行外部动作")
    a.add_argument("run_id")
    a.add_argument("--out", required=True, help="新目录；拒绝覆盖")
    a.add_argument("--by", required=True, help="具名证明复核人")
    a.add_argument("--classification", choices=["private", "synthetic", "public-redacted"], default="private")
    a.set_defaults(fn=cmd_proof)

    sp = sub.add_parser("review-ops", help="求评/暖回访：证据资格、未批准队列与私有反馈投影")
    review_sub = sp.add_subparsers(dest="review_action", required=True)
    a = review_sub.add_parser("check", help="检查候选并写新目录；不执行外部动作")
    a.add_argument("file", help="候选 JSON 数组")
    a.add_argument("--legacy-root", required=True, help="旧 sent_log/suppress 所在目录")
    a.add_argument("--out", required=True, help="新的空输出目录")
    a.add_argument("--campaign", default="expert_review_v2")
    a.add_argument("--now", default="", help="测试/复核用 ISO 时间；默认当前时间")
    a = review_sub.add_parser("feedback", help="从已人工确认回复生成私有反馈草稿")
    a = review_sub.add_parser("run", help="按配置生成一轮资格报告与反馈；不发送")
    a.add_argument("config", help="运行配置 JSON")
    a.add_argument("--now", default="", help="测试/复核用 ISO 时间；默认当前时间")
    sp.set_defaults(fn=cmd_review_ops)

    sp = sub.add_parser("collect", help="本地 collector：链接跳转/事件 webhook/CSV 导入")
    sp.add_argument("action", choices=["serve", "event", "import"])
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8787)
    sp.add_argument("--token", help="serve：Bearer token（或 MKT_COLLECT_TOKEN）")
    sp.add_argument("--json", help="event：事件 JSON")
    sp.add_argument("--source", choices=["plausible", "posthog"], help="import：数据源")
    sp.add_argument("--csv", help="import：CSV 文件")
    sp.add_argument("--campaign")
    sp.add_argument("--event-map", dest="event_map",
                    help="posthog：事件名映射，如 user_signed_up=signup,activated=activation")
    sp.add_argument("--dry-run", dest="dry_run", action="store_true")
    sp.set_defaults(fn=cmd_collect)

    sp = sub.add_parser("campaign", help="Campaign 视图：计划/队列/账本/结果合一")
    sp.add_argument("action", choices=["show", "report", "next"])
    sp.add_argument("campaign")
    sp.add_argument("--out", help="report：写入文件（相对路径按当前目录解析，"
                                  "如 reports/<campaign>.md）")
    sp.add_argument("--format", choices=["json", "md"], default=None)
    sp.add_argument("--json", action="store_true", help="next：输出 JSON")
    sp.set_defaults(fn=cmd_campaign)

    sp = sub.add_parser("review", help="人审预览：队列逐条过门禁 + 已有留证")
    sp.add_argument("campaign")
    sp.add_argument("--out", help="写入文件（相对路径按当前目录解析；缺省打印到 stdout）")
    sp.set_defaults(fn=cmd_review)

    sp = sub.add_parser("ledger", help="账本：indeterminate 人工裁决")
    sp.add_argument("action", choices=["resolve", "list"])
    sp.add_argument("ref", nargs="?", help="resolve：账本 ref")
    sp.add_argument("--result", choices=["committed", "failed", "suppressed", "bounced", "no-dm"])
    sp.add_argument("--by"); sp.add_argument("--note")
    sp.add_argument("--all", action="store_true", help="list：全部记录（默认只看 indeterminate）")
    sp.set_defaults(fn=cmd_ledger)

    sp = sub.add_parser("link", help="追踪链接：生成带 utm 的链接并落盘")
    sp.add_argument("action", choices=["create", "list"])
    sp.add_argument("--campaign"); sp.add_argument("--channel"); sp.add_argument("--url")
    sp.add_argument("--content"); sp.add_argument("--medium"); sp.add_argument("--term")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_link)

    sp = sub.add_parser("init", help="初始化工作区：建目录/报凭据缺口/给下一步")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_init)

    sp = sub.add_parser("next", help="现在该做什么（状态机）")
    sp.add_argument("--campaign"); sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_next)
    sp = sub.add_parser("contacts", help="线索库：add/find/dnc/mark/import")
    sp.add_argument("action", choices=["add", "find", "dnc", "mark", "import"])
    sp.add_argument("--json", help="add/mark 的 JSON 字段")
    sp.add_argument("--platform"); sp.add_argument("--value")
    sp.add_argument("--org"); sp.add_argument("--text")
    sp.add_argument("--all", action="store_true", help="find 含 DNC")
    sp.add_argument("--contact-id")
    sp.add_argument("--file", help="import 旧格式文件（er-batch）")
    sp.set_defaults(fn=cmd_contacts)




    sp = sub.add_parser("brief", help="一句话营销简报：意图→研究/触达/互动/campaign（不发送）")
    sp.add_argument("text", help="一句话目标，例如：帮我营销推广 ovo")
    sp.add_argument("--start", default="", help="开始时间（带时区）；省略时从简报或默认窗口推断")
    sp.add_argument("--end", default="", help="结束时间（带时区）")
    sp.add_argument("--total", type=int, default=None, help="X 发送总量；省略时从简报或默认值推断")
    sp.add_argument("--goal", default="", help="覆盖目标：validate_demand/first_users/audience/launch")
    sp.add_argument("--shape", default="", help="覆盖形态：research/targeted_outreach/community_engagement/campaign")
    sp.add_argument("--originals-per-wave", type=int, default=None,
                    help="每波每产品原创上限；默认 1")
    sp.add_argument("--products", default="", help="逗号分隔的产品 id；默认按简报或产品目录")
    sp.add_argument("--channels", default="", help="逗号分隔：x,github；默认按简报")
    sp.add_argument("--catalog", default="", help="产品目录 JSON；默认 data/product-catalog.json")
    sp.add_argument("--repo", default="", help="本地产品仓库；从中建立产品档案")
    sp.add_argument("--profile", default="", help="产品档案 JSON；优先于工作区档案")
    sp.add_argument("--save-profile", action="store_true", help="把 --repo 建立的产品档案写入工作区")
    sp.add_argument("--intent", default="", help="宿主语义决策 JSON（growovo.brief-intent/1）")
    sp.add_argument("--out", default="", help="输出目录；默认 data/state/briefs/<形态或 campaign>")
    sp.add_argument("--id", default="", help="campaign id；默认按产品和开始时间生成")
    sp.add_argument("--now", default="", help="带时区的当前时间，用于解析「今天/明天」")
    sp.add_argument("--force", action="store_true", help="覆盖已存在的同名产物")
    sp.add_argument("--json", action="store_true", help="输出完整 JSON")
    sp.set_defaults(fn=cmd_brief)

    sp = sub.add_parser("strategy", help="策略：主渠道/冷启动/放大/风控/第一周")
    ssub = sp.add_subparsers(dest="action", required=True)
    a = ssub.add_parser("build", help="从产品事实包 + 复盘算出这一轮怎么打")
    a.add_argument("--facts", required=True, help="产品事实包 JSON（同 mkt gtm diagnose）")
    a.add_argument("--compose", action="store_true", help="根据当前场景组合策略，输出宿主请求或已核验提案")
    a.add_argument("--context", help="追加场景、资产与有效条件 JSON")
    source = a.add_mutually_exclusive_group()
    source.add_argument("--proposal", help="宿主提交的组合提案 JSON")
    source.add_argument("--planner-adapter", help="本地宿主适配器")
    a.add_argument("--retro-facts", default="", help="人工钉定的口径 JSON，用于「不做」清单")
    a.add_argument("--human-minutes", type=int, default=120)
    a.add_argument("--actions-per-week", type=int, default=20)
    a.add_argument("--out", default="")
    a.add_argument("--json", action="store_true", help="输出策略 JSON（供 mkt execute 用）")
    a.add_argument("--selection", default="", help="mkt goal select 写出的选择契约 JSON")
    a = ssub.add_parser("card", help="平台策略卡：节奏、上限、门禁、变现、证据与复核状态")
    a.add_argument("platform", choices=["xiaohongshu", "wechat", "zhihu", "douyin",
                                        "x", "reddit", "hackernews", "linkedin"])
    a.add_argument("--json", action="store_true")
    a = ssub.add_parser("cards", help="平台策略层覆盖表")
    a = ssub.add_parser("validate", help="校验策略层：claim 追溯、参数自洽、检测器实现")
    a.add_argument("--json", action="store_true")
    a = ssub.add_parser("knowledge", help="这次用的是哪一版平台口径：共享知识包或本地回落")
    a.add_argument("--json", action="store_true")
    a = ssub.add_parser("drift", help="本地策略卡与共享知识包的差异（只报告，不改本地）")
    a.add_argument("--json", action="store_true")
    a = ssub.add_parser("lifecycle", help="策略生命周期只读报告：命中、复验期、没测到的维度")
    a.add_argument("--days", type=int, default=14, help="回看的波次窗口（按夜间目录名）")
    a.add_argument("--json", action="store_true")
    a = ssub.add_parser("cadence", help="四周动作表")
    a.add_argument("--start", required=True, help="开始日期 YYYY-MM-DD")
    a.add_argument("--facts", default="")
    a.add_argument("--primary", default="")
    a.add_argument("--selection", default="", help="mkt goal select 写出的选择契约 JSON")
    a.add_argument("--actions-per-week", type=int, default=20)
    a.add_argument("--out", default="")
    sp.set_defaults(fn=cmd_strategy)




    sp = sub.add_parser("exp", help="用户经验：别人真跑过的做法，带出处与样本量")
    esub = sp.add_subparsers(dest="action", required=True)
    a = esub.add_parser("show", help="看某个平台的经验"); a.add_argument("platform")
    a = esub.add_parser("coverage", help="哪些平台已有经验")
    a = esub.add_parser("stale", help="哪些平台的经验该重采了")
    a = esub.add_parser("assess", help="只读资格复核：权利依据/确认人/时间/复核记录/来源域")
    a.add_argument("--file", required=True, help="单条经验 JSON")
    a.add_argument("--purpose", choices=["strategy", "craft", "experiment", "generalization"],
                   default="strategy")
    a.add_argument("--on", default="", help="资格评估日期 YYYY-MM-DD")
    a = esub.add_parser("adopt", help="给缺 knowledge_type 的旧记录补分类：多源实践/单源线索（默认 dry-run）")
    a.add_argument("--min-support", type=int, default=2)
    a.add_argument("--on", default="", help="采集核验日期 YYYY-MM-DD；默认今天")
    a.add_argument("--apply", action="store_true", help="写回 experience.jsonl")
    a.add_argument("--revisit-leads", action="store_true",
                   help="重新评估已标为单源线索的记录（补到第二个来源后可升级）")
    a.add_argument("--date-from-git", action="store_true",
                   help="缺失日期时用 git 首次记录日补 observed_at（date_basis 会写明）")
    a.add_argument("--json", action="store_true")
    a = esub.add_parser("usable", help="按内容工艺口径列出可用经验（多源实践，附复核等级）")
    a.add_argument("--platform", required=True)
    a.add_argument("--limit", type=int, default=10)
    a.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_exp)

    sp = sub.add_parser("voice", help="平台语气：怎么说话、开头怎么写、会不会像广告")
    vsub = sp.add_subparsers(dest="action", required=True)
    a = vsub.add_parser("show", help="看这个平台的语气画像")
    a.add_argument("platform")
    a = vsub.add_parser("draft", help="给三个开头骨架")
    a.add_argument("platform")
    a.add_argument("--hook", default=""); a.add_argument("--what", default=""); a.add_argument("--ask", default="")
    a = vsub.add_parser("lint", help="检查一段文字会不会被当成广告")
    a.add_argument("platform")
    a.add_argument("body", nargs="?", default="", help="要检查的正文（也可用 --text）")
    a.add_argument("--text", default=""); a.add_argument("--file", default="")
    a = vsub.add_parser("plain", help="检查有没有生造词：普通人第一次看到能不能看懂")
    a.add_argument("body", nargs="?", default="", help="要检查的正文（也可用 --text）")
    a.add_argument("--text", default=""); a.add_argument("--file", default="")
    a.add_argument("--json", action="store_true"); a.add_argument("--fix", action="store_true")
    sp.set_defaults(fn=cmd_voice)

    sp = sub.add_parser("content", help="内容运营：渠道规则、brief、审稿与多渠道路排期")
    csub = sp.add_subparsers(dest="action", required=True)
    a = csub.add_parser("rules", help="看某个渠道的内容规则")
    a.add_argument("channel", choices=["xiaohongshu", "wechat", "zhihu", "douyin", "blog"])
    a = csub.add_parser("brief", help="生成渠道原生内容 brief")
    a.add_argument("channel", choices=["xiaohongshu", "wechat", "zhihu", "douyin", "blog"])
    a.add_argument("--topic", required=True)
    a.add_argument("--audience", default="")
    a.add_argument("--product", default="")
    a.add_argument("--evidence", default="")
    a.add_argument("--cta", default="B", choices=["A", "B", "C"])
    a.add_argument("--title", default="")
    a.add_argument("--facts", default="",
                   help="产品事实 JSON（product/icp/value_events），决定读者与选题")
    a.add_argument("--json", action="store_true")
    a = csub.add_parser("review", help="整篇审稿：生成版本绑定清单，或校验填写后的记录")
    a.add_argument("channel", choices=["xiaohongshu", "wechat", "zhihu", "douyin", "blog"])
    a.add_argument("--file", default="")
    a.add_argument("--text", default="")
    a.add_argument("--title", default="")
    a.add_argument("--record", default="", help="填写后的审稿 JSON；省略时生成待填写清单")
    a = csub.add_parser("audit", help="审稿：元叙述、产品出场、标题、CTA、证据与联系方式")
    a.add_argument("channel", choices=["xiaohongshu", "wechat", "zhihu", "douyin", "blog"])
    a.add_argument("--file", default="")
    a.add_argument("--text", default="")
    a.add_argument("--title", default="")
    a.add_argument("--titles", default="", help="可选 JSON：{D2-01: 发布短标题}；用于多篇稿件标题检查")
    a.add_argument("--strict", action="store_true", help="把提醒也提升为阻断项")
    a.add_argument("--json", action="store_true")
    a = csub.add_parser("plan", help="生成多渠道路排期骨架")
    a.add_argument("--start", default="",
                   help="起始日期；省略=本地今天。指定过去日期即历史回放（会标注）")
    a.add_argument("--facts", default="",
                   help="产品事实 JSON（product/icp/value_events），决定读者与选题")
    a.add_argument("--days", type=int, default=14)
    a.add_argument("--channels", default="xiaohongshu,wechat,blog")
    a.add_argument("--cadence", default="evidence", choices=["evidence", "daily-two"],
                   help="evidence=平台策略层的证据档周节奏；daily-two=用户指定的小红书每天两篇战术")
    a.add_argument("--weekdays", default="",
                   help="按真实星期排班，如 mon,wed,sun（0=周一）；省略=按起始日第几天排")
    a.add_argument("--out", default="")
    a.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_content)

    sp = sub.add_parser("result", help="执行结果：平台动作/任务结果/业务结果三层")
    sp.add_argument("--campaign", default=""); sp.add_argument("--intent", default="")
    sp.add_argument("--subject", default=""); sp.add_argument("--since", default=""); sp.add_argument("--until", default="")
    sp.add_argument("--value-events", default="", help="逗号分隔的价值事件类型；默认统计所有已核验事件")
    sp.add_argument("--criteria", default="", help="可选学习指标 JSON 数组，不是产品生死门")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_result)

    sp = sub.add_parser("signal-interpret", help="只读语义候选校验：来源/主体/问题/替代/接触资格/商业分轨/去重")
    sp.add_argument("--candidates", required=True, help="宿主 Agent 结构化语义候选 JSON")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_signal_interpretation)

    sp = sub.add_parser("opportunity", help="需求发现：语义候选经校验后×产品事实；旧信号只作未验证匹配")
    sp.add_argument("--facts", required=True, help="产品事实 JSON")
    sp.add_argument("--signals", required=True, help="semantic_candidates 或旧五类信号 JSON")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_opportunity)

    sp = sub.add_parser("value-chain", help="本地价值交付链：研究→方案→授权复现→资产→授权交付→用户读回")
    sp.add_argument("action", choices=["run"], help="只运行绑定命令指纹的本地复现；不发送平台消息")
    sp.add_argument("--file", required=True, help="完整链 JSON（含命令级与交付级授权）")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_value_chain)

    sp = sub.add_parser("artifact", help="价值资产：校验或渲染教程/样例/测试/模板/对比/案例")
    sp.add_argument("action", choices=["lint", "render"])
    sp.add_argument("--file", required=True, help="价值资产 JSON")
    sp.set_defaults(fn=cmd_artifact)

    sp = sub.add_parser("policy", help="日常营销常驻授权：仅限授权账号/渠道/动作；付款等仍需人工")
    psub = sp.add_subparsers(dest="action", required=True)
    a = psub.add_parser("show")
    a = psub.add_parser("list-actions")
    a = psub.add_parser("enable"); a.add_argument("--by", required=True)
    a.add_argument("--actions", default="",
                   help="channel:action 逗号列表；不填只授权 email:message，其他动作必须显式列出")
    a.add_argument("--accounts", default="", help="可选：授权账号逗号列表")
    a.add_argument("--days", type=int, default=30,
                   help="授权有效天数（默认 30；0 表示不过期，需显式声明）")
    a.add_argument("--identity", action="append", default=[],
                   help="账号身份 account=platform:user_id，可重复")
    a.add_argument("--require-identity", action="store_true",
                   help="执行时必须提供匹配的平台用户 ID；未提供则拒绝")
    a.add_argument("--observe-account", action="store_true",
                   help="CDP 观测模式：不预绑定账号，执行时记录当前浏览器实际登录账号（仍需可读平台身份）")
    a = psub.add_parser("migrate-identity",
                        help="旧授权迁移：列出缺身份绑定的常驻授权，--apply 绑定后解阻真实发送")
    a.add_argument("--by", default="", help="执行迁移的人；--apply 时必填")
    a.add_argument("--identity", action="append", default=[],
                   help="account=platform:user_id，可重复；--apply 时必填")
    a.add_argument("--apply", action="store_true", help="真正写入（默认 dry-run 只报告）")
    a = psub.add_parser("identity", help="当前身份读取状态与最近一次探测结果（只读）")
    a = psub.add_parser("disable"); a.add_argument("--by", required=True)
    a = psub.add_parser("check"); a.add_argument("--channel", required=True); a.add_argument("--action-name", required=True)
    a.add_argument("--account", default="")
    a.add_argument("--platform-user-id", default="", help="用于核对策略声明的账号身份")
    sp.set_defaults(fn=cmd_policy)

    sp = sub.add_parser("cycle", help="夜间互动循环：通知优先 → 实时选路 → 额度/间隔 → 回读记账")
    cysub = sp.add_subparsers(dest="action", required=True)
    cysub.add_parser("smoke", help="离线自检窗口、间隔与空队列计划")
    a = cysub.add_parser("policy", help="生效策略、来源哈希、缺省键与自洽性问题（只读）")
    a.add_argument("--lint", action="store_true", help="运行策略 lint：目标、额度、过期规则与重复源")
    a.add_argument("--usage", action="store_true", help="汇总波次决策轨迹：目标、实际排程、缺口与跳过原因")
    a = cysub.add_parser("feasibility", help="大型定时任务签署前的计划可行性检查（只读，写回执）")
    a.add_argument("--file", required=True, help="作业配置 JSON")
    a = cysub.add_parser("quota", help="今夜与近一小时已用额度")
    a.add_argument("--now", default="", help="模拟当前时间，ISO 格式")
    cysub.add_parser("notifications", help="列出尚未确认投递的作业状态变化（只读）")
    a = cysub.add_parser("progress", help="用业务语言查看配额、备料、证据和恢复决定（只读）")
    a.add_argument("--limit", type=int, default=20)
    a.add_argument("--job-id", default="")
    a.add_argument("--wave", default="")
    a.add_argument("--type", dest="event_type", default="",
                   choices=["", "scope_check", "evidence_confirmation", "diagnosis",
                            "recovery_decision", "preparation", "verification", "execution_result"])
    a.add_argument("--technical", action="store_true", help="在人类可读输出中附技术原因")
    a = cysub.add_parser("ack-rate-limit", help="记录人工核验后的限流处置；不启动任务")
    a.add_argument("--night", required=True)
    a.add_argument("--channel", required=True, choices=["x", "github", "discord"])
    a.add_argument("--by", required=True)
    a.add_argument("--evidence", required=True)
    a = cysub.add_parser("report", help="按持久化波次确定性汇总目标、排程、回执与缺口（只读）")
    a.add_argument("--file", help="按指定定时合同结算，含未启动、过期和无波次文件的作业")
    a.add_argument("--night", default="", help="夜间起始日 YYYY-MM-DD；不填报最新有波次的一夜")
    a.add_argument("--scheduled-only", action="store_true",
                   help="只汇总定时波次；补发等辅助波次单独计数，不混入定时任务完成率")
    a = cysub.add_parser(
        "postmortem",
        help="收尾复盘：逐波回执、失败分类、业务读数、未决项与优化项（只读，只写复盘文件）")
    a.add_argument("--night", default="", help="夜间起始日 YYYY-MM-DD；不填报最新有波次的一夜")
    a.add_argument("--scheduled-only", action="store_true", help="只复盘定时波次")
    a.add_argument("--case-id", default="", help="关联真实任务资产库案例 id")
    a.add_argument("--by", default="", help="复盘人署名")
    a.add_argument("--out", default="", help="复盘文件；默认 data/state/postmortem/<night>.json")
    a.add_argument("--force", action="store_true", help="覆盖已有复盘（记录 supersedes）")
    # 子解析器统一由 build_parser 追加 --json（输出本就是 JSON），这里不再重复声明。
    a.add_argument("--now", default="", help=argparse.SUPPRESS)
    a = cysub.add_parser("receipts", help="按 wave 与账本独立核对回执；只读，不裁决、不重试")
    a.add_argument("--night", required=True, help="夜间起始日 YYYY-MM-DD")
    a.add_argument("--scheduled-only", action="store_true", help="只核对定时波次")
    a.add_argument("--live", action="store_true", help="调用支持的平台只读接口；不支持时明确 unknown")
    a = cysub.add_parser("observe", help="导入带证据的业务基线/终点观察；默认 dry-run，--apply 才追加")
    a.add_argument("--file", required=True, help="observed_at + metrics + source.evidence JSON")
    a.add_argument("--night", required=True)
    a.add_argument("--phase", required=True, choices=["baseline", "final"])
    a.add_argument("--by", required=True)
    a.add_argument("--apply", action="store_true")
    a = cysub.add_parser("readiness", help="只读判断待审批、可执行或阻断；不批准不发送")
    a.add_argument("--queue", default="", help="队列文件；不填用工作区默认队列")
    a.add_argument("--file", default="", help="作业配置 JSON；提供时按作业预览")
    a.add_argument("--job-id", default="", help="只评估指定作业")
    a.add_argument("--wave", default="", help="队列预览的波次标签")
    a.add_argument("--now", default="", help="模拟当前时间，ISO 格式")
    a.add_argument("--budget-sec", type=int, default=0,
                   help="单波最长秒数；0 用策略 window.budget_sec")
    a.add_argument("--max-actions", type=int, default=0)
    a.add_argument("--save", action="store_true", help="保存不可变 readiness 报告和 hash；仍不审批、不发送")
    a = cysub.add_parser("launch", help="统一投影 readiness、审批、回执和四层结果；不发送")
    a.add_argument("--file", required=True, help="作业配置 JSON")
    a.add_argument("--job-id", default="", help="只查看指定作业")
    a.add_argument("--now", default="", help="模拟当前时间，ISO 格式")
    a.add_argument("--save", action="store_true", help="保存本次 readiness 证据")
    a = cysub.add_parser("baseline-status", help="只读查看当天未签署源码基线")
    a.add_argument("--night", required=True, help="夜间起始日 YYYY-MM-DD")
    a = cysub.add_parser("baseline-rotate", help="Owner 具名轮换未签署源码基线；不启动任务")
    a.add_argument("--night", required=True, help="夜间起始日 YYYY-MM-DD")
    a.add_argument("--by", required=True)
    a.add_argument("--reason", required=True)
    a.add_argument("--expected-current", required=True, help="精确的当前源码指纹")
    a = cysub.add_parser("jobs-preview", help="按当前账本和账号额度推演逐波缺口")
    a.add_argument("--file", required=True)
    a = cysub.add_parser("jobs-approve", help="绑定指定波次的队列内容、账号、窗口和当前构建")
    a.add_argument("--file", required=True)
    a.add_argument("--by", required=True)
    a = cysub.add_parser("jobs-serve", help="由 Growovo 持续等待并执行到期作业，不依赖聊天会话")
    a.add_argument("--planner-adapter", help="窗口内选择下一项任务的宿主适配器 JSON")
    a.add_argument("--file", required=True, help="作业配置 JSON")
    a.add_argument("--now", default="", help=argparse.SUPPRESS)
    add_execution_arguments(a)
    a.add_argument("--max-jobs", type=int, default=1)
    a.add_argument("--poll-sec", type=float, default=5.0)
    a.add_argument("--once", action="store_true", help="只执行当前 tick，便于外部调度器或离线验收")
    a = cysub.add_parser("jobs-tick", help="执行持久作业配置中的到期作业；默认 live，--dry-run 预览")
    a.add_argument("--file", required=True, help="作业配置 JSON")
    a.add_argument("--now", default="", help="模拟 tick 时间，ISO 格式")
    add_execution_arguments(a)
    a.add_argument("--max-jobs", type=int, default=1)
    a.add_argument("--job-id", default="", help="只执行指定作业，避免定时触发误跑其他到期作业")
    a = cysub.add_parser("jobs-rebind",
                         help="代码变了但审批内容没变时，只重签构建与源码（内容变化会被拒）")
    a.add_argument("--file", required=True, help="作业配置 JSON")
    a.add_argument("--by", required=True, help="重签人（记录进审批历史的 rebinds）")
    a.add_argument("--now", default="", help=argparse.SUPPRESS)
    a = cysub.add_parser("jobs-status", help="查看持久作业与依赖状态（只读）")
    a.add_argument("--file", required=True, help="作业配置 JSON")
    a.add_argument("--now", default="", help="模拟状态时间，ISO 格式")
    cysub.add_parser("pending-auth", help="三平台 owner-attested 授权窗口（只读）")
    a = cysub.add_parser("attach", help="列出现有标签页并读三平台身份（只读，不新建标签页）")
    a.add_argument("--session", default="", help="WebBridge 会话名；默认 ovo-night-run")
    a = cysub.add_parser("inbox", help="只读收集通知回复并合并进队列（不发送）")
    a.add_argument("--lookback-hours", type=int, default=0, help="回看小时数；不填用策略值")
    a.add_argument("--queue", default="", help="队列文件；默认 data/state/engagement-queue.json")
    a.add_argument("--session", default="", help="WebBridge 会话名；不填用策略值")
    a = cysub.add_parser("inbox-update", help="给已有空白入站行补正文，或带原因署名忽略（不发送）")
    a.add_argument("--file", required=True, help="JSON/JSONL：target/id + text 或 not_replied_reason")
    a.add_argument("--queue", default="")
    a.add_argument("--by", required=True, help="补写或忽略的操作者署名")
    a = cysub.add_parser("inbox-status", help="逐条查看入站草稿、排程、回执、忽略与对账状态（只读）")
    a.add_argument("--queue", default="")
    a.add_argument("--stale-minutes", type=int, default=60, help="待处理超过多少分钟算超龄")
    a = cysub.add_parser("enqueue", help="校验、去重并合并已准备草稿（只写本地队列）")
    a.add_argument("--file", required=True, help="JSON 数组、JSONL 或含 items 数组的 JSON")
    a.add_argument("--queue", default="")
    a.add_argument("--now", default="", help="入队时间，ISO 格式；不填用当前时间")
    a = cysub.add_parser("plan", help="把队列排成带间隔的执行计划（不发送）")
    a.add_argument("--queue", default="")
    a.add_argument("--now", default="", help="模拟当前时间，ISO 格式")
    a.add_argument("--budget-sec", type=int, default=0,
                   help="单波最长秒数；0 用策略 window.budget_sec")
    a.add_argument("--max-actions", type=int, default=0, help="本波最多动作数；0 用策略上限")
    a.add_argument("--campaign", default="")
    a = cysub.add_parser("run", help="执行一波；默认 live，--dry-run 只列计划")
    a.add_argument("--now", default="", help="模拟当前时间，ISO 格式")
    a.add_argument("--queue", default="")
    a.add_argument("--wave", default="", help="波次标签，默认当前 HHMM")
    a.add_argument("--budget-sec", type=int, default=0,
                   help="单波最长秒数；0 用策略 window.budget_sec")
    a.add_argument("--max-actions", type=int, default=0)
    add_execution_arguments(a)
    a.add_argument("--session", default="", help="WebBridge 会话名；不填用策略值")
    a.add_argument("--prefetch", dest="prefetch", action="store_true", default=None,
                   help="执行期间按缺口后台预取 GitHub/内容候选")
    a.add_argument("--no-prefetch", dest="prefetch", action="store_false",
                   help="关闭本波后台预取")
    a.add_argument("--inbox", dest="auto_inbox", action="store_true", default=None,
                   help="本波排程前重新收集入站回复")
    a.add_argument("--no-inbox", dest="auto_inbox", action="store_false",
                   help="本波不重新收集；已准备的 inbox 行仍优先")
    a = cysub.add_parser("pace-run", help="使用 AIMD 自适应节奏执行队列（支持 45-48/h 巡航与 429 自动降档）")
    a.add_argument("--queue", required=True, help="队列 JSON 文件")
    a.add_argument("--channel", default="x", help="执行渠道，默认 x")
    a.add_argument("--profile", default="owner_attested_x_48",
                   choices=["owner_attested_x_48", "conservative"],
                   help="AIMD 节奏档位")
    a.add_argument("--account", default="", help="账号标识")
    a.add_argument("--max-items", type=int, default=480, help="本次最多提交条数")
    a.add_argument("--session", default="", help="WebBridge 会话名")
    add_execution_arguments(a)
    a = cysub.add_parser("pace-status", help="查看 AIMD 自适应节奏当前档位与冷却状态（只读）")
    a.add_argument("--channel", default="x")
    a.add_argument("--profile", default="owner_attested_x_48",
                   choices=["owner_attested_x_48", "conservative"])
    for _sub in cysub.choices.values():
        _sub.add_argument("--json", action="store_true", help="兼容参数：输出本就是 JSON")
    sp.set_defaults(fn=cmd_cycle)

    sp = sub.add_parser("supply", help="候选储备：挖掘目标与写作角度、看深度、挑候选、登记 KOC")
    susub = sp.add_subparsers(dest="action", required=True)
    a = susub.add_parser("stats", help="按渠道看可用候选、每夜需求与缺口")
    a.add_argument("--nights", type=int, default=3, help="按几晚容量计算；默认 3")
    a = susub.add_parser("readiness", help="分开投影候选、成稿与当波 eligible 供给（只读、不发送）")
    a.add_argument("--waves", type=int, default=3, help="投影未来几波；默认 3")
    a.add_argument("--now", default="", help="评估起点；窗口外自动取下一夜间窗口")
    a = susub.add_parser("mine", help="挖掘候选并入储备（不写队列、不发送）")
    a.add_argument("--channel", required=True, choices=["github", "x", "content"])
    a.add_argument("--query", action="append", default=[], help="覆盖默认查询，可重复")
    a.add_argument("--strategy", default="",
                   help="搜索策略 preset（见 data/policies/supply-strategy.json）；"
                        "不填用策略文件的 default")
    a.add_argument("--per-query", type=int, default=20, help="GitHub 每条查询取回条数")
    a.add_argument("--limit", type=int, default=12, help="X 每条查询最多保留条数")
    a.add_argument("--days", type=int, default=14, help="GitHub 只看最近几天创建的 issue")
    a.add_argument("--gap", type=float, default=0, help="查询间隔秒数；0 用各自默认值")
    a.add_argument("--session", default="", help="WebBridge 会话名；不填用策略值")
    a.add_argument("--ledger", default="", help="账本路径；默认 data/ledger.jsonl")
    a = susub.add_parser("pick", help="按分数取 N 条未用候选（只读）")
    a.add_argument("--channel", required=True)
    a.add_argument("--action-name", required=True)
    a.add_argument("--n", type=int, default=5)
    a.add_argument("--min-score", type=int, default=0)
    a.add_argument("--exclude", default="", help="逗号分隔的 key，跳过")
    a = susub.add_parser("mark", help="标记候选状态：new/used/rejected/expired")
    a.add_argument("--key", required=True)
    a.add_argument("--status", required=True, choices=["new", "used", "rejected", "expired"])
    a.add_argument("--why", default="")
    a = susub.add_parser("koc", help="查看 KOC 账号登记")
    a.add_argument("--limit", type=int, default=0, help="只列前 N 个；0 列全部")
    susub.add_parser("koc-audit", help="分开统计注册、补全、人工资格、互动、回应和分层漂移（只读）")
    a = susub.add_parser("koc-recompute", help="按粉丝数重算启发式分层；默认预览，--apply 才写")
    a.add_argument("--apply", action="store_true")
    a.add_argument("--by", default="", help="--apply 时必填的署名")
    a = susub.add_parser("koc-qualify", help="人工写入 KOC 资格与证据；不触达、不发送")
    a.add_argument("--handle", required=True)
    a.add_argument("--status", required=True, choices=["qualified", "needs_review", "excluded"])
    a.add_argument("--by", required=True)
    a.add_argument("--evidence", action="append", default=[], help="资格证据，可重复")
    a.add_argument("--account-type", required=True, choices=["person", "company"])
    a.add_argument("--contact-handle", default="", help="公司账号的具体联系人")
    a.add_argument("--note", default="")
    a = susub.add_parser("filter", help="按精准定位与黑名单规则提纯候选/队列（只读，--out 落净队列）")
    a.add_argument("--file", required=True, help="候选或队列 JSON 文件")
    a.add_argument("--policy", default="", help="过滤策略 JSON；默认读 data/policies/target-filter.json")
    a.add_argument("--out", default="", help="可选：把保留条目写入目标 JSON 文件")
    a = susub.add_parser("wave", help="按每波额度生成某一波的工作清单（不写正文、不改状态）")
    a.add_argument("--wave", dest="wave_no", type=int, default=1, help="波次序号，仅作标记")
    a.add_argument("--out", default="", help="清单路径；默认 data/state/wave-supply.json")
    a = susub.add_parser("import-watchlist", help="导入旧 run 的 koc_watchlist.json")
    a.add_argument("--path", required=True)
    for _sub in susub.choices.values():
        _sub.add_argument("--json", action="store_true", help="兼容参数：输出本就是 JSON")
    sp.set_defaults(fn=cmd_supply)

    from core.cli_runtime import register as register_runtime_commands
    register_runtime_commands(sub, runtime_handler=cmd_runtime, outreach_handler=cmd_outreach,
                              validation_handler=cmd_validation)

