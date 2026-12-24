# 动态策略图谱与证据边界

`core/strategy_intelligence.py` 将既有战术机制、606 条经验记录和真实结果事件组合成动态策略决策。机制是候选，不是长期固定答案；每次选择都绑定用户意图、业务阶段、渠道、资产、内容质量和当前结果。

## 根据当前瓶颈选择和组合策略

先写清希望谁做成什么事、眼下卡在哪里、有什么素材和证据。宿主从全部增长机制、战术及九平台回复方法中选择，也可以等待或停止。检索分数只供离线比较；正式组合会说明为什么现在选这几项、暂缓哪种做法、用什么读数决定下一步。77 条标为 proposed 的战术进入组合时会标记为实验。

例如，维护者尚未跑完首例时，可以先回答具体问题并给出一份样例；如果有人完成首例，再考虑把样例变成第二账期可复用的资产。两者可以写入同一方案。只有首阶段当前有效。后续阶段列出适用对象、触发条件、需要观察的读数与停止条件。宿主拿到新证据后重新选，届时也可以走另一条路。负责人可以用 `incompatible_pairs` 指定同阶段互斥项；宿主可以在 `tensions` 中提出这次场景独有的冲突并解释原因。两类冲突都会被校验。

在仓库目录可用合成场景直接演练。以下命令只做策略判断和本地记录。

```bash
python3 mkt.py growth strategy-select --file examples/strategy-portfolio-context.json --request-only
python3 mkt.py growth strategy-select --file examples/strategy-portfolio-context.json --planner-adapter examples/strategy-codex-adapter.json --save
python3 mkt.py growth strategy-adjust --file context.json --outcomes observations.json --proposal proposal.json --save
python3 mkt.py growth strategy-census
```

- 聊天或 MCP 宿主可用 `mkt_tactics(action="portfolio", context=...)` 获取请求，再提交含同一 `basis` 的 `proposal`。CLI 的 `--request-only` 提供同样的交互；调整时需在获取请求和提交提案两次都使用相同的观察文件。无人值守可配置本机 `GROWOVO_STRATEGY_ADAPTER` 或工作区 `policies/strategy-host.json`。无宿主时输出标为 `awaiting_host`，原 `selected` 仅供兼容检索。宿主失败会报错。
- `mkt strategy build --compose --facts ...` 从已有产品事实、复盘和渠道分工进入。有本机宿主配置时，直接运行交互式 `strategy build --facts ...` 也会打印宿主选择；原有 `--json` 或文件导出保留执行器读取的结构。`mkt tactic recommend --facts ... --request-only` 从战术库进入。日结果卡携带生成请求的上下文、读数及上一次已存的宿主决定。写入策略历史使用 `growth strategy-select/strategy-adjust --save` 和稳定的 `portfolio_id`。
- 保存的选择、条件性后备方案、创建的战术 run、只读候选复核、窗口执行与实际提交分别计数。成员与观测的关联用 `outcomes.for_decision` 指向原组合；同组合的业务变化不能归功于每条策略。来自多个战术的同名 campaign 留为归属不明。没有归属回执的旧活动保持未知。
- 灵活窗口可在 `strategy_context.portfolio_id` 指向同一方案。具体战术 ID 由独立签署的作业 `tactic_ids` 声明，回复方法用 `reply_strategy_ids`。每次选择前重读当前阶段；等待、停止和缺少批准作业均不产生外部写。旧窗口可以继续单独安排已签作业。

## 其他 OVO 产品可以复用什么

可复用的是一次决策的输入输出：把目标、可选项、事实和上一次决定交给宿主，让它给出当前选择、备选、观察项、停止条件及下次评估时机。选项随证据变化时，旧决定需要重新核对。每个产品提供自己的候选目录、强约束和结果证据。

| 产品 | 适合交给宿主的判断 | 由产品内核校验 |
| --- | --- | --- |
| Askovo | 哪项研究来源或方法最能回答尚未解决的问题，何时改取反例 | study 范围、采集权限、来源证据与停止信号 |
| Folovo | 哪个选题有足够证据进入简报，哪个需要换来源或继续观察 | 来源状态、引文、内容审查与交付验收 |
| Verovo | 哪个账单异常先调查，还需要哪个账期或供应商凭据 | 账户、币种、金额对账及核验结论 |

当前实现读取 Growovo 的战术、窗口和回执。其他产品可以先按上述协议做成对照案例；第二个产品实际验证同一组输入输出后，再把通用校验放到族级包。核验账单金额、授予平台权限等业务决定继续由对应产品负责。

## 一、语料盘点

`docs/playbooks/经验库/experience.jsonl` 当前有 **606 条记录**：

