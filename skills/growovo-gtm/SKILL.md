---
name: growovo-gtm
description: Growovo GTM 业务操作系统——以不可变业务上下文、WorkOrder、专业 SOP、交付物验收、跨岗位 Handoff、授权执行和真实 KPI 为主链。覆盖 18 能力域/40 岗位族与 32 模板，用于品牌内容、需求获客、销售售前、激活转化、用户留存、客户成功、RevOps、GTM 工程和 DevRel。输入"把这个产品推向目标客户"或具体 GTM 工作时，先建工作契约与验收，再决定是否生成 plan/queue；发送、曝光和 Star 不算业务结果。触发词：GTM、WorkOrder、SOP、增长闭环、获客、激活转化、销售交接、客户成功、RevOps、DevRel、营销自动化、growth campaign、mkt。
---

# Growovo GTM → 已并入 `Adovo` 全渠道商业增长主线（`ovo adovo` / `adovo-mcp`，保留 `mkt` 兼容别名）

> **2026-12-27 3+1 架构收敛说明**：原 Growovo 全部有机社媒、社区互动、外联、持久化配额（`account-quotas.json`）与双遍禁联去重内核已完整吸收进 **`ovo-adovo`**（`ovo adovo` / `adovo-mcp`），历史命令 `mkt` 与 `growovo-mcp` 作为 100% 兼容软链自动转发至 `adovo`。策略检索统一使用 **`ovo_strategy_search`**（`product: "adovo"`）。

## 首要 AI-Native 情境策略调度与执行闭环（`adovo-mcp` / `ovo adovo` / 兼容别名 `mkt`）

1. **宿主自主情境推理（禁止依赖字面关键词否定）**：读取业务目标、动态场景 `facts`（地区、人群、渠道、阶段）、容量上限 `resource_capacities` 及用户禁用项（`exclusions` / `scoped_exclusions` / `forbidden_actions`）。用 `structured_intent` 或 3–6 组症状/机制 `expanded_queries` 调用 **`ovo_strategy_search`**（`product: "adovo"`）或 `ovo_session_open`（需要完整对比正反例时调用 `ovo_experience_catalog`）。
2. **分场景权衡、组合与创造**：同一策略可绑定不同 `scope`（如 `{"region":"shanghai"}` vs `{"region":"shenzhen"}`）并行运行；存在张力的策略通过 `tradeoffs` 记录取舍依据；经验库不满足时直接提出 `novel_proposals`。每个动作节点必须声明 `strategy_ids`、`depends_on`、`resource`/`units` 与 `stop_if`。
3. **Rust 硬约束核验与类型化 DAG 执行（`ovo_session_check` → `ovo_session_commit` → `ovo_session_execute`）**：调用 `ovo_growovo_policy_op` 执行持久化账号配额校验（`quota_check`：严格隔离运营 `publish` 与研究 `collect`，未知额度保持 `UNKNOWN_UNSET`）、大型周期可行性门禁（`cycle_feasibility`：≥5 波或 ≥100 动作 `INFEASIBLE` 严禁签署）、双遍禁联去重召回（`winback`）及周期复盘（`cycle_postmortem`：严格区分发送回执与实际回复/到会）。外部写动作强制校验 Ed25519 `TrustStore` 签章与 SQLite 幂等键。
4. **局部暂停、动态改判与自然语言经验沉淀（`ovo_session_observe` / `ovo_experience_ingest`）**：当某地区暂停（`pause_scopes` / `resume_scopes`）、容量变化、指标触发 `stop_if` 或撤回某条策略时，调用 `ovo_session_observe` 仅令受影响节点及下游失效，保留其余在途计划（`mode: "patch"`）。复盘新经验直接用自然语言调用 `ovo_experience_ingest` 入库。

## 结果闭环 v2（2026-11-14 起推荐入口）：给事实和目标，自动执行

用户给产品事实包 + 一个增长目标，Growovo 自己编译策略、按日配额执行、每天出结果。
agent 在这条链路里的职责是**供给内容**，不是替用户做执行决策：

```bash
mkt search "注册全部开放但人工辅导每天上限10人" --expand "分批预约引导" --limit 6
mkt quota-check --policy account-quotas.json --platform x --account @elliwoodtong --action publish --requested 5
mkt cycle-feasibility --policy account-quotas.json --input cycle.json
mkt preflight --input wave.json
mkt winback --input contacts.json
mkt cycle-postmortem --input cycle-results.json
mkt export-proof --input cycle-results.json --out-dir ./proof
```

agent 不做：`arm`（人工开闸）、`resume`（人工裁决）、`decide`（用户决定继续/优化）。
agent 可以做：读 `briefs`、`status`、`daily`、`report`，按需求单生产内容并 `stage`。
MCP 已提供只读的 `mkt_grow`（platforms/briefs/status/daily/report/stage），没有 arm/resume。

`grow status --explain` 的 `task_result` 使用 `ovo.task-result/1`：等待外部条件与需要用户决定分开，局部内容/激活数据缺口不阻断其他已授权运营；下一步保留真实恢复命令，`resume_ref` 用于跨会话续查。运营动作和结果卡仍不代表激活或增长。

