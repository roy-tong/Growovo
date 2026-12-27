<p align="center">
  <img src="docs/assets/logo.png" width="400" alt="Growovo">
</p>

<p align="center"><strong>Find users. Grow adoption.</strong><br>
<em>Find your market, execute growth operations, and learn from real market outcomes.</em></p>

<p align="center"><a href="README.md">简体中文</a> · <strong>English</strong></p>

> [!IMPORTANT]
> **Consolidation Notice (2026-12):** Growovo's organic social operations, community engagement, B2B sales-development outreach (with post-send readback and relationship memory), and SEO/GEO checks have been consolidated into **[Adovo (`roy-tong/Adovo`)](https://github.com/roy-tong/Adovo)** ([Product Page](https://roy-tong.github.io/ovo/adovo/en.html)) for unified paid + organic commercial growth. Existing `mkt` CLI commands remain supported via compatibility aliases; please use **[Adovo](https://github.com/roy-tong/Adovo)** for new growth workflows.

Open-source AI growth operations service. Built on one shared, controlled growth runtime (authorization, quotas, suppression, relationship memory, and evidence ledgers), serving six distinct growth service scenarios from developer adoption and community operations to B2B sales development.

*Scope: verified adoption, resolved user issues, qualified conversions, retention, or qualified opportunities — never raw send volume, list size, or post count.*

Growovo is an AI-native growth operations service for software products, open-source projects, and technology teams. Provide product facts, growth objectives, authorized channels, and a budget. On top of one shared growth runtime, Growovo runs Developer Growth, Community Operations, Content Growth, B2B Sales Development, Lifecycle Growth, and Distribution Intelligence — keeping sends, replies, first success, resolved issues, retention, and qualified opportunities on separate evidence layers.

