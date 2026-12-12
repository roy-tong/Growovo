<p align="center">
  <img src="docs/assets/logo.png" width="400" alt="Growovo">
</p>

<p align="center"><strong>找到真正的用户，推动产品增长。</strong><br>
<em>Find users. Grow adoption.</em></p>

<p align="center"><strong>简体中文</strong> · <a href="README.en.md">English</a></p>

开源 AI 收入增长与销售开发服务。研究目标市场，执行一小批获客与跟进，交付合格商机或实际到会的会议。

*边界：交付合格商机与真实到会，不以发送量、名单数量或内容数量作为成功标准。*

Growovo 是一项 AI 原生收入增长与销售开发服务，面向已有可销售产品、缺少完整销售开发团队的 B2B 软件与科技企业。给出产品事实、目标市场、渠道授权和预算，Growovo 研究合格机会、执行触达与跟进，并分别记录发送、回复、首用、合格商机和实际到会。

[OVO Lab 统一官网](https://roy-tong.github.io/ovo/) · [受控执行示例](https://roy-tong.github.io/Growovo/examples/controlled-run.html) · [当前能力](docs/feature-status.md) · [English README](README.en.md)

**关注进展：** [X @elliwoodtong](https://x.com/elliwoodtong) · [加入 OVO Lab Discord](https://discord.gg/UqrM8MCXb)

```bash
# 稳定版（零网络、零账号，30 秒本地离线体验授权门禁、幂等拦截与结果卡）
<!--OVO:growovo-stable-->pipx install growovo==1.18.0
mkt demo<!--/OVO:growovo-stable-->
# 写入 ./data/demo
```

> **For English developers ([English README](README.en.md)):** Looking for idempotent agent write gateways (`in_flight -> committed / indeterminate / failed`), claim-key deduplication, or timeout readback recovery? Inspect [`core/action_gateway.py`](core/action_gateway.py) and [`core/bridge/gh_post.py`](core/bridge/gh_post.py), run `mkt demo` offline, or **[open an issue](https://github.com/roy-tong/Growovo/issues/new)** to compare a sanitized timeout trace. **⭐ Star** to follow.

## 为什么需要 Growovo

AI 正在让生产和创造变得充裕，但需求、注意力和信任依然稀缺。当越来越多的人可以借助 AI 开发产品，产品供给会增加，市场竞争也会更加激烈；而当所有人都能自动生成营销内容时，更多内容并不一定带来更多用户。

过去创业者最大的困难是把产品做出来。未来，在越来越多的软件领域，最大的困难是找到真正有需求的人，让他们发现、理解、使用并持续使用你的产品。这是一个**市场增长缺口**——生产能力与真实市场采用之间的缺口。Growovo 的存在就是为了补上它。

## 问题所在：通用 Agent 能写策略，Growovo 把日常工作接过去

好的增长服务不是替你生成更多文案，而是让监听、筛选、回复、跟进和业务整理不再每天依赖你亲自处理。

营销动作被成功执行，不代表营销目标被实现。Growovo 要解决的也不是营销自动化本身，而是如何让自动化服务于真实市场结果。

## 你会得到什么

- **找到目标市场。** 明确产品的目标用户、核心场景与增长机会。
- **接触对的人。** 在合适的渠道和真实需求场景中接触潜在用户。
- **承担运营执行。** 在授权范围内执行内容、社区、渠道和增长运营，而不只是给建议。
- **从结果中学习。** 根据真实市场反馈持续优化策略和资源投入。

### 三种增长服务

| 服务 | 你要提供什么 | Growovo 负责什么 |
| --- | --- | --- |
| **Managed Growth** | 已有产品、运营目标和渠道授权 | 持续市场监听、合格机会、授权动作、回复跟进和运营复盘 |
| **First Users** | 产品链接、目标人群和必要授权 | 寻找真实需求、推进首次使用、处理上手问题并记录激活证据 |
| **Distribution Intelligence** | 网站、开源项目或 Agent 应用 | SEO/GEO 检查、Agent 发现与安装测试、首次成功和后续复测 |

优先从 **Managed Growth** 开始：先证明它确实减少了你的重复劳动，再验证增长效果。First Users 是目标导向服务，不承诺固定用户数量。

## 第一次感受到：有人真的在替我处理业务

一个好的首次结果，不是一篇更完整的 GTM 方案，而是你终于不用亲自做那些事：

- **市场有变化时，工作会进入队列。** 真实事件变成支持、机会评估、回复或跟进任务。
- **已有用户不会被当成新线索。** 历史对话、当前关系、试用失败和后续状态一起决定下一步。
- **执行之后还有后续。** 平台回读、真实回复、首次成功和重复使用分别进入记录。
- **没有合格机会时，可以不做动作。** 不为了完成发送量而骚扰用户或制造内容。

你决定服务谁、允许什么、何时继续或停止。新账号、新权限、高影响力声明和不可逆承诺进入相应审核；未知外部结果不会自动重发。

## 真实案例：73 条推文，0 个新增 Star

一次历史发布实验在 **11 小时内发出 73 条推文，新增 Star 为 0**。当晚没有走 Growovo 账本，这个结果不能被包装成增长，也不证明 X 永远无效；它直接推动了今天的度量方式：

**真实任务 → 授权执行 → 合格互动 → 首次成功 → 主动复用 → 生产集成。**

发送量、曝光和 Star 不承担增长证明。[阅读完整发布复盘](docs/launch-autopsy-20261105.md)，或打开一个[可重放的受控执行案例](https://roy-tong.github.io/Growovo/examples/controlled-run.html)。

## 如何工作

```text
真实市场事件
    ↓
宿主 Agent：判断机会与下一步
    ↓
Growovo：授权、配额、抑制、执行、回读、恢复
    ↓
真实互动 / 产品事件 / 激活与留存证据
    ↓
下一轮运营或产品修正
```

CLI、MCP 和持久运行时使用同一业务状态。可以用自然语言查询进展、暂停、恢复和调整目标，不必理解内部 Cycle、Lease 或 Action Ledger。

## 两种开始方式

### 面向 Agent 用户

把业务目标直接交给你的 Agent，不需要准备任务文件或技术配置：

> 这是我的 GitHub 项目。帮我找到真正需要这个产品的人，在我授权的渠道内接管日常增长运营，持续跟进用户反馈，每周告诉我实际获得了什么结果。

宿主 Agent 会先复述目标、成功标准和授权边界，然后按现有 Growth Service 推进日常运营。

### 面向开发者

先跑离线 Demo，再决定连接哪些真实渠道：

```bash
# 看当前渠道能力
python3 mkt.py grow platforms

# 由人明确授权；Agent 不自我授权
python3 mkt.py policy enable --actions email:message --by "$USER"

# 创建运营计划
python3 mkt.py grow launch g1 --facts facts.json \
  --goal commercial.conversations --channels email

# 确认范围后开启；只有实际宿主支持时才称为持续后台运行
python3 mkt.py grow arm g1
python3 mkt.py grow daemon g1

# 一句话建立长期增长委托，再查看业务成果和下一步
python3 mkt.py growth delegate --objective "持续获得真实用户并减少日常运营劳动" --repo . --slug owner/repo --by "$USER"
python3 mkt.py growth business SERVICE_ID
python3 mkt.py growth advance SERVICE_ID --by "$USER"

# 默认看业务结果、未完成事项和下一步；--json 查看完整技术与恢复状态
python3 mkt.py grow status g1 --explain
python3 mkt.py grow status g1 --explain --json
python3 mkt.py grow daily g1
python3 mkt.py grow review g1 --days 7
```

官方 API / SMTP 是默认优先路线；已有浏览器写原语只能在显式具名 owner-attested 窗口内通过 WebMonitor 受管标签组执行。`autonomous_write` 只表示业务技术能力，X 策略固定 `platform_permission=false`，账号所有者授权不等于平台许可。未授权账号、验证码/挑战和风控对抗继续禁止。详见[平台自动执行矩阵](docs/platform-automation-matrix.md)。

## 质量与信任

- 由人明确授权，Agent 不自我授权；未知外部结果不会自动重发。
- 执行量、真实互动、人工时间、首次成功和主动复用分别记录，互不替代。
- 本地 Demo、合成事件和进程启动成功都不是外部用户采用。
- 没有合格机会时可以不动作，不为完成发送量制造内容。

## 增长方法与产品哲学

Growovo 不需要重新发明一套增长方法论，而是把成熟方法组织成可委托的服务：

| 方法传统 | 对 Growovo 的贡献 |
| --- | --- |
| STP | 市场细分、目标用户与定位 |
| Google 搜索营销 | 捕获已经存在的需求 |
| 字节 O-5A | 需求激发与用户关系运营 |
| 阿里 AIPL | 消费者生命周期管理 |
| AARRR / PLG | 获取、激活、留存与产品驱动采用 |
| 增长实验 | 持续实验与策略迭代 |
| GEO / Agent 分发 | AI 介导的信息与服务发现 |

长期目标是**自主 GTM 服务**：让一人公司也拥有一支可以持续工作的 AI 增长团队。

## 路线图

- **当前可用：** 持久运营状态、授权与配额、真实渠道回读、入站回复、生命周期与跟进、增长实验、Proof 导出和本地 Agent Adoption 测试。
- **下一步验证：** 七天持续托管、真实产品激活/留存、独立 Agent 主动发现与选择，以及第二个有效运营批次。
- **采用口径：** 执行量、真实互动、人工时间、首次成功和主动复用分别记录；发送量、曝光和 Star 不承担增长证明。

详细实现状态见[功能状态](docs/feature-status.md)。

## OVO 产品生态

OVO Lab 是 AI 原生专业服务。我们选择能够充分利用模型能力、但仍需要专业资产、经营状态和履约责任的工作。

- **Verovo** — AI 经济核验与财务运营：把 AI 支出核到实际任务。
- **Growovo** — 收入增长与销售开发：交付合格商机，不是发送量。
- **Askovo** — 实证研究与需求验证：用一手证据验证产品决定。
- **Folovo** — 专业信息与内容运营（early preview）：把持续信息优势变成专业内容。

## 继续了解

- [自动运营配置](docs/grow-autonomous-operations.md)
- [增长服务](docs/growth-service.md)
- [真实案例](docs/cases/README.md)
- [平台自动执行矩阵](docs/platform-automation-matrix.md)
- [Agent Skill](skills/growovo-gtm/SKILL.md) · [llms.txt](llms.txt) · [AGENTS.md](AGENTS.md)
- 社区：[Discord](https://discord.gg/UqrM8MCXb) · [X / @elliwoodtong](https://x.com/elliwoodtong)

Growovo 以 MIT 协议开源。带来一个真实产品和一项运营目标，先让它承接一周里你最不想重复做的那部分工作。

**验证等级说明：** 仓库和文档中的 PROVEN / PORTED / UNVERIFIED / DISABLED 描述技术验证状态，不代表业务增长或外部采用。执行量、互动、激活和增量增长分别核验。