每日结果由 tick 自动生成并投递；用户据结果决定 `continue` 或 `optimize`，优化只改执行
参数且带回滚。内容质量由 agent 自闭环（voice/tactic/编辑审稿 + 队列门禁），不承诺爆款。

## 跨平台回复增长：先检查选帖、正文和主页

用户要通过回帖吸引主页访问和关注时，先用 `reply-growth`，不要直接生成批量发送队列。策略覆盖 X、GitHub、小红书、LinkedIn、Reddit、知乎、Hacker News、Discord 和 YouTube；每个平台分别登记官方来源、选帖策略、回复结构、主页条件、指标和停止条件。

```bash
python3 mkt.py reply-growth platforms
python3 mkt.py reply-growth show x
python3 mkt.py reply-growth target --file target.json --json
python3 mkt.py reply-growth draft --file draft.json --json
python3 mkt.py reply-growth profile --file profile.json --json
python3 mkt.py reply-growth review --file examples/reply-growth-review.json --json
python3 mkt.py reply-growth measure --file metrics.json --json
```

- 目标缺主题、受众、上下文或社区规则观察时为 `NEEDS_REVIEW`，明确不匹配为 `REJECTED`。
- 草稿必须引用原文中的具体片段并声明贡献类型；空话、重复、求关注和无证据主张不能进入候选。
- `READY_FOR_HUMAN_REVIEW` 不等于语义通过或平台许可，`send_authorized=false`；真实写另走既有授权、配额和回读。
- X、小红书、知乎和 HN 是人工执行边界；HN 正文必须人写且未经 AI 编辑。GitHub 技术链接需要完整相关性说明。
- 曝光、主页访问、关注、合格对话和首次价值分别读数，零分母为 `null`，不把同期变化当因果。

操作手册：`docs/playbooks/战术/跨平台回帖关注策略-20261204.md`。

## 持续运营、生命周期与 Agent Adoption

```bash
python3 mkt.py growth cycle request SERVICE_ID --actor OWNER
python3 mkt.py growth cycle wake SERVICE_ID --cycle CYCLE_ID --adapter host-adapter.json
python3 mkt.py growth cycle resolution SERVICE_ID --cycle CYCLE_ID  # shared problem-resolution projection; read-only
python3 mkt.py growth lifecycle SERVICE_ID --identity-map identity-map.json
python3 mkt.py growth feedback-export SERVICE_ID --file feedback-reviews.json --by PRODUCT_REVIEWER --out product-feedback.json
python3 mkt.py growth report SERVICE_ID --start 2026-11-24T00:00:00Z --end 2026-11-25T00:00:00Z --format md
python3 mkt.py growth efficiency SERVICE_ID --file channel-investment.json
python3 mkt.py geo agent-adoption run --suite suite.json --workdir ./agent-work --out ./evidence --json
```

宿主适配器只把 open cycle request 转成 proposal，仍由原风险策略判定。Worker 默认不执行 proposal；只有具名操作者在 CLI 配置 `execute_accepted_by` 才进入原执行链，可选 `feedback_enabled` 创建有最大深度的执行反馈 cycle。MCP 可调用单轮 `mkt_growth` lifecycle/cycle wake，但不得启动 `operator-serve` 或长驻 Worker。

`growth cycle resolution` 把缺授权、缺动作映射、提案拒绝、执行阻塞、结果未知或过期 cycle 投影为 `ovo.problem-resolution/1`。缺授权只请求缺少的 action class；外部结果未知时先生成对账合同，绝不盲目重试。该投影只读且不执行建议，可用共享 `python3 -m ovo_acceptance resolution FILE` 独立判定下一步。

`growth lifecycle` 只读现有机会、会话与实验事件；历史最高阶段与当前关系状态分开，沉默/流失风险按显式时间窗计算。跨来源身份必须显式映射，activation/retention/payment 需要 verification，retention 还需更早的已核验 activation；DNC/bounced 命中项进入 suppressed_followups，损坏抑制源 fail closed。跟进队列不是发送许可。`growth feedback-export` 由具名复核人提交分类、摘要和逐字原文引用，绑定现有会话并只写新文件；反馈不是 canonical 需求证据、产品决定、市场普遍性或因果证明。

`growth report` 汇总半开窗口内的 cycle 与执行状态，并把待提案、待审核、阻塞执行和跟进事项集中为用户决策队列。互动、激活、留存和支付来自当前生命周期累计记录，字段 `current_lifecycle_records_not_period_delta` 明确它们不是本期新增或因果增长。报告只读，损坏 cycle JSON 会终止报告。MCP 通过 `mkt_growth` action `report` 返回同一 JSON 投影，不启动 Worker 或执行动作。

`growth efficiency` 读取 `growovo.channel-investment/1` 中逐渠道人工分钟、成本及来源，对照现有会话与已核验激活。激活必须显式带 channel，否则进入 unassigned；未核验事件单列，零分母为 null，不跨币种求和。它只描述单位互动/激活投入，不声称渠道导致激活，也不自动给 ROI 或预算调整建议。

