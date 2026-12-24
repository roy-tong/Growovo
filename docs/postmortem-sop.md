# 夜间循环收尾复盘 SOP

> 适用对象：跑完 ≥5 波或 ≥100 个外部动作的夜间互动任务（`mkt cycle jobs-*` / `cycle run`）。
> 执行命令：`python3 mkt.py cycle postmortem`（只读已有回执，只写复盘文件）
> 输出：`data/state/postmortem/<night>.json`（schema `growovo.cycle-postmortem/1`）

这份 SOP 只解决一件事：**任务结束以后，结论别留在会话里**。会话会被压缩、agent 会换人，
而「昨夜为什么少发了 37 条、那 3 条 indeterminate 后来怎么处理的」必须留在可复查的文件里。

---

## 1. 什么时候跑

| 时机 | 是否必须 |
| --- | --- |
| 大型任务（≥5 波或 ≥100 外部动作）跑完 | **必须**，与 `jobs-approve` 前的 `cycle feasibility` 成对 |
| 波次出现 `ok=false`、`stopped`、大量 `indeterminate` | **必须**，作为事故记录的一部分 |
| 小批次（<5 波且 <100 动作） | 建议，至少留一份逐波回执 |
| 中途失败或被打断 | 必须：复盘记录「停在哪、为什么、没做什么」，不能只口头说明 |

复盘不是审批、不是验收结论。它**不**替代 `cycle receipts`（账本核对）和独立业务观察。

---

## 2. 命令

```bash
python3 mkt.py cycle postmortem --night 2026-11-22 \
  --case-id growovo-<案例 slug> --by <复盘人>
```

- `--night`：夜间起始日；不填取最新有波次的一夜。
- `--scheduled-only`：只复盘定时波次，补发/辅助波次单独计数（与 `cycle report` 同口径）。
- `--case-id`：关联 `01-AI资料/族级文档/ovo-真实任务资产库/registry/cases.jsonl` 的案例 id。
- `--by`：具名复盘人。没有署名的复盘不能进案例库。
- `--out`：自定义路径；默认 `data/state/postmortem/<night>.json`。
- `--force`：覆盖已有复盘。默认**拒绝覆盖**，避免把当晚结论改写成「事后看起来更好」的版本。

输出始终是 JSON（与其他 `cycle` 子命令一致）；人类可读摘要走 stderr。
退出码：`0` = 复盘完整（无未决项）；`2` = 已写入但存在未决项（`status: attention`）。

已有复盘且内容不同 → 退出 2 并说明需要 `--force`；`--force` 覆盖时文件里会记 `supersedes.digest`。

---

## 3. 必须写进案例库的五段

复盘文件已经按这五段组织，回填时逐段对照，不要只复制 `totals`：

| 段落 | 字段 | 回填到 |
| --- | --- | --- |
| 逐波回执 | `receipts[]`（target / planned / attempted / committed / deferred / unattempted / results） | `cases.jsonl` 的 `execution` 层 + `registry` 附件路径 |
| 失败分类 | `failures.rows[]`（reason / count / wave_hits / stage / category / examples） | `incidents.jsonl`：一条原因码一条事故记录 |
| 业务读数 | `business`（status / attribution / metrics / note） | `cases.jsonl` 的 `business` 层；`not_included` 就写 `not_included` |
| 未决项 | `open_items[]` | `cases.jsonl` 的 `open_items`，逐条带 `evidence` 路径 |
| 优化项 | `optimizations[]` | `cases.jsonl` 的 `optimizations`；每条注明是否已采纳 |

`failures.by_category` 用于判断**缺口性质**，不要只用总数：

- `supply`：排程供给不足 → 修候选/成稿，别加发。
- `capacity`：额度或预算到手了但没动 → 补供给或下调目标。
- `candidate`：目标/正文不合格 → 修备料，不要靠加量补。
- `policy`：被自己的规则拦 → 用 `mkt strategy lifecycle` 排复审，不直接放宽。
- `platform`：平台侧拒绝/未渲染 → 记 `incidents.jsonl`，当夜不重试同一动作。
- `unregistered`：原因码没登记 → 见下一节。

---

## 4. 复盘里出现 `unregistered` 怎么办

1. 先确认这是**真实回执**里的状态，不是测试或旧格式（`receipts[].examples` 给出渠道、动作与错误原文）。
2. 分类登记位置：
   - 逐条拒绝原因码 → `core/policy_lifecycle.CATALOG`（`stage` + `category`）。
   - 引擎结果状态 → `core/cycle_postmortem.RESULT_CATEGORY`。
3. 登记要附一条真实回执样例；登记错了会把候选问题读成策略问题。
4. 登记后重跑复盘，`unregistered` 应为空并写进案例库；旧复盘不覆盖，用 `--force` 记 `supersedes`。

---

## 5. 红线

- **不重试**：复盘不发送、不重试、不改队列。`indeterminate` 只做对账（`cycle receipts`），
  重发同一条动作是新的外部写，要另行授权。
- **不把 committed 当增长**：`business.status = not_included` 就是没读数；粉丝、star、
  注册、激活要 `cycle observe` 导入的独立观察。
- **不美化**：复盘是当夜记录。目标缺口、失败波次、未登记原因码都原样保留；
  修正结论要新增一份复盘，而不是改旧的。
- **不自动执行优化项**：`optimizations[]` 全部带 `auto_apply: false`，采纳与否由人决定。
- **不发原始凭据**：复盘不复制正文、账号、Cookie、登录态；只留渠道、动作、原因码与错误摘要。

---

## 6. 一次完整收尾的顺序

```bash
python3 mkt.py cycle feasibility --file <jobs.json>    # 跑之前：INFEASIBLE 不签
python3 mkt.py cycle jobs-serve --file <jobs.json>     # 跑
python3 mkt.py cycle receipts --night <night>          # 账本与波次独立核对
python3 mkt.py cycle report --night <night>            # 当波汇总
python3 mkt.py cycle postmortem --night <night> --case-id <slug> --by <人>   # 复盘
```

然后把 `postmortem` 的五段回填到真实任务资产库，并在 `01-AI资料/族级文档/ovo-真实任务资产库/README.md`
的对应章节说明这次任务解决了什么、留下了什么未决项。
