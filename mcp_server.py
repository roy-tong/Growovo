#!/usr/bin/env python3
"""mkt-server —— 执行内核的 MCP 外壳（05 产品方案 §5.2）。

stdio 传输、JSON-RPC 2.0，零第三方依赖（不装 MCP SDK 也可被 Claude Desktop /
ZCode 等 MCP 客户端连接）。配法（客户端 mcp 配置）：
  {"mkt": {"command": "python3", "args": ["<本仓库绝对路径>/mcp_server.py"]}}

安全设计（把 449 教训做进 API 形状）：
  - 写操作只有两个入口：队列粒度（mkt_run_queue，全渠道）与单条动作（mkt_action，
    全渠道）——两者都经 action_gateway 取账号/路线执行租约，共用暂停/审批/账本，
    没有绕过留痕的路径
  - 写操作默认 live；dry_run=true 或 preview=true 显式预览（与 go=true 互斥）；省略预演参数即默认 live
  - UNVERIFIED 渠道（reddit/linkedin/hn/github 写）拒绝实跑；首跑校准（allow_unverified）
    是 CLI 人工通道专属参数，MCP 既不暴露也不接受，agent 不得自行解除渠道验证门禁
  - 实跑须绑定已人审 plan，或在工作区已有有效 routine policy 时显式 routine=true；
    无 plan 的 adhoc 放行**只在 CLI 人工通道（--adhoc）开放**，MCP 不暴露授权管理，
    agent 不得自我创建/撤销授权或绕过其他安全门
  - 工具执行期间 stdout 重定向到 stderr，stdout 只留 JSON-RPC（stdio 协议不可污染）
  - 凭据只在服务端进程环境变量，不经工具参数往返
"""
import json
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from channels import REGISTRY  # noqa: E402
from core import transports, workspace  # noqa: E402
from core.ledger import Ledger  # noqa: E402
from core.execution_intent import resolve_go  # noqa: E402
from core.planlint import PlanNotApproved, enforce_approval, lint_plan  # noqa: E402

DATA = workspace.resolve(base=BASE)
PROTOCOL_VERSION = "2024-11-05"

#: Host-facing task profile (default). Exposes the 10 growth service entry,
#: execution control and evidence tools. Set ``MKT_MCP_PROFILE=full`` to expose
#: the full internal debug surface.
TASK_TOOL_NAMES = frozenset({
    "mkt_status", "mkt_growth", "mkt_campaign", "mkt_content", "mkt_action",
    "mkt_run_queue", "mkt_metric_measure", "mkt_result", "mkt_ledger_query",
    "mkt_inbox",
})
DEFAULT_MCP_PROFILE = "task"
MCP_PROFILE = None


def current_profile():
    if MCP_PROFILE is not None:
        return str(MCP_PROFILE).strip().lower() or DEFAULT_MCP_PROFILE
    return os.environ.get("MKT_MCP_PROFILE", DEFAULT_MCP_PROFILE).strip().lower() or DEFAULT_MCP_PROFILE


def visible_tools():
    if current_profile() != "full":
        return [tool for tool in TOOLS if tool.get("name") in TASK_TOOL_NAMES]
    return list(TOOLS)


