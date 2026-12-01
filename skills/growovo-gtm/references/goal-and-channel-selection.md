# 目标、渠道与转化：选平台之前的硬规则

从 `SKILL.md` 拆出来的参考层：agent 在「选目标、选平台、建渠道、推转化」时按需读
这一段，`SKILL.md` 只留判据和指针。命令与边界没有变，变的只是它们在上下文里的位置。

## 第 0 步：先选目标，再选平台

同一个产品，追 star、追真实使用、追第一笔付费是三套动作、三套平台、三套判据。
不要一上来问「打哪个平台」，先问「这一轮到底要什么」。

| 目标族 | 追什么 | 它不证明 |
|---|---|---|
| 声量 awareness | GitHub star、关注者、一次发射的讨论量 | 有人需要、会用、会付钱 |
| 使用 adoption | fork、外部 issue、真实数据提交、激活 | 愿意付费、会留存 |
| 商业 commercial | 合格对话、样本、报价、付费、复购 | 可规模化、单位经济成立 |

```bash
python3 mkt.py goal list --facts data/<workspace>/facts.json
python3 mkt.py goal plan --facts data/<workspace>/facts.json --goal commercial.first_paid
# 人选目标 + 平台；不选平台时用推荐组合
python3 mkt.py goal select --facts data/<workspace>/facts.json \
  --goal commercial.first_paid --platforms reddit,hackernews,github \
  --out data/<workspace>/goal-selection.json
# 也可以 1 主 + 1 辅（两个都达成才算成功）
python3 mkt.py goal select --facts data/<workspace>/facts.json \
  --goal awareness.stars --secondary adoption.real_data \
  --platforms github,hackernews,reddit \
  --out data/<workspace>/goal-selection.json
python3 mkt.py strategy build --facts data/<workspace>/facts.json \
  --selection data/<workspace>/goal-selection.json
python3 mkt.py strategy cadence --facts data/<workspace>/facts.json \
  --selection data/<workspace>/goal-selection.json --start 2026-11-05
# 只有 3 天：换冲刺打法（不压缩六周计划）
python3 mkt.py sprint plan --facts data/<workspace>/facts.json \
  --selection data/<workspace>/goal-selection.json --days 3 --start 2026-11-05
# 渠道：具体地方（subreddit/Slack/newsletter），不是平台
python3 mkt.py channel plan --facts data/<workspace>/facts.json \
  --selection data/<workspace>/goal-selection.json
# 转化：阶段、下一个动作、漏斗、报价
python3 mkt.py deal list
python3 mkt.py deal next
python3 mkt.py deal funnel
python3 mkt.py deal quote --id <deal> --offer diagnostic
```

硬规则：

- 一次最多 **1 主渠道 + 1 发射点 + 2 辅助平台**；发射平台不能单独当主渠道；
- 可选 **1 个主目标 + 1 个辅目标**；两个都达成才算成功，只达成一个不算；
- 目标没定，不建名单、不发消息、不报价；
- 目标值是排期形状，不是预测；没有基线就标「基线未提供」，不编数；
- 旧的复盘数字不能改写这一轮的主渠道——人群可能换了，旧效率不迁移；
- 目标达成只证明那一个数变了，不自动证明需求、付费或可规模化。

### 渠道与转化的两条硬规则

1. **渠道单位是 venue，不是平台。** r/FinOps 是渠道，Reddit 不是。先看 venue 的
   `promo`（allowed/limited/banned）、`access`、`signal_density`；banned 只能旁听/回答，
   不能发产品帖。一次 1 主 + 1 发射 + 2 辅助 + 2 旁听；经济学是假设区间，不是预测。
2. **转化单位是 deal stage，不是消息。** 14 个阶段，每个阶段只有一个下一个动作；
   没有 `qualified` 不给样本，没有 `readback` 不报价，没有 `paid` 不交付。
   所有阶段推进都必须有 evidence；进入 qualified 前先通过资格，报价只允许 readback；paid 可附独立 verification method/ref。同一对象最多 2 次动作，第三次是骚扰。

```bash
python3 mkt.py channel plan --facts f.json --selection s.json
python3 mkt.py deal next            # 今天该跟谁
python3 mkt.py deal funnel          # 掉在哪一步
python3 mkt.py deal quote --id deal-0001 --offer diagnostic
```

