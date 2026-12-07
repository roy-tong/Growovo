# 定时小批次的配置与恢复

负责人给出灵活执行窗口时，采用 `adaptive_window`。将独立签署的短批次放入同一窗口，宿主根据剩余时间、候选和回执选择下一项。可用 `review_at` 指定复盘时间。[窗口示例与启动方式](strategy-atlas.md#在授权时间窗内选择下一项任务)

## 明确指定每小时执行的任务

从 Growovo 1.11.0 起，本节命令随安装版发布。定时 wave 使用具名账号和专用队列。已停止的旧计划保留作只读查账。旧的无作用域定时脚本迁移到 jobs-tick 后才具备下面的保证。

```json
{
  "cadence": "hourly",
  "start_at": "2030-01-01T20:00:00+08:00",
  "jobs": [{
    "id": "community-hour-01",
    "kind": "wave",
    "slot": 0,
    "expire_after_sec": 2700,
    "budget_sec": 1200,
    "accounts": {"github": "example-owner"},
    "allowed_channels": ["github"],
    "targets": {"github/reply": 2},
    "queue": "reviewed-replies.json"
  }]
}
```

时间、账号和文件名仅作示例。每个 slot 比前一个晚一小时，同一 slot 可安排多个渠道作业。显式填写的 at 必须与 slot 对齐。整批串行作业可继续逐项给出 at。队列可使用数组或 items 数组，每项包含 id、channel、action、target、text 及回复所需的上下文。引用既有计划的作业填 plan_id，执行前分别核对原计划和定时合同。

```bash
mkt --workspace "$WORKSPACE" cycle jobs-preview --file jobs.json
mkt --workspace "$WORKSPACE" cycle jobs-approve --file jobs.json --by "$OPERATOR"
mkt --workspace "$WORKSPACE" cycle jobs-tick --file jobs.json --job-id community-hour-01
mkt --workspace "$WORKSPACE" cycle jobs-serve --file jobs.json
mkt --workspace "$WORKSPACE" cycle report --file jobs.json
mkt --workspace "$WORKSPACE" cycle postmortem --case-id <slug> --by "$OPERATOR"
mkt --workspace "$WORKSPACE" cycle progress --wave community-hour-01
mkt --workspace "$WORKSPACE" cycle progress --type recovery_decision --limit 20
mkt --workspace "$WORKSPACE" cycle notifications
```

`cycle postmortem` 是收尾复盘：读同一批波次摘要，写 `data/state/postmortem/<night>.json`（逐波回执、失败分类、业务读数、未决项、优化项）。大型任务（≥5 波或 ≥100 个外部动作）收尾必须运行，并把五段回填真实任务资产库；流程见 [postmortem-sop.md](postmortem-sop.md)。

`jobs-serve` 由安装后的 Growovo 进程持续等待和执行作业，不需要 Kimi 或其他聊天 Agent 在线；`--once` 用于外部调度器和离线验收。它的 `operations` 分别报告调度器自身 token 为 0、其他环节 token 未测量和实际耗时，不把局部成本当成整批成本。

源码稳定性使用一条主门：**已签署 wave 只认审批记录里的源码指纹**，因为审批同时冻结了该波队列、账号、窗口和构建；不再读取按日期固定的 `night-source-YYYY-MM-DD`。未签署的普通执行仍使用当天基线，防止同夜源码漂移。两种情况只要当前源码与各自应认的指纹不一致，都返回 `source_version_changed`。这避免同一天发布新版本后，上午留下的日期基线误拦下午已签署波次。

### 启动前 readiness 与状态合同

任何定时任务在创建 cron、报告“已启动”或请求审批前，先运行：

```bash
mkt cycle readiness --file jobs.json --job-id <job> --now <带时区时间>
mkt cycle readiness --queue <queue.json> --wave <wave> --now <带时区时间>
mkt cycle readiness --file jobs.json --job-id <job> --save
mkt cycle launch --file jobs.json --job-id <job> --now <带时区时间>
mkt cycle launch --file jobs.json --job-id <job> --save
```

`readiness` 只读，不批准、不写队列、不初始化源码基线、不发送。输出与退出码固定为：

| phase | 含义 | 允许的下一步 |
| --- | --- | --- |
| `BLOCKED` | 源码基线、作业窗口、账号、供给或预览失败 | 修对应阻断；不能称已启动 |
| `READY_FOR_OWNER_APPROVAL` | 预览有可执行量，但作业未签署 | Owner 复核后 `jobs-approve` |
| `READY_TO_RUN` | 已签署且仍有可执行量 | 按到期时间运行同一 job id |
| `READY_FOR_CANARY` | 未签署队列可做单条试探 | 先做 canary，不等同整波完成 |

输出的 `claim.can_claim_started` 始终为 `false`，原因固定为 `requires_first_committed_receipt`。只有账本出现本波第一条 `committed` 且回执可核对后，才能对外说“任务已启动”。`scheduled`、`approved`、`dry-run`、`ready` 都不是运行证据。

`mkt cycle launch` 在同一份只读投影中合并 readiness、审批、窗口、账本回执和结果分层：

- `launch.state`：`AWAITING_APPROVAL / READY_TO_RUN / RUNNING / PARTIAL / COMPLETED / EXPIRED / FAILED / UNKNOWN`。
- `layers.artifact`：readiness hash 与证据路径。
- `layers.approval`：审批状态、审批人。
- `layers.execution`：计划量、各终态计数、首条 committed 时间；`claim_started` 只由 committed 回执驱动。
- `layers.business`、`layers.adoption`：未测量和外部采用保持未知，不由发送量推断。
- `release_compatibility`：逐个作业报告 `PASS` 或 `NEEDS_REAPPROVAL`，同时列出构建、源码指纹和过期窗口。发版后旧作业即使仍显示 pending，也不能绕过重新审批。

`--save` 会把 readiness 或 launch 投影写入 `data/state/readiness/`、`data/state/launch/`，用内容 SHA-256 命名；它只写证据，不审批、不发送。job 卡和 `jobs-status` 同时提供 `execution_window`、`approval`、`requires_reapproval`，不需要再靠会话记忆判断。

未签署日基线发生版本变化时，优先新建并签署绑定当前构建的作业。若 Owner 明确要求继续同一天的未签署执行，先只读查看：

```bash
mkt cycle baseline-status --night 2026-11-29
```

再由具名 Owner 以精确当前指纹轮换，保留旧指纹和轮换历史：

```bash
mkt cycle baseline-rotate --night 2026-11-29 --by <Owner> \
  --reason "<发布版本与原因>" --expected-current <current-sha256>
```

定时 agent 不得自行调用 `baseline-rotate`，引擎也拒绝这样用：轮换要求调用方处在交互终端（非交互返回 `baseline_rotation_requires_interactive_owner`），把 `attested_via` 写进历史，并拒绝把基线轮换到与当前相同的指纹（`source_baseline_already_current`）。2026-11-29 的 `drive.py` 正是用 `--by "roy (drive.py auto: ...)"` 替人签过一次，那条旁路已经堵掉。

签过作业的源码变了、内容没变时，不要轮换基线，也不要重新审内容：

```bash
mkt cycle jobs-status --file <jobs.json>          # 看 approval.rebind_available
mkt cycle jobs-rebind --file <jobs.json> --by <Owner>
```

`jobs-rebind` 逐条核对队列路径、行签名与记录内的 `content_sha256`，只替换 `build` 与 `source`，并把旧指纹、新指纹、署名和时间记进审批历史的 `rebinds`。内容、窗口、账号或 `policy_overrides` 有任何变化一律拒绝（`content_changed:queue|items|scope`），那种情况必须重新审批。已过期作业即使还没签署也必须报 `JOB_WINDOW_EXPIRED`，不能显示成待审批。

预检只读。它按账号、当前队列、已知停止记录、窗口、间隔和已有账本列出每个作业的可排量、缺口、准备负责人及截止时间。未来入站、外部配额变化和平台最终回执需要在当波重新观察。负责人复核队列和接单量后执行 jobs-approve，命令会冻结当前程序、作业窗口、账号与各队列项的正文摘要。Python 解释器、已安装的第三方依赖和宿主浏览器沿用部署环境。定时器按到期时刻调用独立 job-id，写前读取实时停止、身份及额度。正常的队列消费可跨进程恢复。包含 GitHub 动作的批次在批准前检查实际 gh 可执行文件，不把缺命令留到发送时。

夜间批量执行采用一次性 run 目录：`build_night_480_v3.py` 从供给池并行筛目标并生成队列、唯一 item id 和 jobs 配置，避免审批后修改已冻结文件。流程是“生成 run 目录 → jobs-approve 冻结 → 单个 jobs-serve 执行”，禁止在一个已批准 run 上追加渠道或替换队列；要加任务就新建 run id，不并发起第二个调度器。预检失败和锁冲突按恢复语义重试，不再直接退出。

同一平台默认最多连续执行 2 条动作；达到上限后，调度器优先插入其他平台的动作，没有其他平台可插时等待 `rotation_gap_sec`（默认 120 秒）再继续。GitHub 回帖最小间隔为 45 秒，X 回帖为 120 秒、原创为 300 秒；波次开始时还会从账本恢复最近 120 秒内的连续段，跨波也不会出现同平台 3 连快速动作。作业需要临时改变节奏时，用 `policy_overrides.interleave` 显式覆盖 `max_consecutive_per_channel` 和 `rotation_gap_sec`，不要口头声明例外。

预检会逐个尝试同站点的存活标签页，直到找到可读登录账号，不再把第一个登录页当成整个渠道不可用。`jobs-serve` 遇到 `scheduler_already_running` 会等待下一次 tick；到期作业因预检或登录态暂时不可用时继续轮询，只有全部终态才退出。恢复执行仍以已批准队列和账本去重为准，重启调度器不会重复发送。

用户明确要求立即执行或调整业务节奏时，在作业中填写 `policy_overrides`，而不是口头声明例外。支持 `window`、`platforms`、`interleave`、`queue`、`inbox` 和 `content_rules`；例如 `window.start_at/end_at` 使用带时区的精确 ISO 时间，并必须覆盖作业的 at 和截止时间。链接要求、渠道间隔、作者上限等因此可与本批业务目标一致。未知字段、安全停止层和额度安全层不能通过这个入口绕过；429、撤权、验证码、未知回执、空正文和重复动作仍按原规则处理。

签过的作业内容有变化时，重新预检并签署新的作业 ID。补跑用 retry_of 引用原作业，账号、允许的内容和有效窗口须受原授权覆盖。窗口外的新增任务须单独批准。将配置的 plan_status 置为 STOPPED_BY_USER 后，后续派发停止，已有外部回执继续计入原作业。请保留工作区的 approvals、state、账本和操作记录。

jobs-tick 的 changes 提供本次新增的状态变化、阻断原因和下一步。部分完成、过期、停写和执行失败会返回非零退出码，不能让串行 runner 把本次调用记为成功。jobs-status 和 report --file 按同一合同结算，包含缺波次文件的早停和未触发作业。只读结算可以消费部分完成的上游结果，依赖它的后续写作业等待上游成功。报告分别展示承接量、计划量、尝试、提交和业务观测；未填写业务目标的作业保持目标 0，不继承供给策略的默认数量。业务卡的 `operations` 另行保留引擎状态、调度状态、退出码、耗时和 token 测量状态。

### 业务进展与技术日志分开看

`jobs-tick`／`jobs-serve` 会把配额、备料、证据和恢复决定追加到工作区 `business-progress.jsonl`，同时用中文打印到 stderr；stdout 的 JSON 和技术日志不变。`cycle progress` 默认只读展示业务语言，`--json` 返回 `growovo.business-progress/1`，`--technical` 才把错误码加入中文输出。连续相同状态不重复追加，dry-run 不写业务进展文件。

每条业务进展包含：类型、已确认事实、业务影响、下一步、波次计数、证据路径和技术附录。类型有 `scope_check`（配额核准）、`evidence_confirmation`（证据确认）、`diagnosis`（问题定位）、`recovery_decision`（恢复决定）、`preparation`（备料进展）、`verification`（修复验证）和 `execution_result`（执行结果）。它回答“任务现在怎样、接下来做什么”，不是平台回执，也不是首用、Star、粉丝或收入证据。GitHub 403 会先回查目标 Issue：锁定或关闭的目标按目标级失败隔离，渠道继续；开放目标仍 403 或状态查不到时，按渠道级风控停手。半开延后、DM unsupported 和原创链接阻断会直接翻成中文事实与下一步，deferred 同步进入业务结果卡。业务日志写入失败会单列 `business_progress_errors`，不改写已发生的平台结果，也不自动重发。 Discord 回读在 Enter 后会滚到底部并轮询新行；虚拟列表还没挂出新行时，再用正文存在性兜底，已发出的消息不再因为回读慢而被误判为 indeterminate 并停批。

```text
[配额核准] w08 备料超出范围：Verovo GitHub 回帖多 1 条；尚未外发。
影响：超配或重复部分不能发送，也不计入合格动作；其余合格素材仍需重新核准。
下一步：先移除超配或重复素材，再按原波次范围重新审批。
```

每次状态变化先写入持久 notification outbox，再保存作业状态；`cycle notifications` 只读列出尚未确认投递的事件。投递适配器必须返回回执，异常保留待投递。动作 claim 另外记录 dispatching 和 acknowledged（仅表示适配器返回），回读与写入使用同一账号/渠道路线租约，避免写入中导航同一浏览器路线。适配器返回或独立回读都不自动等同于业务结果。

外部写后断线进入只读裁决，历史记录保留。发现 429 后，维护者核验具名账号恢复情况，用 cycle ack-rate-limit --night 原停止日期 --channel 渠道 --by 负责人 --evidence 核验记录引用 登记处置。此命令不发送内容，也不恢复旧定时任务。未知回执仍走原 ledger resolve 流程。

## 策略驱动的备料波次

需要目标拆解、对象和正文级策略时，在调度文件顶层增加 `strategy`、`strategy_sha256` 和 `preparation`。每个 wave 自动继承策略引用，审批同时校验策略哈希、波次 item IDs 和原有队列正文哈希。备料在首波前即可开始，缺料波次保持 `blocked / supply_not_ready`，不会进入发送器；快照齐备后仍需 `jobs-approve` 的精确范围批准。成功发送和回读后，后续波次继续备料。

`preparation.enabled=false` 或没有 `strategy` 时保持原有作业行为。`jobs-tick` dry-run 只读返回备料状态，不运行 miner 或 host adapter。具体引导命令、三条备料支线、host 结果合同和生产验收边界见 `docs/growth-service.md` 第 6.1 节。

## 一句话简报生成调度文件

用户只给一句目标时，`mkt brief` 先确认服务对象：工作区 `product-profile.json`、`--profile`、`--repo` 或产品目录匹配；都匹配不到时进入 `product_intake`，不默认回退 OVO。确认产品后按目标选择形态：验证需求/反馈→研究计划；种子用户/冷邮件/合作→定向触达；涨粉/Star/泛泛的营销推广→7 天社区互动；激活/留存由宿主 `--intent` 判定后进入诊断；只有明确时间窗加总量才排多波次 campaign。

研究和触达只写 `plan.json`/`plan.md`，不建任务；后两种才编译 `growovo.execution-strategy/1` 和策略绑定的 `jobs.json`。每种形态都会写 `handoff.json`，仓库可定位时用 `mkt growth delegate --from-brief handoff.json --by <署名>` 交给既有 Growth Service。缺省值来自产品档案、产品目录和账号策略，并逐项标注来源。

```bash
mkt brief "帮我营销推广 ovo" --total 480 \
  --start 2026-11-30T12:00:00+08:00 --end 2026-12-01T08:00:00+08:00
```

总量必须按波次和产品闭合：480 条 X 动作在 20 个整点波次里是每波 24 条、每产品 8 条（1 原创 + 6 回帖 + 1 私信），GitHub 回帖另计。不可整除时在 `brief.json` 的 `assumptions` 里留下调整记录，不静默改数。命令只写本地计划，不发送、不审批、不创建定时器；作业备料齐备后仍需 `jobs-approve`。