`mkt_agent_adoption` 与 CLI `agent-adoption` 用独立宿主进程检查 discover/install/first_success 并保存证据。结果分为 PROCESS_PASS、AGENT_SESSION_PASS、FIRST_VALUE_ACCEPTED、EXTERNAL_ADOPTION、RETAINED；新进程不等于新模型会话，具名验收不等于外部采用，外部采用不等于留存。MCP 拒绝允许外部写的 suite。

## v0.8 默认主链：先验收工作，再决定执行

不要把用户需求直接翻译成发帖或群发。先判断 18 个能力域 / 40 个岗位族中的责任位置，再按以下主链：

```text
Product + Goal + Task → orchestrate（最小岗位 + 交付物 + 表达方式）
→ BusinessContext → Objective → WorkOrder → SOPRun → Deliverable accepted
→ Handoff accepted（有下游时） → ActionRequest → 既有 plan/queue 或常驻营销授权
→ 平台动作 / 任务结果 / 业务结果分层观察 → 规则版本回流
```

先跑编排，不默认使用全部岗位，也不默认输出一种格式：

```bash
python3 mkt.py orchestrate --product product.json \
  --goal "14 天内首次成功调用" \
  --task "写开发者教程并做 GitHub 发布" \
  --audience developer --channel github --format md
# 高管 → decision memo；运营 → runbook；开发者 → 可复现教程；
# 销售 → 资格交接；email → 个性化触发 + 一个价值点 + 一个 CTA。
```

```bash
python3 mkt.py capability list
python3 mkt.py capability show --role-family 46
python3 mkt.py template show T30
python3 mkt.py context import --file context.json --by <人>
python3 mkt.py objective create --file objective.json --by <人>
python3 mkt.py work create --file work-order.json --by <人>
python3 mkt.py work ready --id <work_order_id> --by <人>
python3 mkt.py sop start --work-order-id <work_order_id> --by <人>
# 交付物提交与独立验收、接收人签收后，才物化执行计划
python3 mkt.py work-action materialize --work-order-id <id> --step-id <step> \
  --deliverable-id <id> --deliverable-version 1 \
  --strategy-file strategy.json --targets targets.csv --campaign <id> --by <人>
```

硬约束：

- 只选择目标产品、目标和任务需要的岗位；没有触发条件的渠道、销售、投放、公关、CS 等角色不得为了“显得完整”加入。
- 按受众、交付目的和渠道选择内容结构与表达；内部技术/收入/POC 文档不得被渠道化成社媒口吻，每份交付物分别确定 required_content。
- `ready` 前检查输入验收、上下文 / 目标 / SOP 版本、Owner、Receiver、交付物、指标和依赖；缺项只能 blocked。
- SOP 步骤没有产物和 DoD 证据不能完成；R3/R4 作者不能终审自己；Handoff 只有指定接收人能 accepted。
- 当前只有 `sop-devrel-first-success@1.0.0` 是完整可执行 Step Contract；其他岗位的注册摘要不能冒充已运行 SOP。
- `work-action` 只生成既有 plan/queue，真实发送走 `plan approve` 或有效 `routine-policy`，默认 live，显式 `--dry-run` 或 `--preview` 预演（两者等价），并始终经过 `pipeline/action_runner` 等执行安全门。MCP 的 `mkt_capabilities`、`mkt_templates`、`mkt_work_order`、`mkt_metric_measure` 只读。
- KPI 分母为 0 或观察未成熟返回 null；committed 只增加平台动作，不推进任务或业务结果。
- 完整命令与边界见 `docs/gtm-os/05-implementation.md`；先跑 `python3 mkt.py work-demo` 可看全链。

## 日常营销执行与高风险决定的边界

日常发帖、私信回复和邮件可以在工作区已有有效 `routine-policy` 时直接执行，不必逐次 plan 人审。

账号可以用用户自己已登录的浏览器：`mkt policy enable --observe-account` 进入 `cdp_observed` 模式，不预绑定账号；执行前读取当前浏览器实际账号，写入账本 `identity`/`account`，`mkt account log` 可查。夜间循环用 `mkt cycle`，它复用用户已打开的标签页（`browser-attach`），读写找不到目标站点标签页都报 `tab_not_found`，默认绝不新开；身份按页面可见账号读取，目前已覆盖 X、Discord 和 GitHub。X/Discord 可在账号授权窗口内执行 browser-attach 写，平台规则仅提示风险，不阻断业务；GitHub/Discord 单动作与队列可显式选择 `--transport browser-attach`，这条路线使用 owner-attested 独立授权，不与 routine 混用。

```bash
# 授权管理只能由人通过 CLI 完成；agent 不自我创建/扩大授权
python3 mkt.py policy show
python3 mkt.py policy check --channel x --action-name publish --account default
# 已授权的日常动作：默认 live；显式 --dry-run 才预览
python3 mkt.py action x publish --text "<内容>" --campaign <id> --account default --go --routine
python3 mkt.py queue run data/queues/<campaign>.json --go --routine
```