| knowledge_type | 数量 | 使用边界 |
|---|---:|---|
| `reproducible_method` | 120 | 仍需机制、独立复现、权利和复核证据 |
| `multi_source_practice` | 65 | 多源只表示多篇提到，不能普遍化 |
| `single_expert_experience` | 68 | 单篇资深经验只生成限定实验 |
| `unverified_lead` | 353 | 未复核线索，只用于发现候选，不进入策略或实验 |

按当前 `assess_eligibility`：

- 正式策略 eligible：**2**；
- 内容实践 eligible：**62**；
- 其余主要缺少可追溯复核、权利依据、相关性、 freshness 或独立复现材料，或只能进入限定实验。

平台分布也不均衡：小红书 240、公众号 192、抖音 54、知乎 47、X 27，其余较少。2026-11-27 新增 12 条 newsletter 跨职能经验，另用 `function` 区分市场营销、销售、BD、用户运营与产品增长；渠道数量不能用来估计成功率。详细机器盘点见 `01-AI资料/族级文档/GTM与增长/OVO-下午45-20261127/strategy-census.json`。

内容增长来源另有独立的候选层：15,710 个去重来源（来自 31,161 个公开 sitemap URL），其中 4,800 个属于内容运营、内容策划、账号运营、KOL/KOC 和新媒体营销；2,931 个进入正文候选（近一年 2,628＋旧方法论 303），1,869 个过期平台运营来源被排除。实际抓取 2,588 页，近一年去重 2,312 篇，合并 275 篇旧方法论后 2,585 篇去重正文；平台运营近一年 1,680 篇、常青方法论 905 篇，覆盖 15 个来源域名。120 个优先复核来源保存在 `docs/playbooks/经验库/review-queues/cross-functional-20261127/`（平台运营近一年 71、方法论近一年 27、旧方法论 22），完整池在实验包 `mining/`。这些来源只有 `unreviewed` 或 `ready_for_manual_review` 状态，不计入 606 条经验，也不参与策略资格。平台操作结论只用近一年来源；方法论可保留更早来源。

## 二、20 个机制族

| 机制 | 主要意图 | 采用条件／调整方向 |
|---|---|---|
| `borrowed_audience` | 规模、声量、采用 | 小账号、目标人群聚集；无互动时换受众或钩子 |
| `proven_demand` | 规模、声量 | 有近期已验证选题；只借框架，不逐字复制 |
| `search_seat` | 规模、采用、效率 | 有明确搜索原话与长尾需求；修承接与首用 |
| `official_tap` | 规模、声量 | 官方话题、目录或活动入口当前可用 |
| `volume_probability` | 规模、声量 | 单条成本可控且质量分≥70；低质量先修内容 |
| `rule_window` | 规模、声量、效率 | 有明确时间窗与新鲜证据，按窗口调整节奏 |
| `story_pull` | 规模、声量 | 有真实故事、失败或数据，不制造情绪 |
| `trust_nodes` | 规模、采用、效率 | 有垂直 KOC 与信任节点，不唯粉丝量 |
| `sequence_window` | 复用、采用、效率 | 有细分密度和次序，先打透再扩相邻场景 |
| `compound_loop` | 规模、采用、复用 | 已有接受结果；把输出变成下一批输入 |
| `product_embedded` | 规模、采用 | 有可分享产出物，产品出口带承接 |
| `value_exchange` | 采用、商业、规模 | 有私有数据或稀缺资产可交换 |
| `paid_amplify` | 规模、效率 | 明确允许付费且已有赢家，只放大已验证内容 |
| `competitor_events` | 规模、采用、商业 | 有真实竞品事件与迁移承接物 |
| `own_the_venue` | 规模、声量 | 有目录、榜单、认证或周报等长期资产 |
| `alliance_bundle` | 采用、商业、规模 | 有互补伙伴和共同用户 |
| `event_waves` | 规模、声量、采用 | 有监管、关停、预算或平台迁移事件 |
| `radical_transparency` | 声量、采用、规模 | 有可公开真实数据与授权，设退出条件 |
| `agent_surfaces` | 规模、采用 | 有 Agent 可读产品页、API、Demo 或 MCP |
| `diagnostic_probe` | 效率、采用 | 有驳回、403、审核或接口探针，先诊断再调整 |

每张卡保存 `intents / stages / channels / required_assets / evidence_refs / corpus_examples / usage_boundary`。当前多数卡为 `experiment_only`，不是正式策略结论。

## 三、根据实测结果重选

带上同一 `portfolio_id` 和最新读数调用 `strategy-adjust`。宿主同时看到上次决定、上次推迟的选项及本次发生的变化，可以继续、换组合、等待或停止。某项指标尚未采集时可以留空；确实观测为零时填 0。两者对决策有不同含义。

下表记录兼容模式下的离线估算，用于与宿主决定比较。