[OVO Lab unified website](https://roy-tong.github.io/ovo/en.html) · [Controlled-run example](https://roy-tong.github.io/Growovo/examples/controlled-run.en.html) · [Current capabilities](docs/feature-status.md) · [中文 README](README.md)

**Follow the build:** [X @elliwoodtong](https://x.com/elliwoodtong) · [Join the OVO Lab Discord](https://discord.gg/UqrM8MCXb)

```bash
# Stable (zero network, zero accounts — 30s offline demo of auth gates, idempotent refusals & result cards)
<!--OVO:growovo-stable-->pipx install growovo==1.20.4
mkt demo<!--/OVO:growovo-stable-->
# writes ./data/demo
```

> **Debugging agent double-writes or timeout readback?** Inspect the claim-key state machine ([`core/action_gateway.py`](core/action_gateway.py)) and GitHub readback adapter ([`core/bridge/gh_post.py`](core/bridge/gh_post.py)), or **[open an issue](https://github.com/roy-tong/Growovo/issues/new)** with a sanitized timeout trace to compare recovery flows. **⭐ Star** to bookmark.

## Why we exist

AI is making production and creation abundant, but demand, attention and trust remain scarce. As more people can build products with AI, supply increases and competition intensifies. And when everyone can generate marketing content automatically, more content does not necessarily mean more users.

The hardest problem used to be building the product. In a growing number of software markets, the hardest problem is finding the people who genuinely need it, and getting them to discover, understand, use and keep using it. This is a **growth gap** between production capacity and real market adoption. Growovo exists to close it.

## The problem: a general agent can write the strategy. Growovo handles the daily work.

A useful growth service does not generate more marketing copy. It removes the daily need to monitor, filter, reply, follow up and organize the business yourself.

A successfully executed marketing action is not a marketing result. Growovo is not about marketing automation itself; it is about making automation serve real market outcomes.

## What you get

- **Find the Market.** Identify the target users, core scenarios and growth opportunities for your product.
- **Reach the Right People.** Contact potential users in the right channels and real demand contexts.
- **Operate the Growth.** Execute authorized content, community, channel and growth operations — not just advise.
- **Learn from the Results.** Keep optimizing strategy and resource allocation from real market feedback.

### Six growth service scenarios

Growovo runs six first-class growth service scenarios on top of its shared growth runtime (`growth_service`, `action_gateway`, cross-channel relationship memory, and evidence ledgers). Each scenario defines primary outcomes, anti-metrics, risk tiers, and attribution windows (`python3 mkt.py growth scenario list`):

| Scenario | Primary outcomes | What Growovo handles |
| --- | --- | --- |
| **Developer Growth** | `first_success`, `real_adoption`, `repeat_usage`, `star_fork_pr` | Technical problem engagement, quickstart onboarding, open-source directory PRs, and repeat developer adoption |
| **Community Operations** | `issue_resolved`, `meaningful_reply`, `community_relationship_retained` | Inbound GitHub / Discord / X triage, substantive maintainer replies, feedback synthesis, and contributor retention |
| **Content Growth** | `qualified_reach`, `qualified_visit`, `target_user_conversion` | Evidence-backed technical publishing, channel-native repurposing, and qualified visitor-to-user conversion |
| **B2B Sales Development** | `qualified_lead`, `opportunity`, `attended_meeting` | Account trigger research, authorized outreach cadence, qualification, and attended meeting verification |
| **Lifecycle Growth** | `activation`, `retention`, `reactivation` | Onboarding blocker fixes, churn-risk interventions, cohort retention check-ins, and dormant user reactivation |
| **Distribution Intelligence** | `channel_discovered`, `distribution_efficiency`, `install_to_first_success` | SEO/GEO and agent discoverability audits, install-to-first-success testing, and channel efficiency attribution |

Across all six scenarios, raw send count, raw post volume, and unqualified impressions remain explicit anti-metrics — never proof of growth.

## The first win: the business moves without your constant supervision

A useful first result is not a longer GTM document. It is the work you no longer have to do:

- **Real events create real work.** A support question, reply, product failure or qualified opportunity becomes the next business task.
- **Existing users are not treated as new leads.** Conversation history, current relationship state, failed trials and follow-ups inform the next move.
- **Execution has a next step.** Platform readback, real replies, first value and repeat use remain separate observations.
- **No qualified opportunity can mean no external action.** The system does not manufacture outreach to satisfy a volume target.

You decide whom to serve, what is allowed and when to continue or stop. New accounts, new permissions, high-impact claims and irreversible commitments require the appropriate review. Unknown external results are never automatically retried.

## Real example: 73 posts, zero new Stars

One historical launch sent **73 posts in 11 hours and produced zero new GitHub Stars**. It did not run through Growovo’s ledger that night. The result does not prove that X never works, but it does prove that send volume is not adoption. That launch directly shaped the measurement ladder used today:

**Real task → authorized execution → qualified interaction → first value → repeat use → production integration.**

Send volume, impressions and Stars do not prove growth. [Read the full launch autopsy](docs/launch-autopsy-20261105.md), or open a [replayable controlled execution case](https://roy-tong.github.io/Growovo/examples/controlled-run.en.html).

## How it works

```text
Real market event
    ↓
Host agent: assess the opportunity and next move
    ↓
Growovo: authorization, quota, suppression, execution, readback and recovery
    ↓
Real interaction / product event / activation or retention evidence
    ↓
The next operating or product decision
```

CLI, MCP and the persistent runtime share the same business state. Ask for progress, pause, resume or change the goal in natural language without learning internal cycle, lease or ledger concepts.

## Start in two ways

### For agent users

Bring the business goal to your agent — no task files or technical config:

> Here is my GitHub project. Find the people who actually need it, take over the daily growth operations inside my authorized channels, keep following up on user feedback, and report every week what was actually achieved.

The host agent restates the goal, success criteria and authorization boundary, then runs the daily loop through the existing Growth Service.

### For developers

Run the offline demo first, then choose the real channels to connect:

```bash
# Inspect current channel capabilities
python3 mkt.py grow platforms

# A person grants authorization; the agent never authorizes itself
python3 mkt.py policy enable --actions email:message --by "$USER"

# Create the operating plan
python3 mkt.py grow launch g1 --facts facts.json \
  --goal commercial.conversations --channels email

# Arm after reviewing the scope; background claims depend on the actual host
python3 mkt.py grow arm g1
python3 mkt.py grow daemon g1

# Delegate a long-running growth objective, then read the business result
python3 mkt.py growth delegate --objective "Grow real adoption while reducing daily operating work" --repo . --slug owner/repo --by "$USER"
python3 mkt.py growth business SERVICE_ID
python3 mkt.py growth advance SERVICE_ID --by "$USER"

# Read business results and next actions by default; --json adds technical state
python3 mkt.py grow status g1 --explain
python3 mkt.py grow status g1 --explain --json
python3 mkt.py grow daily g1
python3 mkt.py grow review g1 --days 7
```

Official APIs and SMTP are preferred. Existing write primitives may run through WebMonitor-managed tabs inside a named owner-attested window. `autonomous_write` describes business capability only; X policy keeps `platform_permission=false`, and owner authorization is not platform permission. Unauthorized accounts, CAPTCHA/challenge bypass and risk-control evasion remain forbidden. See the [platform automation matrix](docs/platform-automation-matrix.md).

## Quality and trust

- A person grants authorization; the agent never authorizes itself, and unknown external results are never automatically retried.
- Execution, qualified interactions, human time, first value and reuse are recorded separately and never substituted for one another.
- A local demo, synthetic event or successful process launch is not external adoption.
- No qualified opportunity can mean no action; the system does not manufacture content to meet a volume target.

## Growth methods and philosophy

Growovo does not reinvent growth methodology. It organizes mature practice into a delegable service:

| Tradition | What it contributes |
| --- | --- |
| STP | Segmentation, target users and positioning |
| Google search marketing | Capturing demand that already exists |
| ByteDance O-5A | Demand creation and audience relationships |
| Alibaba AIPL | Consumer lifecycle management |
| AARRR / PLG | Acquisition, activation, retention and product-led adoption |
| Growth experimentation | Continuous experiments and strategy iteration |
| GEO / agent distribution | AI-mediated information and service discovery |

The long-term goal is an **autonomous revenue growth and sales development service**: a one-person company with an AI growth team that keeps working.

## Roadmap

- **Available now:** persistent operating state, authorization and quotas, real channel readback, inbound replies, lifecycle and follow-up state, growth experiments, proof exports and local agent-adoption tests.
- **Next to validate:** seven-day delegated operations, real activation and retention, independent agent discovery and selection, and a second valid operating batch.
- **Adoption measurement:** execution, qualified interactions, human time, first value and reuse stay separate. Sends, impressions and Stars do not prove growth.

See [feature status](docs/feature-status.md) for implementation boundaries.

## OVO ecosystem

OVO Lab is AI-native professional services. We choose work that benefits from stronger models and general agents, yet still needs professional assets, operations and accountability.

- **Verovo** — AI economics and financial verification: audit AI spend back to actual tasks.
- **Growovo** — revenue growth and sales development: deliver qualified opportunities, not send volume.
- **Askovo** — empirical research and demand validation: validate product decisions with primary evidence.
- **Folovo** — professional information and content operations (early preview): turn sustained information advantage into content.

## Continue

- [Autonomous operations setup](docs/grow-autonomous-operations.md)
- [Growth Service](docs/growth-service.md)
- [Real cases](docs/cases/README.en.md)
- [Platform automation matrix](docs/platform-automation-matrix.md)
- [Agent Skill](skills/growovo-gtm/SKILL.md) · [llms.txt](llms.txt) · [AGENTS.md](AGENTS.md)
- Community: [Discord](https://discord.gg/UqrM8MCXb) · [X / @elliwoodtong](https://x.com/elliwoodtong)

Growovo is MIT open source. Bring one real product and one operating goal. Start with the work you least want to repeat next week.

**Verification labels:** PROVEN / PORTED / UNVERIFIED / DISABLED describe technical verification, not business growth or external adoption. Execution, engagement, activation and incremental growth are measured separately.