- 只执行封闭动作集及授权账号范围内的日常营销触达；空账号列表只允许 default/未指定账号。
- 付款、合同、折扣、危机响应及未知动作必须交由有权人员，不能用 routine。
- `routine` 只替代逐次 plan 审批；pause、DNC、quota、readback、UNVERIFIED、indeterminate 人工裁决全部保留。
- 不传 `--routine` 或策略不匹配时，仍执行原 plan 人审；MCP 不开放授权创建、扩大或撤销。

### 定时互动波次：准备与执行分开

夜间 `mkt cycle` 任务必须先加载本协议，使用既有 `cycle / action_runner / browser_write / browser_attach` 与门禁；`cycle` 必须经 `action_runner(transport="browser-attach")` 进入传输适配器，不得直接调用 `browser_write` 绕过统一回执与操作日志。不得在执行波次里临时另写浏览器管线、修改内核代码或直接用 Python 改队列 JSON。若能力缺失，记录 `blocked` 并停止该步，不把研发工作塞进 cron。

规划增长策略时，向 `mkt growth strategy-select --request-only --file <context.json>` 或 MCP `mkt_tactics(action=portfolio)` 获取当前候选。结合目标、受众、瓶颈与真实读数比较备选，给出当前组合、后续适用条件和停止条件，用同一 basis 提交。策略效果按组合和实际回执归属。复核窗口用法和可执行示例见 `docs/strategy-atlas.md`。

用户给出灵活时间窗或要求随供给插入任务时，默认从 `examples/adaptive-window.json` 和 `cycle jobs-serve --planner-adapter` 进入。用任务的最早/最晚时间、合格供给和前一项的实收回执决定下一项。先用 `--dry-run` 查看当前候选。九平台选帖、草稿、主页与效果观察详见策略图谱的窗口用法。只有用户指定固定时刻时才预排定点波次。 指定复盘时刻时，将它填入 `review_at`。

**准备阶段**（白天或波次前独立完成）：

1. 从真实事实、目标与受众证据准备草稿；`cycle inbox` 只提供通知回复对象，不提供 X 原创或 GitHub 新回复对象。没有合格对象就记录供给缺口，不编造对象、上下文或正文。
2. 通知空白行由准备阶段补写正文，再用同一命令合并；同一回复目标即使正文变化也只保留一条：
   ```bash
   python3 mkt.py cycle enqueue --file drafts.json
   python3 mkt.py cycle plan --budget-sec 600
   ```
3. `enqueue` 负责 schema、时间戳、去重、原子写与执行锁；`inbox` 合并也使用同一把锁，冲突时不得重试或手工改队列。准备阶段不得触碰授权文件，不得执行真实发送。

**执行阶段**（宿主选中波次后）：

```text
quota / pending-auth → readiness → 已授权的 attach → enqueue 已准备草稿
→ plan → run（默认 live；显式 dry-run 才预览；只有有效 owner-attested 授权才允许实跑）→ 读取波次摘要
```

`readiness` 与 `launch` 是创建定时任务和对外报告“已启动”前的硬门。`launch` 一次给出 artifact／approval／execution／business／adoption 五层；`READY_FOR_OWNER_APPROVAL` 只表示可以请 Owner 审批，`READY_TO_RUN` 也只表示已签署作业可执行，两者都不是运行证据。作业卡出现 `requires_reapproval` 或 `execution_window.expired` 时不能继续旧作业。至少一条本波 `committed` 回执出现前，不得说任务已启动。没有可用的已签署作业时，先新建当前窗口的作业并请 Owner 审批；不要为跨过源码基线自行修改状态文件或调用 `baseline-rotate`（引擎也拒绝非交互调用：`baseline_rotation_requires_interactive_owner`）。已签署作业的源码变了但内容没变时，用 `cycle jobs-rebind --by <Owner>` 只重签构建与源码，不要重新审内容；内容有任何变化它会拒，必须重新审批。