| 当前证据 | 下一动作 | 下一机制与倍率 |
|---|---|---|
| 渠道停止／403 | `recover_channel` | `diagnostic_probe`，0 |
| 质量分 <70 | `revise_quality` | 当前机制，0.5 |
| 没有结果数据 | `explore` | 当前机制，1.0 |
| 有接受结果、无第二任务 | `build_retention_loop` | `compound_loop`，1.0 |
| 有接受结果和第二任务 | `scale_up` | 当前机制，1.5 |
| 有首用、无接受结果 | `improve_first_task` | `diagnostic_probe`，0.75 |
| 有互动、无首用 | `improve_asset` | `product_embedded`，0.75 |
| ≥30 动作、无合格互动 | `switch_audience_or_hook` | `borrowed_audience`，0.5 |
| 样本不足 | `explore` | 当前机制，1.0 |

倍率仅用于离线估算。实际窗口读取独立签署的作业、账号额度和停止条件。接受结果只影响当前上下文，不证明因果，也不把经验普遍化。

## 四、CLI

```bash
mkt growth strategy-census
mkt growth strategy-select --file examples/strategy-context.json
mkt growth strategy-adjust \
  --file examples/strategy-context.json \
  --outcomes examples/strategy-outcomes.json
```

`strategy-select` 和 `strategy-adjust` 使用相同的组合协议。读取 `selection_mode` 区分宿主决定和兼容排名。当前选择在 `active_choices`，各阶段的理由、停止条件和重审时机在 `portfolio.plan`。兼容排名保留原先的前三候选，供既有调用方读取。

## 五、研究边界

- 606 条是已有语料规模，不是策略有效性证明。
- 当前没有新增外部采集；本图谱不声称覆盖所有增长机制或最新平台变化。
- 旧战术中的具体倍数、阈值和时间窗仍需 freshness 复核；官方规则、社区经验与 OVO 自有实测不能混写。
- 后续需要用真实结果事件验证策略卡的外部效度，不能只提高选择分数。

## 在授权时间窗内选择下一项任务

业务负责人给出目标、开始与结束时间。宿主每次看到仍可执行的作业、已签数量、业务目标、前序回执、剩余时间和新到的候选，自行决定先做哪一项、使用哪条策略，或何时再看。窗口模式从普通调度入口启动。示例中的历史日期需换为本次窗口。

```bash
python3 mkt.py cycle jobs-serve --file examples/adaptive-window.json --dry-run
python3 mkt.py cycle jobs-serve --file window.json --planner-adapter examples/window-codex-adapter.json
```

- 在窗口清单旁的 `batches/<run-id>/jobs.json` 放独立批次，按普通 `jobs-preview`、`jobs-approve` 签署。每项的 `at` 表示最早可做时间，`expire_after_sec` 决定最晚时间。希望宿主经常调整顺序时，把可独立完成的工作签成短作业，给多个任务相互重叠的窗口。已执行中的作业在结算后交回选择权。
- `targets` 表示本批批准执行的数量，顶层作业字段 `business_targets` 保留负责人期望达到的数量。`opportunity` 写明谁需要什么、为什么现在值得做。已按某条研究策略准备的队列，可在作业里声明对应的 `reply_strategy_ids`，签署时随作业冻结。新批次用独立 ID，运行中的窗口会发现新签署的任务。
- 在 `batches/candidates/` 原子写入与 `examples/reply-growth-review.json` 同结构的候选。宿主可在空档用对应平台的选帖策略复核它。检查结果按内容摘要写到 `state/window-dispatch/<id>/reviews/`。进入发送批次仍须通过已有作业签署。GitHub 看贡献是否被采纳，X 看回复和主页访问，小红书看真实体验与主页内容是否对应。
- `growth strategy-select` 的机制候选和九平台的选帖、写法、主页、指标共用正式策略数据。把研究卡的 `manual_only` 理解为该研究玩法的人工作业边界。账号身份、权限、配额和实际写路径始终由执行层判定。新研究中的新鲜度、回复竞争度作选题提示。过往案例、评分与每波目标均不能当作转化预测。
- 宿主可以返回带理由的 `wait_until`。新批次、新候选或回执变化会提前唤醒；不可执行的选择留在决策记录中。模型超时后保留原队列。复盘时对照 `decisions.jsonl`、执行账本和独立业务观察。

窗口清单可用 `review_at` 指定独立复盘时间。例如 07:30 停止执行，08:30 保存本窗口的作业结果、宿主错误和候选复核数。连续运行的服务会等到指定时间，重启后给出实际复盘时间。复盘复用夜间报告器，按已签作业 ID 核对逐波回执，并记录失败分类、独立业务观察、未决项及优化项。缺波次证据会列出作业 ID，同夜其他任务的回执不计入该窗口。