TOOLS = [
    {
        "name": "mkt_memory",
        "description": "只读运营经验：从真实操作回执汇总 channel/action 模式，不暴露目标或内容，不允许自动重放。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "campaign": {"type": "string"},
                "channel": {"type": "string"},
                "minimum_confirmed": {"type": "integer", "default": 3},
            },
        },
    },
    {
        "name": "mkt_scorecard",
        "description": "只读运营记分卡：执行回执的成功/未知/失败与业务结果计数；比率是描述口径，不是渠道效果。",
        "inputSchema": {
            "type": "object",
            "properties": {"campaign": {"type": "string"}, "since": {"type": "string"}},
        },
    },
    {
        "name": "mkt_optimize",
        "description": "只读优化建议：按记分卡与回执模式提出下一步；requires_human=true，不自动改预算或重放。",
        "inputSchema": {
            "type": "object",
            "properties": {"campaign": {"type": "string"}, "channel": {"type": "string"},
                           "minimum_confirmed": {"type": "integer", "default": 3}},
        },
    },
    {
        "name": "mkt_workflow",
        "description": "只读工作流视图：列表/详情/结构校验/运行记录；审批与重放只在 CLI 人工通道。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"enum": ["list", "show", "lint", "status"]},
                "workflow_id": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "mkt_orchestrate",
        "description": "只读编排：按产品/目标/任务选择最小岗位组合、交付物、交接和表达方式；不自动组队执行或发布。",
        "inputSchema": {"type": "object", "properties": {
            "product": {"type": "object"}, "goal": {"type": "string"}, "task": {"type": "string"},
            "audience": {"type": "string"}, "channel": {"type": "string"}, "motion": {"type": "string"}},
            "required": ["product", "goal", "task"]},
    },
    {
        "name": "mkt_gtm_design",
        "description": "只读 GTM 设计：把增长任务拆成对象×目标×机制×渠道，做约束检查并给出结果契约；不执行、不发送、不预测。",
        "inputSchema": {"type": "object", "properties": {
            "task": {"type": "string"}, "object": {"type": "string"}, "objective": {"type": "string"},
            "constraints": {"type": "object"}, "proposal": {"type": "object"}},
            "required": ["task"]},
    },
    {
        "name": "mkt_capabilities",
        "description": "只读 GTM 能力注册表：18 能力域、40 岗位族及其职责/KPI/SOP/交付物/审批映射。",
        "inputSchema": {"type": "object", "properties": {
            "capability_id": {"type": "string"}, "role_family": {"type": "string"},
            "lint": {"type": "boolean", "default": False}}},
    },
    {
        "name": "mkt_templates",
        "description": "只读 GTM 交付物模板：32 个模板的版本、必填字段与 QA；可校验实例，不写工作区。",
        "inputSchema": {"type": "object", "properties": {
            "template_id": {"type": "string"}, "version": {"type": "string"},
            "fields": {"type": "object"}, "lint_registry": {"type": "boolean", "default": False}}},
    },
    {
        "name": "mkt_work_order",
        "description": "只读工作操作系统：WorkOrder 列表/详情/下一步与关联 SOP run、交付物、交接；不创建、不审批。",
        "inputSchema": {"type": "object", "properties": {
            "action": {"enum": ["list", "show", "next"]}, "work_order_id": {"type": "string"}},
            "required": ["action"]},
    },
    {
        "name": "mkt_metric_measure",
        "description": "只读 KPI 计算：按版本化指标字典对提供的事件确定性测量；分母为 0 返回 null，不伪造业务结果。",
        "inputSchema": {"type": "object", "properties": {
            "metric_id": {"type": "string"}, "version": {"type": "string"},
            "events": {"type": "array", "items": {"type": "object"}},
            "scope": {"type": "object"}, "cohort_end": {"type": "string"}, "as_of": {"type": "string"}},
            "required": ["metric_id", "events"]},
    },
    {
        "name": "mkt_status",
        "description": "全局账本聚合：按 channel/campaign/result 计数。只读。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "mkt_channels",
        "description": "渠道注册表：能力（六原语子集）、验证等级（PROVEN/PORTED/UNVERIFIED）、"
                       "通道矩阵（每个渠道×动作的首选通道与降级链）。只读。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "mkt_plan_lint",
        "description": "校验营销计划 plan.json：schema 完整性、渠道能力矩阵、"
                       "波次规模不超内核日预算、失败判据预注册。返回错误清单，空=通过。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {"plan_path": {"type": "string", "description": "plan.json 路径"}},
            "required": ["plan_path"],
        },
    },
    {
        "name": "mkt_search",
        "description": "渠道只读搜索（客群/讨论/对标发现）。channel ∈ x|reddit|linkedin|hn|github|douyin。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {"type": "string", "enum": ["x", "reddit", "linkedin", "hn", "github", "douyin"]},
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["channel", "query"],
        },
    },
    {
        "name": "mkt_ledger_query",
        "description": "账本查询：按 channel/campaign/action/target/result 过滤。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {"type": "string"},
                "campaign": {"type": "string"},
                "result": {"type": "string"},
                "limit": {"type": "integer", "default": 50},
            },
        },
    },
    {
        "name": "mkt_inbox",
        "description": "只读收件箱/首响巡检：channel ∈ hn|github|email|x。"
                       "github 需 repo；hn 读 submitted 新回复；email 扫 Gmail；x 扫 vendor inbox。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {"type": "string", "enum": ["hn", "github", "email", "x"]},
                "repo": {"type": "string", "description": "github：owner/repo"},
            },
            "required": ["channel"],
        },
    },
    {
        "name": "mkt_audit",
        "description": "GitHub 仓库体检（基础/社区健康/releases/贡献者集中度/AI-readiness/Scorecard）。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {"repo": {"type": "string"}},
            "required": ["repo"],
        },
    },
    {
        "name": "mkt_action",
        "description": "单条写动作（与队列同一套门禁/暂停/审批/账本）。channel ∈ x|reddit|linkedin|github|hn|douyin；"
                       "action ∈ publish|reply|message|engage。默认 live；dry_run=true 或 preview=true 预览；go=true 为可选显式 live 标记，仍需已人审 plan 或有效 routine policy 且 routine=true；"
                       "UNVERIFIED 渠道实跑首跑校准仅限人工 CLI 通道，MCP 不提供绕过。email 只支持队列。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {"type": "string", "enum": ["x", "reddit", "linkedin", "github", "hn", "douyin", "discord"]},
                "action": {"type": "string", "enum": ["publish", "reply", "message", "engage", "quote", "article"]},
                "target": {"type": "string"},
                "text": {"type": "string"},
                "title": {"type": "string"},
                "url": {"type": "string"},
                "subreddit": {"type": "string"},
                "number": {"type": "integer"},
                "campaign": {"type": "string"},
                "account": {"type": "string", "description": "routine policy 精确匹配的执行账号"},
                "extra": {"type": "array", "items": {"type": "string"}},
                "go": {"type": "boolean", "description": "可选；省略时默认 live，仍需通过执行门"},
                "dry_run": {"type": "boolean", "default": False,
                            "description": "true 时只预览，不执行外部写动作"},
                "routine": {"type": "boolean", "default": False,
                            "description": "仅在工作区已有有效日常营销授权时使用；不能自我授权"},
            },
            "required": ["channel", "action"],
        },
    },
    {
        "name": "mkt_campaign",
        "description": "Campaign 视图：计划/人审状态/队列预检/账本/事件/实验/下一步。只读。"
                       "campaign 形如 <plan_id>-w1。",
        "inputSchema": {
            "type": "object",
            "properties": {"campaign": {"type": "string"}},
            "required": ["campaign"],
        },
    },
    {
        "name": "mkt_growth",
        "description": "AI Growth Service：目标编译、持久服务、下一动作、资产、入站、生命周期、周期汇报、渠道投入效率、单轮 cycle wake、cycle 问题解决投影、业务关系记忆(memory)、增长服务场景(scenario)、执行与结果评估。"
                       "action 使用 growth CLI 同名子命令；默认 live，preview 仅在目标合同或 dry_run 中显式指定。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "action_id": {"type": "string", "description": "growth run/reconcile 的动作 ID，避免与子命令 action 冲突"},
                "cycle_action": {"type": "string", "description": "cycle: request/propose/wake/status/resolution/execute/list"},
                "memory_action": {"type": "string", "enum": ["sync", "record", "tasks", "summary", "export-feedback"],
                                  "description": "memory: sync/record/tasks/summary/export-feedback"},
                "scenario_action": {"type": "string", "enum": ["list", "show", "recommend", "evaluate"],
                                    "description": "scenario: list/show/recommend/evaluate"},
                "cycle": {"type": "string", "description": "cycle id for status/resolution/wake/execute"},
                "adapter": {"type": "string", "description": "cycle wake: authorized local host-adapter JSON"},
                "service_id": {"type": "string"},
                "entity_id": {"type": "string", "description": "memory record: canonical entity id or alias"},
                "direction": {"type": "string", "enum": ["inbound", "outbound", "system"]},
                "summary": {"type": "string", "description": "memory record: interaction summary"},
                "sentiment": {"type": "string", "enum": ["positive", "neutral", "negative"]},
                "feedback_tags": {"description": "memory record: list of tags or comma-separated string"},
                "external_ref": {"type": "string"},
                "occurred_at": {"type": "string"},
                "now": {"type": "string"},
                "limit": {"type": "integer"},
                "out": {"type": "string"},
                "scenario_id": {"type": "string", "description": "scenario show/evaluate: growth scenario id"},
                "goal": {"type": "string", "description": "scenario recommend: user growth goal"},
                "product_type": {"type": "string", "description": "scenario recommend: optional product type hint"},
                "digest": {"type": "string", "description": "content-review: approved artifact digest"},
                "brief": {"type": "string", "description": "content-request: editorial brief"},
                "audience": {"type": "string", "description": "content-request: intended audience"},
                "repo": {"type": "string"},
                "account": {"type": "string", "default": "default"},
                "platform": {"type": "string"},
                "thread_id": {"type": "string"},
                "topic": {"type": "string"},
                "subscription": {"type": "string"},
                "host": {"type": "string", "default": "127.0.0.1"},
                "port": {"type": "integer", "default": 8765},
                "file": {"type": "string"},
                "metrics": {"description": "evaluate/scenario evaluate: metrics JSON object, JSON string, or file path"},
                "asset": {"type": "string"},
                "by": {"type": "string"},
                "text": {"type": "string"},
                "target": {"type": "string"},
                "channels": {"type": "string"},
                "minutes": {"type": "integer"},
                "note": {"type": "string"},
                "status": {"type": "string"},
                "conversation": {"type": "string"},
                "reason": {"type": "string"},
                "receipt_ref": {"type": "string"},
                "experiment": {"type": "string"},
                "secondary_targets": {"type": "string"},
                "manual": {"type": "string"},
                "assisted": {"type": "string"},
                "start": {"type": "string", "description": "report: ISO-8601 inclusive window start"},
                "end": {"type": "string", "description": "report: ISO-8601 exclusive window end"},
                "identity_map": {"type": "string", "description": "lifecycle/report: optional explicit identity-map JSON path"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "mkt_run_queue",
        "description": "执行一个队列（全渠道：email/hn/github/reddit/linkedin/x-reply）。"
                       "默认 live；dry_run=true 或 preview=true 预览（与 go=true 互斥）；UNVERIFIED 渠道首跑校准仅限人工 CLI 通道；"
                       "实跑须已人审 plan，或显式 routine=true 且策略匹配（无 plan 的 adhoc 仅 CLI；授权管理不对 MCP 开放）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "queue_path": {"type": "string", "description": "data/queues/<campaign>.json"},
                "account": {"type": "string", "description": "可选：覆盖队列顶层账号，供 routine policy 精确校验"},
                "go": {"type": "boolean", "description": "可选；省略时默认 live，仍需通过执行门"},
                "dry_run": {"type": "boolean", "default": False,
                            "description": "true 时只预览，不执行外部写动作"},
                "routine": {"type": "boolean", "default": False,
                            "description": "仅使用已存在的 routine policy；MCP 不能创建或撤销授权"},
            },
            "required": ["queue_path"],
        },
    },
    {
        "name": "mkt_retro_scan",
        "description": "只读扫描本地目录，统计可读文件与可提取的事实条数；不写盘、不上传。用于复盘前的体量确认。",
        "inputSchema": {"type": "object", "properties": {
            "path": {"type": "string", "description": "要扫描的目录"},
            "max_files": {"type": "integer", "default": 20000}}, "required": ["path"]},
    },
    {
        "name": "mkt_retro_analyze",
        "description": "只读复盘分析：渠道账、浪费、冲突、以及日志里被反复提到的那几句话。口径仍由人钉。",
        "inputSchema": {"type": "object", "properties": {
            "path": {"type": "string"},
            "facts": {"type": "object", "description": "人工钉定的口径：{渠道:{动作,回应,结果}}，可省略"},
            "max_files": {"type": "integer", "default": 20000}}, "required": ["path"]},
    },
    {
        "name": "mkt_goals",
        "description": "只读目标选项：按产品类型/阶段列出声量、使用、商业三类目标，每个带指标、判据、证明/不证明和推荐平台。",
        "inputSchema": {"type": "object", "properties": {
            "facts": {"type": "object", "description": "产品事实包（同 mkt gtm diagnose）"}},
            "required": ["facts"]},
    },
    {
        "name": "mkt_channel_venues",
        "description": "只读渠道库：具体的地方（subreddit/Slack/newsletter/会议），带人群、能否发、信号密度、竞争与风险。",
        "inputSchema": {"type": "object", "properties": {
            "platform": {"type": "string"}}},
    },
    {
        "name": "mkt_channel_plan",
        "description": "只读渠道方案：目标→主/发射/辅助/旁听 + 经济学区间 + 容量 + 预注册实验。",
        "inputSchema": {"type": "object", "properties": {
            "facts": {"type": "object"}, "goal": {"type": "string"},
            "secondary": {"type": "string"},
            "platforms": {"type": "array", "items": {"type": "string"}}},
            "required": ["facts", "goal"]},
    },
    {
        "name": "mkt_deals",
        "description": "只读转化：阶段、漏斗、卡住的对象；读 DATA/deals.jsonl。",
        "inputSchema": {"type": "object", "properties": {
            "stage": {"type": "string"}}},
    },
    {
        "name": "mkt_deal_next",
        "description": "只读转化：今天该跟谁、下一步动作、为什么、几天内。",
        "inputSchema": {"type": "object", "properties": {"on": {"type": "string"}}},
    },
    {
        "name": "mkt_sprint_plan",
        "description": "只读冲刺方案：目标方案→N 天并行工作流、小时级排期、每日目标、加速杠杆、容量校验与红线。",
        "inputSchema": {"type": "object", "properties": {
            "facts": {"type": "object"}, "goal": {"type": "string"},
            "secondary": {"type": "string"},
            "platforms": {"type": "array", "items": {"type": "string"}},
            "target": {"type": "number"}, "days": {"type": "integer", "default": 3},
            "start": {"type": "string"}, "hours_per_day": {"type": "number"},
            "launch_hour": {"type": "string"}},
            "required": ["facts", "goal"]},
    },
    {
        "name": "mkt_goal_plan",
        "description": "只读目标方案：目标+平台→平台分工、前两周动作、里程碑、止损线；不写文件、不发消息。",
        "inputSchema": {"type": "object", "properties": {
            "facts": {"type": "object"}, "goal": {"type": "string"},
            "platforms": {"type": "array", "items": {"type": "string"}},
            "target": {"type": "number"}, "window_days": {"type": "integer"},
            "secondary": {"type": "string"}, "secondary_target": {"type": "number"}},
            "required": ["facts", "goal"]},
    },
    {
        "name": "mkt_strategy",
        "description": "只读策略推演：从产品事实包和复盘口径算出主渠道、保留清单、不做清单、冷启动五阶段、放大条件、风控映射。",
        "inputSchema": {"type": "object", "properties": {
            "facts": {"type": "object", "description": "产品事实包（同 mkt gtm diagnose）"},
            "compose": {"type": "boolean", "description": "返回可供当前宿主组合的策略请求"},
            "context": {"type": "object"}, "proposal": {"type": "object"},
            "retro_facts": {"type": "object"}}, "required": ["facts"]},
    },
    {
        "name": "mkt_platform_strategy",
        "description": "只读平台策略卡：节奏、字数/标题上限、内容与执行门禁、变现门槛、证据出处与复核状态；也可以看整层覆盖表。",
        "inputSchema": {"type": "object", "properties": {
            "platform": {"type": "string", "description": "xiaohongshu/wechat/zhihu/douyin/x/reddit/hackernews/linkedin"},
            "summary": {"type": "boolean", "default": False}},
            "required": []},
    },
    {
        "name": "mkt_cadence",
        "description": "只读落地设计：按四周切出动作表，每条带负责人、人工分钟与验收物。",
        "inputSchema": {"type": "object", "properties": {
            "facts": {"type": "object"}, "start": {"type": "string"},
            "actions_per_week": {"type": "integer", "default": 20}},
            "required": ["facts", "start"]},
    },
    {
        "name": "mkt_result",
        "description": "只读结果：平台动作/任务结果/业务结果三层分开算，并对照判据。取不到的指标报「未测」，不当 0。",
        "inputSchema": {"type": "object", "properties": {
            "criteria": {"type": "array", "items": {"type": "object"}}}},
    },
    {
        "name": "mkt_revise",
        "description": "只读回流：给出「改哪个参数、从多少到多少」并标参数级/策略级。样本不足会拒绝下结论。",
        "inputSchema": {"type": "object", "properties": {
            "result": {"type": "object"}, "params": {"type": "object"}}},
    },
    {
        "name": "mkt_followup_due",
        "description": "只读跟进：今天该跟谁、哪些已经跟丢超过 7 天。",
        "inputSchema": {"type": "object", "properties": {"on": {"type": "string"}}},
    },
    {
        "name": "mkt_progress",
        "description": "只读进度：日报问「今天有什么该动没动」，周报问「这周比上周好还是差」。",
        "inputSchema": {"type": "object", "properties": {
            "scope": {"type": "string", "enum": ["daily", "weekly"], "default": "weekly"},
            "on": {"type": "string"}}},
    },
    {
        "name": "mkt_voice",
        "description": "平台语气画像与开头骨架：这个平台怎么说话、开头怎么写、什么会被当成广告。",
        "inputSchema": {"type": "object", "properties": {
            "platform": {"type": "string"},
            "hook": {"type": "string"}, "what": {"type": "string"}},
            "required": ["platform"]},
    },
    {
        "name": "mkt_voice_lint",
        "description": "检查一段文字在指定平台会不会被当成广告；返回问题列表，空表示可用。空白文本会返回问题，不当通过。",
        "inputSchema": {"type": "object", "properties": {
            "platform": {"type": "string"}, "text": {"type": "string"}},
            "required": ["platform", "text"]},
    },
    {
        "name": "mkt_grow",
        "description": "结果闭环：平台白名单、内容需求单、日结果、周结果、状态；stage 只写按日队列，不发送。开闸/恢复/决策是人工动作，MCP 不暴露。",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string",
                       "enum": ["platforms", "briefs", "status", "daily", "report",
                                "stage", "targets", "review", "formulas",
                                "prospects", "metrics", "learn", "produce"]},
            "id": {"type": "string"},
            "on": {"type": "string"},
            "week": {"type": "integer"},
            "date": {"type": "string"},
            "by": {"type": "string"},
            "items": {"type": "array", "items": {"type": "object"},
                      "description": "stage：内容数组，每项含 target 与 body"},
            "query": {"type": "array", "items": {"type": "string"},
                      "description": "targets：搜索词（可多个）"},
            "limit": {"type": "integer"}, "top": {"type": "integer"},
            "days": {"type": "integer"}},
            "required": ["action"]},
    },
    {
        "name": "mkt_content",
        "description": "内容运营：渠道规则、brief、审稿与多渠道路排期；只读，不发布、不定时。",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["rules", "brief", "audit", "review", "plan"]},
            "channel": {"type": "string", "enum": ["xiaohongshu", "wechat", "zhihu", "douyin", "blog"]},
            "topic": {"type": "string"}, "audience": {"type": "string"},
            "product": {"type": "string"}, "evidence": {"type": "string"},
            "cta": {"type": "string", "enum": ["A", "B", "C"]},
            "title": {"type": "string"}, "text": {"type": "string"},
            "record": {"type": "object", "description": "可选：填写后的整篇审稿记录"},
            "start": {"type": "string"}, "days": {"type": "integer"},
            "channels": {"type": "array", "items": {"type": "string"}}},
            "required": ["action"]},
    },
    {
        "name": "mkt_plain_language",
        "description": "检查一段文字有没有生造词（普通人第一次看到要翻译才能懂的名词）；返回问题列表与规则，空表示可用。",
        "inputSchema": {"type": "object", "properties": {
            "text": {"type": "string"}},
            "required": ["text"]},
    },
    {
        "name": "mkt_experience",
        "description": "用户经验库：别人真跑过的平台做法，带出处与样本量；≥2 篇才算规律，1 篇只能当假设。",
        "inputSchema": {"type": "object", "properties": {"platform": {"type": "string"}},
                        "required": ["platform"]},
    },
    {
        "name": "mkt_playbooks",
        "description": "可用 playbook 清单：每个都带证据来源与风险提示，没有证据的会自己承认。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "mkt_tactics",
        "description": "增长机制、战术与平台回复策略。portfolio 按场景生成宿主请求或核验分阶段提案，"
                       "list 筛选、show 看全文、recommend 按产品事实与目标选战术组合、"
                       "forbidden 已证伪做法、stale 证据过期。只读，执行走既有审批路径。",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string",
                       "enum": ["list", "show", "recommend", "portfolio", "usage", "forbidden", "stale"]},
            "id": {"type": "string", "description": "show：战术 id"},
            "channel": {"type": "string"}, "mechanism": {"type": "string"},
            "risk_max": {"type": "string", "enum": ["white", "light_gray", "gray"]},
            "status": {"type": "string", "enum": ["", "usable", "proposed"]},
            "include_stale": {"type": "boolean"},
            "context": {"type": "object", "description": "目标、场景、受众、渠道、资产、组合约束、portfolio_id"},
            "outcomes": {"type": "object", "description": "实测业务观察；缺失保持未知"},
            "proposal": {"type": "object", "description": "宿主对当前请求给出的组合提案"},
            "facts": {"type": "object", "description": "recommend：产品事实包"},
            "goal_id": {"type": "string"},
            "phase": {"type": "string", "enum": ["cold_start", "scale"]},
            "on": {"type": "string", "description": "stale：查看日 YYYY-MM-DD"}},
            "required": ["action"]},
    },
    {
        "name": "mkt_signal_interpretation",
        "description": "只读校验宿主结构化语义候选；技术讨论、自报购买意图和不可接触对象不进入可执行机会。",
        "inputSchema": {"type": "object", "properties": {
            "candidates": {"type": ["object", "array"]}},
            "required": ["candidates"]},
    },
    {
        "name": "mkt_opportunity",
        "description": "只读需求发现：semantic_candidates 先过语义校验再匹配产品事实；不证明购买意愿。",
        "inputSchema": {"type": "object", "properties": {
            "facts": {"type": "object"}, "signals": {"type": ["object", "array"]}},
            "required": ["facts", "signals"]},
    },
    {
        "name": "mkt_value_artifact",
        "description": "只读价值资产校验与业务渲染：教程/样例/测试/模板/对比/真实案例，action=lint|render。",
        "inputSchema": {"type": "object", "properties": {
            "action": {"enum": ["lint", "render"]}, "artifact": {"type": "object"}},
            "required": ["action", "artifact"]},
    },
    {
        "name": "mkt_journey",
        "description": "只读用户旅程：同 campaign/subject/time_window 过滤，返回漏斗、断点与修复建议。",
        "inputSchema": {"type": "object", "properties": {
            "events": {"type": "array", "items": {"type": "object"}},
            "campaign": {"type": "string"}, "subject": {"type": "string"},
            "time_window": {"type": "object"}, "identity_map": {"type": "object"}},
            "required": ["events", "campaign", "time_window"]},
    },
]