- 当前工作区 `inbox.auto_collect=true`：真实 `run` 会在读取队列和排程前再次收集三平台入站回复，并在同一把波次锁内去重合并，不依赖 cron 提示词记得调用 `inbox`。`--no-inbox` 可关闭当波重读；`--inbox` 可显式开启。准备阶段仍需提前运行 `cycle inbox` 并补真实正文，否则最后几分钟新到的消息会留在 `pending_text`，不会自动发送。嵌入式调用方可给 `cycle.run(inbox_writer=...)` 传写稿器；它只能补现有空白 inbox 行，不能新增动作。
- 灵活窗口按单项预算和到期时间签署，短作业完成后即可重新选择。逐小时排程才按小时预留间隙。锁冲突返回 `wave_already_running` 时直接记“跳过，不重试”，不得再开一波。预算耗尽记 `wave_budget`，未执行行保留队列。
- 在 `data/plans/engagement-plan.json` 配置目标，在作业里分别填写 `business_targets` 和已批准的 `targets`。`supply` 分别报告 `target / queued / scheduled / rejected / gap / unscheduled / reasons`。当前工作区 `quota.hour_mode=calendar`，按整点小时统计已用额度；未配置时默认 `rolling`。`per_hour / per_night` 是平台与动作上限，不是必须填满的发帖目标；Discord 上限按 `discord/publish` 全平台合计，不是每个频道各一份。
- 摘要中的 `inbox` 分别报告收集数、已补正文数、待补正文数、各平台读取错误和能力覆盖。X/Discord 私信、Discord 原生单条回复目前未覆盖，不能把支持渠道的空结果当成所有私信为零。发送结果仍以 `ledger_result` 为准，分别报告 `committed / failed / indeterminate / blocked / deferred / budget_exhausted`。已触发发送但回读未命中是 `indeterminate`，消费队列并等待人工核查，绝不自动重试。
- cron 中禁止代码修改、临时研发、无依据写稿和手工改执行结果；committed 只表示平台动作回读命中，不表示看到、回复、激活或转化。
- 大型任务（≥5 波或 ≥100 动作）收尾必须 `cycle postmortem --case-id <slug> --by <人>`：五段（逐波回执、失败分类、业务读数、未决项、优化项）写进 `data/state/postmortem/<night>.json` 并回填案例库；复盘不重试、不改策略、不覆盖旧记录。流程见 `docs/postmortem-sop.md`。

## 入口是一个 GTM 目标，不是单个渠道动作

用户说"这是我的产品/GitHub 仓库，帮我找到最可能需要它的用户并完成增长闭环"时，
按四引擎拆解（Growovo = 定 → 造 → 跑 → 量）：

| 引擎 | 职责 | 当前承载 |
|---|---|---|
| Positioning 定位（定） | 理解产品、定位 ICP、购买动机与竞争替代 | 研究上游 [askovo](https://github.com/roy-tong/askovo) + `mkt signal-interpret`（先审宿主语义候选）+ `mkt opportunity`（只接收 qualified 语义候选；旧信号保持 unverified） |
| Asset 资产（造） | 生成并交付可直接使用的教程、样例、测试、模板、对比与真实案例 | `mkt artifact lint/render` + `mkt value-chain run`（真实本地复现→资产→授权交付→用户读回）；不以发送代替使用 |
| Campaign 投放（跑） | 选 Platform×Motion×Vertical、执行授权动作、管理反馈 | `mkt playbook-model compose` + `mkt execute`（统一审批/队列/人工单/读回） |
| Outcome 结果（量） | 追踪真实使用、激活/留存/付费与断点 | `mkt journey`（真实时序/身份归一/首次激活/多触点非因果）+ `mkt result`（同范围三层投影）+ 可选学习实验 |
| **Follow-up 跟进（守）** | **发完之后把人跟到底：对象台账、到期提醒、三次原则、判定弃或续** | `mkt followup`（台账/三次原则/到期）+ `mkt intent`（可配置学习实验）+ `mkt billing`（动作/结果/订阅/混合报价实验） |

对增长结果负责的是五引擎整体；单渠道动作只是「跑」层的原语。

**为什么多了「守」这一层**：客户语料里最一致的卡点不是"不知道去哪发"，而是**发一次就没声音**。
有效动作是「找对的人 + 有用的话 + 持续跟」。所以任何一次投放结束，都必须落到跟进台账：
对一对一外联和需要持续关系的触达，没有 `mkt followup add` 就等于没完成承接；品牌、文档、内部运营等不适用该触达类型的工作，按各自 WorkOrder 的交付物和接收方验收，不机械加跟进。


## 第 0 步：先选目标，再选平台

同一个产品，追 star、追真实使用、追第一笔付费是三套动作、三套平台、三套判据。
先问「这一轮到底要什么」，再问「打哪个平台」：声量（star/关注/发射讨论，不证明需要）、
使用（fork/外部 issue/真实数据/激活，不证明付费）、商业（合格对话/样本/报价/付费/复购，
不证明可规模化）。

扩到具体命令（`goal plan` / `goal select` / `strategy build` / `sprint plan` /
`channel plan` / `deal next`）、目标族全表与渠道/转化两条硬规则的细则，见
[`references/goal-and-channel-selection.md`](references/goal-and-channel-selection.md)。

最小硬规则（不读参考层也要记住）：

- 一次最多 **1 主渠道 + 1 发射点 + 2 辅助平台**；发射平台不能单独当主渠道；渠道单位是 venue，不是平台。
- 可选 **1 主目标 + 1 辅目标**，两个都达成才算成功；目标没定，不建名单、不发消息、不报价。
- 目标值是排期形状，不是预测；没有基线就标「基线未提供」，不编数。旧复盘数字不能改写这一轮主渠道。
- 转化单位是 deal stage，不是消息；没有 `qualified` 不给样本，没有 `readback` 不报价，没有 `paid` 不交付；同一对象最多 2 次动作。

## 八步闭环（内核已实现，不是文档清单）

每个环节都有对应命令与 MCP 工具；**平台清单只有一份**（`core/platforms.py`，37 个），
诊断/策略/执行/日志扫描共用，不会各说各话。

| 步 | 要回答的问题 | 命令 | MCP |
|---|---|---|---|
| 〇 复盘 | 哪做得好、哪做得不好、为什么、改什么 | `mkt retro scan --path <目录>` → `analyze` → `report --facts <口径>` | `mkt_retro_scan` / `mkt_retro_analyze` |
| ① 策略 | 这一轮要什么、打哪条、怎么冷启动、什么时候放大 | `mkt goal list/plan/select` → `mkt strategy build --facts f.json --selection s.json` | `mkt_goals` / `mkt_goal_plan` / `mkt_strategy` |
| ①b 渠道 | 具体去哪、能不能发、能带多少对话、什么时候停 | `mkt channel venues/plan/score` | `mkt_channel_venues` / `mkt_channel_plan` |
| ①c 转化 | 每个对象下一步做什么、卡在哪、怎么报价 | `mkt deal add/advance/qualify/next/funnel/quote` | `mkt_deals` / `mkt_deal_next` |
| ② 落地 | 账号、每天做什么、什么算做完 | `mkt strategy cadence --facts f.json --start 2026-11-04` | `mkt_cadence` |
| ③ 风控 | 平台怎么查 AI、我们改什么 | 含在策略输出的「平台会怎么查我们」 | `mkt_strategy` |
| ④ 执行 | 真发出去 | `mkt execute --strategy-file --targets --campaign`（有写通道出队列；没有的出人工单） | — |
| ⑤ 进度 | 今天该动什么、这周比上周好不好 | `mkt progress daily/weekly` | `mkt_progress` |
| ⑥ 结果 | 同范围三层各自多少 | `mkt result --campaign C --since D1 --until D2` | `mkt_result` |
| ⑦ 回流 | 改哪个参数、从多少到多少 | `mkt revise --params '{}'` | `mkt_revise` |

**两条硬纪律（写在代码里）**：
- 复盘报告的每条结论必须同时有「数字 + 出处 + 因果机制 + 可执行动作」，缺一项 `Claim.validate()` 直接抛错；
- 比率只能从人工钉定的口径文件算，机器不替你选哪个数——它是供证据的，不是做裁决的。

**G1–G4 纵深纪律（同样由代码门禁承载）**：

1. **原帖不是需求。** 宿主 Agent 先给结构化语义候选：原始 `source_ref`、主体 ID/角色、`problem` 或 `technical_discussion`、工具寻求证据、当前替代及不满足原因、接触资格。先跑 `mkt signal-interpret --candidates candidates.json --json`，只有 `qualified` 可进入 `mkt opportunity` 的 `semantic_candidates`。技术讨论不是需求；工具寻求、关键词和 self-declared `purchase_intent` 都不是已观察商业意图；不可接触对象不得入可执行机会。
2. **资产必须走到用户读回。** `mkt value-chain run --file chain.json --json` 依次跑研究→方案→本地复现→资产→授权交付→用户完成。复现只接受 argv（不是 shell 字符串），授权必须含 `authorized_by/authorized_at/command_sha256`；指纹可用 `core.value_delivery.command_fingerprint(argv, cwd=...)` 生成。没有真实 exit code/output/source_ref 或退出码不符就不能标 verified。交付授权绑定 asset+subject；本命令不发送平台消息，外部 sent/delivered 回执也不是使用。只有交付后、同主体、带 source_ref 与 verification 的真实完成事件才到 `completed`。
3. **Journey 不按输入数组或最后事件编故事。** 保留真实时间顺序与 unknown/unverified；晚到前序事件记 out_of_order，不补造阶段。邮箱做确定性归一，其他身份合并必须显式 `--identity-map`；首次 activation 与重复激活/retained_use 分开。多触点只并列披露，不分配 last-touch 因果。
4. **经验旧布尔值不是策略资格。** `mkt exp assess --file record.json --purpose strategy` 会检查权利依据、确认人、确认时间、权利记录，以及 reviewer/reviewed_at/record_ref/source_domains。`internal_self_report` 只能进限定实验；正式策略/普遍化需要 `traceable_review`，旧数据继续可读但默认不合资格。

**口径文件长这样**（`--facts` / `--retro-facts`）：
```json
{"github": {"动作": 77, "回应": 4, "结果": 30},
 "email_1to1": {"动作": 209, "回应": 11, "结果": 1},
 "email_batch": {"动作": 991, "回应": 0, "结果": 0}}
```
子渠道要拆开：同一个平台里打法不同、效率差一个量级的，合在一起算会把有效打法埋掉。


## 何时使用

- 用户给出"产品/仓库 + 增长目标"（试用、注册、激活、付费），要方案或直接执行
- 需要为目标产品寻找/扩展目标客群并入线索库
- 已有计划要执行（发帖/私信/邮件波次）或复盘（回复率/退信/转化）
- 要判断哪条渠道真正有效（预注册实验 + 归因台账，不是拍脑袋）

## 七步流程

### ① 立场与约束确认
先三行立场（同意/保留/反对）再动手。确认：业务目标一句话、可用渠道、节奏约束、
已有资产（内容/线索）。缺目标不动笔。

### ② 目标拆解
假设 → ICP（组织+persona）→ **单一 beachhead**（不铺多线）。写清假设的可证伪点。

### ③ 客群证据
- 发现：`mkt.py x/reddit/linkedin/hn search`（只读）+ 既有研究资产（leads 库/触达数据库）
- 资格：证据分级 A=公开自证 / B=强信号 / C=推断；**低于 B 不入队**
- 公司账号必须富化到具体员工（部门+权责+persona）——走 [[b2b-account-mapping]] 协议
- 入库 `data/contacts.jsonl`（hooks/title/verification 字段是触达弹药，也是漏斗身份归一的基础）

### ④ 计划落盘（plan.json）
```bash
mkt plan new --id <plan_id> --goal '…' --beachhead '…' --hypothesis '…' \
  --channel email --wave-action message --size 10
mkt plan lint --id <plan_id>
```
- 渠道优先级用**实测数据**（求评邮件 5.3% > GitHub 站内 > X 冷触达 1.5-2.4%），不平均用力
- 每波：channel×action×size（≤内核日预算）×content_policy（千人千面）
- 观察指标是可选学习对象；只有显式受控实验才预注册假设/指标/时间窗，不设产品生死门
- `review.human_approved` 留 false——**人审不是礼节，是执行前置条件**

### ⑤ 人审门禁（审批是事件，不是布尔值）
```bash
mkt plan approve <plan_id> --by <审批人> [--days 7]
```
把 plan 呈给用户（波次/规模/内容方针/停止条件），获批后用**署名审批**：内核写
`data/approvals.jsonl` 事件 + 执行指纹 `plan_sha256`。指纹绑定计划、规范化队列、目标、正文、动作、平台、账号和工作区；批准后任何一项被改 → 指纹失配，
实跑拒跑；过期、撤销或错账号/工作区同样拒跑。
**实跑（默认 live，`--go` 仅为可选显式标记）必须绑定已人审 plan**：无 plan 管辖的 campaign 内核默认拒跑，仅 CLI
人工通道 `--adhoc` 显式放行（账本记 adhoc=true）；MCP 不开放 adhoc——agent 不得
自我授权。全局暂停（`mkt pause`）期间一切写操作拒跑。

### ⑥ 执行
```bash
cd <仓库>
./launch.command                       # 首次：启动 CDP 会话
mkt queue build --campaign <campaign> --channel email --wave-action message \
  --template assets/outreach.md --targets data/targets.csv   # 模板+CSV 生成队列
mkt queue lint data/queues/<campaign>.json                   # 编辑期门禁
mkt review <campaign>                                        # 逐条预检 + 留证
python3 mkt.py email message --queue data/queues/<campaign>.json --dry-run  # 显式预览
python3 mkt.py email message --queue data/queues/<campaign>.json --go     # 实跑（须已人审 plan）
```
- 内容由人审产出（写作走 [[warm-email-outreach]] / [[expert-review-outreach]]）；
  队列正文千人千面，占位符残留会被门禁直接拒绝
- 写操作默认 live；需要预览时显式 `--dry-run` 或 `--preview`（两者等价，均与 `--go` 互斥）
- UNVERIFIED 渠道（reddit/linkedin/hn）首跑需显式技术确认，不是平台合规阻断
- 失败即停，不重试轰炸

### ⑦ 复盘（量引擎 + 记账自动化）
```bash
mkt collect serve --port 8787                     # 本地 collector：/t/<link> 点击归因 + /events webhook
mkt collect import --source plausible --csv plausible.csv
mkt collect import --source posthog --csv posthog.csv --event-map user_signed_up=signup
mkt outcome sync --campaign <campaign>            # 账本 → 触达计数快照（幂等）
mkt link create --campaign <campaign> --channel hn --url <落地页>
mkt outcome import data/events.csv --campaign <campaign>   # CSV 导入（幂等）
mkt experiment obs --id <exp> --from-outcomes      # 事件 → 观察值（不再手抄）

# 跟进（发完之后的主线）
mkt next                                            # 到期的跟进会排在一切新动作之前
mkt followup add --platform reddit --target u/xxx --source <讨论链接>
mkt followup due                                    # 今天该跟谁
mkt followup touch <id> --result asked --note '问了流式场景'   # replied/asked/used/declined/no_reply
mkt followup stats                                  # 45 天后仍在对话的人 = 唯一硬指标

# 可配置意图学习实验
mkt intent start reddit-q4 --subs r/SideProject,r/IndieDev --weeks 4
mkt intent log reddit-q4 --sent 20 --deleted 1 --replied 4 --moved 1
mkt intent verdict reddit-q4                        # 样本不足/安全异常/观察互动，不判渠道生死

# 报价实验：按动作/按结果，也可显式测试订阅或混合形状
mkt billing --actions 20 --outcomes 2
mkt billing --experiment-id sub-1 --pricing '{"model":"subscription","monthly_fee":100}'
mkt billing --experiment-id sub-1 --record-acceptance accepted --by roy
mkt campaign report <campaign>                     # 一页纸：计划/执行/结果/下一步
```
- 账本 committed 是「发出去了」，不是「转化了」；事件与触达分栏，不合成转化率
- activation/paid 必须带 source_ref 与核验状态，漏斗主体经 contacts 归一
- 渠道有效性可用可选 `mkt experiment` 做受控学习；也可直接比较同范围结果，不把预注册当产品门槛
- `mkt ledger resolve <ref>` 处置 indeterminate（署名 + 依据，原账本行不改）
- 对照学习结果：发现错误假设→回 ② 修假设；证据不足→补证或停止，不机械换渠道
- **账本对不上平台实际状态 = 停该渠道查账。**

## 红线（内核已硬编码，agent 也不得绕过）

- 只驱动本人拥有或明确授权运营的账号；不群发、不买量、不模板批发
- 实跑必须绑定已人审 plan；adhoc 仅 CLI 人工通道显式放行且账本留痕
- 上限是内核属性：计划写多大都会被日预算/单次上限拒绝
- 回读校验不一致绝不发送（449 空正文事故固化）
- 不做对抗：不绕验证码、不伪造指纹、不用代理池绕过平台限制；代理只在合法网络需求与授权一致时绑定，不能提高配额或绕封禁
- LinkedIn 不再要求 `MKT_LINKEDIN_AUTO` 或终端确认；Reddit 日 ≤3 帖；HN 日 ≤1 帖（Show HN 限自有项目，提交后 1h 内发首条作者评论）；平台规则只提示风险，不额外阻断业务
- 结果事件不得编造或近似：activation/paid 必须真实发生并带核验状态；实验观察只在 running 期接受

## 与其他 skill 的分工

| 场景 | 用哪个 |
|---|---|
| GTM 方案/执行/复盘（本协议） | growovo-gtm |
| 外联邮件写作 | warm-email-outreach（求评类 → expert-review-outreach） |
| 公司账号找人/换人 | b2b-account-mapping |
| 客群需求研究（读侧深研究，研发前上游） | askovo |
| GitHub 项目经营（体检/巡检/社区响应） | github-project-ops |


## 内容写作与整篇审稿

内容运营任务使用 `mkt content brief/audit/review`。先阅读 `docs/playbooks/战术/reader-first-editorial.md`：写作目标是读者能理解并做判断，博客也不能写成内部实验日志。`audit` 的结构通过不代表整篇合格；用 `review` 输出的十项清单逐篇审查并填写原文引用。修改正文后必须重做版本绑定审稿，发布状态继续以实际回执为准。


## AI-Native Strategy & Execution Loop (v4 Rust Core)

当用户通过自然语言提出增长、获客、冷启动、转化或社区运营需求时，宿主 AI 必须自主驱动以下 `ovo` / `growovo-mcp` 闭环，不得要求用户报出策略 ID、提供扩展词或手工构造提案：

1. **自主语义理解与问题重构：** 从用户自然语言中识别真实业务瓶颈（如服务容量受限、信任冷启动、高退订等）、已知事实、资源上限（`resource_capacities`）以及明确禁止的做法（`exclusions` / `forbidden_actions`，包含隐性停用与双重否定语义）。自主生成 3–6 个中英文症状/机制维度的 `expanded_queries`，不要依赖底层词面否定规则。
2. **开启会话并取回经验与反例（`ovo_session_open` / `ovo_strategy_search`）：** 将 `query`、`expanded_queries`、`facts`、`resource_capacities`、`exclusions` 传入 Rust 内核。若候选重合度低、解释不了核心事实或存在边界疑问，主动调用 `ovo_experience_catalog`（`product: "adovo"`）通览全量活跃策略与反例；可随时用 `ovo_experience_add` / `ovo_experience_retract` 沉淀或撤回用户新经验。
3. **比较、组合或创造方案：** 允许选 0 条、1 条或多条目录策略（`choices`），也允许在 `novel_proposals` 提出库外新做法。存在策略张力时写明 `tradeoffs` 取舍理由；为每个执行节点标注 `strategy_ids`、`depends_on` 依赖边以及动态场景作用范围 `scope`（如 `{"region": "shanghai"}`、`{"segment": "enterprise"}`，允许同一策略在不同场景独立运行）。
4. **Rust 硬约束核验与增量提交（`ovo_session_check` → `ovo_session_commit`）：** 由 Rust 确定性核验事实新鲜度、禁用项拦截、重叠加窗资源容量、DAG 无环与禁联名单（`winback`/`preflight`）后再进入执行。局部修订失效节点时默认采用增量补丁（`mode: "patch"`），自动保留其他未受影响的已提交节点。
5. **动态观察与作用域暂停（`ovo_session_observe`）：** 执行中若某地区/人群暂停（传入 `pause_scopes` 或在 `facts.regions` 标注 `paused`）、容量变化或用户改口禁用某策略（`add_forbidden_actions` / `add_excluded_strategies`），Rust 仅使受影响作用域或依赖节点失效并持久保留该状态，宿主仅重排 `invalidated_nodes`。