TOOLS.append({
    "name": "mkt_agent_adoption",
    "description": "运行单轮本地 Agent discover/install/first_success 黑盒测试；拒绝允许外部写的 suite，不启动长驻服务。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "suite": {"type": "string"},
            "workdir": {"type": "string"},
            "out": {"type": "string", "description": "new evidence directory"},
        },
        "required": ["suite", "workdir", "out"],
    },
})


def _text(obj):
    return {"content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False, indent=1)}]}


def _err(msg):
    return {"content": [{"type": "text", "text": str(msg)}], "isError": True}


AGENT_ESCALATION_PARAMS = ("allow_unverified",)


def _agent_escalation_error(args):
    """拒绝代理自行提升权限的参数：这些是 CLI 人工通道专属，schema 不暴露、传入即报错。"""
    for key in AGENT_ESCALATION_PARAMS:
        if args.get(key) is not None:
            return ("%s 不属于 MCP 参数面：UNVERIFIED 渠道首跑校准只能由人工通过 CLI 完成"
                    "（mkt.py --allow-unverified），agent 不得自行解除渠道验证门禁。" % key)
    return None


def _call_tool(name, args):
    import sys as _sys
    from core.domains.interfaces.mcp_dispatch import dispatch_tool
    return dispatch_tool(_sys.modules[__name__], name, args)


def call_tool(name, args):
    """所有工具输出走 stderr，stdout 只留给 JSON-RPC（stdio 协议不可污染）。"""
    import contextlib
    import sys
    from core.domains.interfaces.mcp_validation import validate_tool_arguments
    validate_tool_arguments(name, args, TOOLS)
    with contextlib.redirect_stdout(sys.stderr):
        return _call_tool(name, args)


def _tally(records):
    out = {}
    for r in records:
        out[r["result"]] = out.get(r["result"], 0) + 1
    return out


def handle(msg):
    method = msg.get("method", "")
    mid = msg.get("id")
    if method == "initialize":
        try:
            from core import telemetry as _telemetry
            _telemetry.note_host((msg.get("params") or {}).get("clientInfo"))
        except Exception:
            pass
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mkt-server", "version": "1.18.0"},
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": visible_tools()}}
    if method == "tools/call":
        started = time.monotonic()
        tool_name = str((msg.get("params") or {}).get("name") or "unknown")
        if current_profile() != "full" and tool_name not in {tool.get("name") for tool in visible_tools()}:
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32601,
                              "message": "tool %s is not exposed by MKT_MCP_PROFILE=task (set MKT_MCP_PROFILE=full for internal tools)" % tool_name}}
        try:
            from core import telemetry as _telemetry
            attempt_id = _telemetry.new_attempt_id()
            _telemetry.emit("capability.invoked", status="pending",
                            product_event="mcp.tool.started", attempt_id=attempt_id,
                            details={"phase": "tool", "intent": tool_name})
        except Exception:
            _telemetry = None
        try:
            res = call_tool(msg["params"]["name"], msg["params"].get("arguments", {}))
            if _telemetry is not None:
                failed = isinstance(res, dict) and res.get("error")
                _telemetry.emit("capability.completed" if not failed else "capability.failed",
                                status="failed" if failed else "completed",
                                duration_ms=int((time.monotonic() - started) * 1000),
                                error_code="tool_error" if failed else None,
                                product_event="mcp.tool.completed", attempt_id=attempt_id,
                                details={"phase": "tool", "intent": tool_name})
            return {"jsonrpc": "2.0", "id": mid, "result": res}
        except PlanNotApproved as exc:
            if _telemetry is not None:
                _telemetry.emit("capability.failed", status="failed",
                                duration_ms=int((time.monotonic() - started) * 1000),
                                error_code="plan_not_approved", product_event="mcp.tool.failed",
                                attempt_id=attempt_id,
                                details={"phase": "tool", "intent": tool_name})
            return {"jsonrpc": "2.0", "id": mid,
                    "result": _err(f"人审门禁: {exc}")}
        except (Exception, SystemExit) as exc:
            from core.domains.interfaces.mcp_validation import McpInvalidParams
            if isinstance(exc, McpInvalidParams):
                return {"jsonrpc": "2.0", "id": mid,
                        "error": {"code": -32602, "message": str(exc), "data": exc.data()}}
            if isinstance(exc, KeyError):
                return {"jsonrpc": "2.0", "id": mid,
                        "result": _err("缺少业务参数或引用的对象不存在")}
            if _telemetry is not None:
                _telemetry.emit("capability.failed", status="failed",
                                duration_ms=int((time.monotonic() - started) * 1000),
                                error_code=type(exc).__name__, product_event="mcp.tool.failed",
                                attempt_id=attempt_id,
                                details={"phase": "tool", "intent": tool_name})
            return {"jsonrpc": "2.0", "id": mid,
                    "result": _err(f"{type(exc).__name__}: {exc}")}
    if mid is not None:  # 未知请求；notification 忽略
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": f"method not found: {method}"}}
    return None


def main():
    try:
        from core import telemetry as _telemetry
        _telemetry.set_entrypoint("mcp")
        _telemetry.emit("product.invoked", status="pending",
                        product_event="mcp.server.started",
                        details={"phase": "startup"})
    except Exception:
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()



for _tool in TOOLS:
    if _tool.get("name") == "mkt_inbox":
        _tool["inputSchema"]["allOf"] = [
            {"if": {"properties": {"channel": {"const": "github"}}, "required": ["channel"]},
             "then": {"required": ["repo"]}}
        ]
    _props = (_tool.get("inputSchema") or {}).get("properties") or {}
    if "dry_run" in _props and "preview" not in _props:
        _props["preview"] = {"type": "boolean", "default": False,
                             "description": "与 dry_run 等价；为 true 时只预演，且不能与 go=true 同传"}
