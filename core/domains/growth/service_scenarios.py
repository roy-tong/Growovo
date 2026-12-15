"""First-class Growth Service Scenarios on Growovo's shared growth runtime (GRW-02).

Breaks narrow B2B SDR lock-in by modeling six distinct, outcome-accountable
growth service scenarios — Developer Growth, Community Operations, Content
Growth, B2B Sales Development, Lifecycle Growth, and Distribution Intelligence —
each with explicit primary outcomes, anti-metrics, risk tiers, attribution
windows, recommended motions, acceptance criteria, and deterministic outcome
evaluation.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA = "growovo.service-scenario/1"
EVALUATION_SCHEMA = "growovo.service-scenario-evaluation/1"
RECOMMENDATION_SCHEMA = "growovo.service-scenario-recommendation/1"

COMMON_ANTI_METRICS = ("raw_send_count", "sends", "messages_sent", "posts_sent")


@dataclass(frozen=True)
class ServiceScenario:
    scenario_id: str
    display_name: str
    display_name_zh: str
    summary: str
    primary_outcomes: Tuple[str, ...]
    anti_metrics: Tuple[str, ...]
    default_risk_tier: str
    attribution_window_days: int
    recommended_motions: Tuple[str, ...]
    acceptance_criteria: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": SCHEMA,
            "scenario_id": self.scenario_id,
            "display_name": self.display_name,
            "display_name_zh": self.display_name_zh,
            "summary": self.summary,
            "primary_outcomes": list(self.primary_outcomes),
            "anti_metrics": list(self.anti_metrics),
            "default_risk_tier": self.default_risk_tier,
            "attribution_window_days": self.attribution_window_days,
            "recommended_motions": list(self.recommended_motions),
            "acceptance_criteria": dict(self.acceptance_criteria),
        }

    def evaluate_outcomes(self, observed_metrics: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(observed_metrics, dict):
            raise ValueError("observed_metrics 必须是 JSON 对象")
        thresholds: Dict[str, float] = dict(self.acceptance_criteria.get("thresholds") or {})
        required_any = list(self.acceptance_criteria.get("pass_requires_any") or self.primary_outcomes[:1])
        min_distinct = int(self.acceptance_criteria.get("min_distinct_outcomes_for_pass", 1))

        observed_primary: Dict[str, float] = {}
        missing_primary: List[str] = []
        met_criteria: List[str] = []
        unmet_criteria: List[str] = []
        positive_outcomes: List[str] = []

        for metric in self.primary_outcomes:
            if metric not in observed_metrics or observed_metrics[metric] is None:
                missing_primary.append(metric)
                unmet_criteria.append(f"{metric} not observed")
                continue
            val = float(observed_metrics[metric])
            observed_primary[metric] = val
            if val > 0:
                positive_outcomes.append(metric)
            target = float(thresholds.get(metric, 1.0))
            if val >= target:
                met_criteria.append(f"{metric} ({val:g} >= {target:g})")
            else:
                unmet_criteria.append(f"{metric} ({val:g} < {target:g})")

        anti_detected: Dict[str, float] = {}
        for key in set(self.anti_metrics) | set(COMMON_ANTI_METRICS):
            if key in observed_metrics and observed_metrics[key] is not None:
                val = float(observed_metrics[key])
                if val > 0:
                    anti_detected[key] = val

        window_days = observed_metrics.get("attribution_window_days", self.attribution_window_days)
        window_exceeded = float(window_days) > float(self.attribution_window_days)

        if not observed_primary:
            verdict = "UNPROVEN"
            reason = (
                "No primary outcome metrics were reported; anti-metrics alone cannot prove progress."
                if anti_detected
                else "No primary outcome metrics were provided for evaluation."
            )
            next_rec = f"Instrument and report primary outcomes ({', '.join(self.primary_outcomes)}) inside the {self.attribution_window_days}-day window."
        else:
            key_hit = any(
                observed_primary.get(k, 0.0) >= float(thresholds.get(k, 1.0))
                for k in required_any
            )
            if key_hit and len(met_criteria) >= min_distinct and not window_exceeded:
                verdict = "PASS"
                reason = f"Met acceptance criteria for {self.display_name}: {', '.join(met_criteria)}."
                next_rec = "Maintain winning motions and track repeat/downstream durability in the next cycle."
            elif positive_outcomes:
                verdict = "PASS_WITH_GAP"
                gap_note = (
                    f"Attribution window ({window_days}d) exceeded scenario limit ({self.attribution_window_days}d)."
                    if window_exceeded
                    else f"Partial primary outcome progress ({', '.join(positive_outcomes)}), but full acceptance thresholds remain unmet."
                )
                reason = gap_note
                next_rec = f"Focus next cycle on unmet primary outcomes: {', '.join(unmet_criteria[:3])}."
            else:
                verdict = "FAIL"
                reason = (
                    "Observed activity only on anti-metrics with zero primary outcome movement."
                    if anti_detected
                    else "Measured primary outcomes are all zero within the attribution window."
                )
                next_rec = "Pause volume expansion, inspect targeting/message-market fit, and adjust motions before running another batch."

        return {
            "schema": EVALUATION_SCHEMA,
            "scenario_id": self.scenario_id,
            "display_name": self.display_name,
            "verdict": verdict,
            "reason": reason,
            "attribution_summary": {
                "attribution_window_days": self.attribution_window_days,
                "reported_window_days": window_days,
                "window_within_bound": not window_exceeded,
                "observed_primary_outcomes": observed_primary,
                "missing_primary_outcomes": missing_primary,
                "positive_outcomes": positive_outcomes,
                "met_criteria": met_criteria,
                "unmet_criteria": unmet_criteria,
                "anti_metrics_detected": anti_detected,
                "anti_metric_warning": bool(anti_detected and not positive_outcomes),
            },
            "next_recommendation": next_rec,
            "boundary": "Outcome evaluation reflects observed metrics inside the declared attribution window; raw send or post volume never counts as growth success.",
        }


SCENARIOS: Dict[str, ServiceScenario] = {
    "developer_growth": ServiceScenario(
        scenario_id="developer_growth",
        display_name="Developer Growth",
        display_name_zh="开发者与开源增长",
        summary="Drive real developer discovery, first successful run, repeat usage, and open-source ecosystem adoption (Stars, Forks, PRs).",
        primary_outcomes=("first_success", "real_adoption", "repeat_usage", "star_fork_pr"),
        anti_metrics=("raw_send_count", "vanity_impressions", "unqualified_star_burst"),
        default_risk_tier="low",
        attribution_window_days=14,
        recommended_motions=(
            "technical_problem_reply_and_showcase",
            "first_success_quickstart_onboarding",
            "github_ecosystem_and_directory_pr",
            "maintainer_release_changelog_distribution",
        ),
        acceptance_criteria={
            "pass_requires_any": ["first_success", "real_adoption", "star_fork_pr"],
            "min_distinct_outcomes_for_pass": 2,
            "thresholds": {"first_success": 1, "real_adoption": 1, "repeat_usage": 1, "star_fork_pr": 1},
            "rule": "Require at least two primary developer adoption signals (including first_success, real_adoption, or star_fork_pr) within 14 days.",
        },
    ),
    "community_operations": ServiceScenario(
        scenario_id="community_operations",
        display_name="Community Operations",
        display_name_zh="社区与用户运营",
        summary="Run responsive, trustworthy community support across GitHub, Discord, X, and forums to resolve issues and retain active relationships.",
        primary_outcomes=("issue_resolved", "meaningful_reply", "community_relationship_retained"),
        anti_metrics=("raw_send_count", "generic_bot_replies", "unanswered_thread_backlog"),
        default_risk_tier="low",
        attribution_window_days=7,
        recommended_motions=(
            "inbound_issue_and_question_triage",
            "substantive_maintainer_followup",
            "recurring_user_feedback_synthesis",
            "contributor_recognition_and_retention",
        ),
        acceptance_criteria={
            "pass_requires_any": ["issue_resolved", "community_relationship_retained"],
            "min_distinct_outcomes_for_pass": 2,
            "thresholds": {"issue_resolved": 1, "meaningful_reply": 2, "community_relationship_retained": 1},
            "rule": "Require resolved user issues or retained community relationships alongside meaningful replies within 7 days.",
        },
    ),
    "content_growth": ServiceScenario(
        scenario_id="content_growth",
        display_name="Content Growth",
        display_name_zh="内容与信号增长",
        summary="Publish evidence-backed technical content and multi-channel threads that drive qualified reach, visits, and target-user conversion.",
        primary_outcomes=("qualified_reach", "qualified_visit", "target_user_conversion"),
        anti_metrics=("raw_send_count", "raw_post_count", "unqualified_impressions"),
        default_risk_tier="low",
        attribution_window_days=14,
        recommended_motions=(
            "evidence_backed_case_and_tutorial_publishing",
            "cross_platform_native_repurposing",
            "high_intent_thread_participation",
            "landing_to_product_conversion_tracking",
        ),
        acceptance_criteria={
            "pass_requires_any": ["target_user_conversion", "qualified_visit"],
            "min_distinct_outcomes_for_pass": 2,
            "thresholds": {"qualified_reach": 100, "qualified_visit": 10, "target_user_conversion": 1},
            "rule": "Content succeeds only when qualified visits or target-user conversions materialize within 14 days, never on post volume alone.",
        },
    ),
    "b2b_sales_development": ServiceScenario(
        scenario_id="b2b_sales_development",
        display_name="B2B Sales Development",
        display_name_zh="B2B 销售开发与商机交付",
        summary="Research high-fit B2B accounts, run authorized multi-step outreach and follow-up, and deliver qualified leads, opportunities, or attended meetings.",
        primary_outcomes=("qualified_lead", "opportunity", "attended_meeting"),
        anti_metrics=("raw_send_count", "list_size", "unqualified_cold_blasts"),
        default_risk_tier="high",
        attribution_window_days=30,
        recommended_motions=(
            "account_trigger_research_and_enrichment",
            "personalized_authorized_outreach_cadence",
            "qualification_and_sample_diagnostic_delivery",
            "meeting_confirmation_and_readback_audit",
        ),
        acceptance_criteria={
            "pass_requires_any": ["opportunity", "attended_meeting"],
            "min_distinct_outcomes_for_pass": 1,
            "thresholds": {"qualified_lead": 2, "opportunity": 1, "attended_meeting": 1},
            "rule": "Require at least one verified opportunity or attended meeting within 30 days; raw cold email count is an anti-metric.",
        },
    ),
    "lifecycle_growth": ServiceScenario(
        scenario_id="lifecycle_growth",
        display_name="Lifecycle Growth",
        display_name_zh="生命周期激活与留存",
        summary="Convert signups into activated users, intervene early on churn risk, sustain cohort retention, and reactivate dormant users.",
        primary_outcomes=("activation", "retention", "reactivation"),
        anti_metrics=("raw_send_count", "signup_count_without_activation", "spam_reactivation_blasts"),
        default_risk_tier="medium",
        attribution_window_days=30,
        recommended_motions=(
            "first_run_blocker_intervention",
            "churn_risk_proactive_outreach",
            "cohort_retention_workflow_checkins",
            "value_anchored_dormant_reactivation",
        ),
        acceptance_criteria={
            "pass_requires_any": ["activation", "retention", "reactivation"],
            "min_distinct_outcomes_for_pass": 1,
            "thresholds": {"activation": 1, "retention": 1, "reactivation": 1},
            "rule": "Require verified activation, retention, or reactivation movement within 30 days; unactivated signups do not pass.",
        },
    ),
    "distribution_intelligence": ServiceScenario(
        scenario_id="distribution_intelligence",
        display_name="Distribution Intelligence",
        display_name_zh="分发智能与 Agent 发现",
        summary="Discover high-leverage distribution channels, audit SEO/GEO and Agent discoverability, and optimize install-to-first-success efficiency.",
        primary_outcomes=("channel_discovered", "distribution_efficiency", "install_to_first_success"),
        anti_metrics=("raw_send_count", "unverified_directory_count", "benchmark_score_without_real_install"),
        default_risk_tier="low",
        attribution_window_days=21,
        recommended_motions=(
            "seo_geo_and_agent_discoverability_audit",
            "agent_install_and_first_success_benchmark",
            "channel_roi_and_attribution_comparison",
            "distribution_bottleneck_experimentation",
        ),
        acceptance_criteria={
            "pass_requires_any": ["install_to_first_success", "distribution_efficiency"],
            "min_distinct_outcomes_for_pass": 2,
            "thresholds": {"channel_discovered": 1, "distribution_efficiency": 1, "install_to_first_success": 1},
            "rule": "Require verified install-to-first-success or distribution efficiency improvement alongside concrete channel discovery within 21 days.",
        },
    ),
}

SCENARIO_ORDER = tuple(SCENARIOS.keys())

_GOAL_KEYWORDS: Dict[str, Tuple[Tuple[str, int], ...]] = {
    "developer_growth": (
        ("github", 4), ("star", 4), ("stars", 4), ("fork", 4), ("pr", 3), ("open source", 5),
        ("open-source", 5), ("developer", 4), ("cli", 3), ("sdk", 3), ("first_success", 4),
        ("first success", 3), ("adoption", 3), ("开源", 5), ("开发者", 4), ("首用", 3), ("仓库", 3),
    ),
    "community_operations": (
        ("community", 5), ("discord", 4), ("issue", 4), ("issues", 4), ("triage", 4),
        ("support", 3), ("reply", 3), ("replies", 3), ("forum", 3), ("maintainer", 3),
        ("社区", 5), ("工单", 4), ("回复", 3), ("答疑", 4), ("维护", 3), ("社群", 4),
    ),
    "content_growth": (
        ("content", 5), ("article", 4), ("blog", 4), ("thread", 4), ("threads", 4),
        ("tweet", 3), ("editorial", 4), ("newsletter", 4), ("reach", 3), ("visit", 3),
        ("organic", 3), ("内容", 5), ("文章", 4), ("推文", 4), ("小红书", 4), ("公众号", 4), ("传播", 3),
    ),
    "b2b_sales_development": (
        ("b2b", 5), ("sales", 5), ("sdr", 5), ("meeting", 5), ("meetings", 5),
        ("pipeline", 5), ("enterprise", 4), ("lead", 4), ("leads", 4), ("deal", 4),
        ("outbound", 3), ("cold email", 4), ("opportunity", 4), ("销售", 5), ("商机", 5),
        ("线索", 4), ("到会", 5), ("会议", 4), ("企业客户", 5), ("获客", 3),
    ),
    "lifecycle_growth": (
        ("retention", 5), ("retain", 4), ("churn", 5), ("reactivation", 5), ("reactivate", 5),
        ("activation", 5), ("onboarding", 4), ("dormant", 4), ("cohort", 4), ("lifecycle", 5),
        ("留存", 5), ("流失", 5), ("召回", 5), ("激活", 5), ("复购", 4), ("沉默用户", 5), ("生命周期", 5),
    ),
    "distribution_intelligence": (
        ("seo", 5), ("geo", 5), ("distribution", 5), ("discoverability", 5), ("discovery", 4),
        ("agent install", 5), ("install_to_first_success", 5), ("channel audit", 4),
        ("efficiency", 3), ("directory", 3), ("mcp", 3), ("分发", 5), ("发现", 3), ("渠道效率", 5),
        ("安装", 3), ("收录", 4),
    ),
}

_PRODUCT_TYPE_HINTS: Dict[str, Dict[str, int]] = {
    "open_source": {"developer_growth": 5, "community_operations": 3, "distribution_intelligence": 2},
    "oss": {"developer_growth": 5, "community_operations": 3},
    "developer_tool": {"developer_growth": 5, "distribution_intelligence": 2, "community_operations": 2},
    "devtool": {"developer_growth": 5, "distribution_intelligence": 2},
    "cli": {"developer_growth": 5, "distribution_intelligence": 3},
    "sdk": {"developer_growth": 5, "community_operations": 2},
    "api": {"developer_growth": 4, "b2b_sales_development": 2},
    "b2b_saas": {"b2b_sales_development": 5, "lifecycle_growth": 3},
    "b2b": {"b2b_sales_development": 5, "lifecycle_growth": 2},
    "enterprise": {"b2b_sales_development": 5, "lifecycle_growth": 2},
    "saas": {"lifecycle_growth": 4, "b2b_sales_development": 3, "content_growth": 2},
    "community": {"community_operations": 5, "content_growth": 3},
    "content": {"content_growth": 5, "distribution_intelligence": 2},
    "media": {"content_growth": 5},
    "agent_tool": {"distribution_intelligence": 5, "developer_growth": 4},
    "agent": {"distribution_intelligence": 5, "developer_growth": 3},
    "mcp": {"distribution_intelligence": 5, "developer_growth": 4},
}


def list_scenarios() -> List[Dict[str, Any]]:
    return [SCENARIOS[sid].to_dict() for sid in SCENARIO_ORDER]


def get_scenario(scenario_id: str) -> ServiceScenario:
    key = str(scenario_id or "").strip().lower()
    if key not in SCENARIOS:
        raise ValueError(f"未知增长服务场景 {scenario_id!r}；可选：{', '.join(SCENARIO_ORDER)}")
    return SCENARIOS[key]


def evaluate_outcomes(scenario_id: str, observed_metrics: Dict[str, Any]) -> Dict[str, Any]:
    return get_scenario(scenario_id).evaluate_outcomes(observed_metrics)


def recommend_scenario(goal_text: str, product_type: Optional[str] = None) -> Dict[str, Any]:
    text = str(goal_text or "").strip()
    if not text and not str(product_type or "").strip():
        raise ValueError("goal_text 或 product_type 至少提供一个")
    low = text.lower()
    ptype = str(product_type or "").strip().lower().replace("-", "_").replace(" ", "_")

    scores: Dict[str, int] = {sid: 0 for sid in SCENARIO_ORDER}
    matched: Dict[str, List[str]] = {sid: [] for sid in SCENARIO_ORDER}

    for sid, pairs in _GOAL_KEYWORDS.items():
        for kw, weight in pairs:
            if kw in low:
                scores[sid] += weight
                matched[sid].append(kw)

    if ptype and ptype in _PRODUCT_TYPE_HINTS:
        for sid, bonus in _PRODUCT_TYPE_HINTS[ptype].items():
            scores[sid] += bonus
            matched[sid].append(f"product_type:{ptype}")

    order_rank = {sid: idx for idx, sid in enumerate(SCENARIO_ORDER)}
    ranked = sorted(SCENARIO_ORDER, key=lambda sid: (-scores[sid], order_rank[sid]))
    primary_id = ranked[0]
    secondary_ids = [sid for sid in ranked[1:] if scores[sid] > 0][:2]
    if not secondary_ids:
        fallback_pair = {
            "developer_growth": ["community_operations", "distribution_intelligence"],
            "community_operations": ["developer_growth", "lifecycle_growth"],
            "content_growth": ["distribution_intelligence", "developer_growth"],
            "b2b_sales_development": ["lifecycle_growth", "content_growth"],
            "lifecycle_growth": ["community_operations", "b2b_sales_development"],
            "distribution_intelligence": ["developer_growth", "content_growth"],
        }
        secondary_ids = fallback_pair[primary_id]

    primary = SCENARIOS[primary_id]
    signals_desc = ", ".join(matched[primary_id]) if matched[primary_id] else "default_fallback"
    return {
        "schema": RECOMMENDATION_SCHEMA,
        "goal_text": text,
        "product_type": ptype,
        "primary_scenario": primary.to_dict(),
        "secondary_scenarios": [SCENARIOS[sid].to_dict() for sid in secondary_ids],
        "scores": scores,
        "matched_signals": matched,
        "rationale": f"Selected {primary.scenario_id} ({primary.display_name}) based on signals: {signals_desc}.",
    }


def _parse_metrics_arg(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    text = str(raw or "").strip()
    if not text:
        raise ValueError("metrics 必填（JSON 字符串或文件路径）")
    if text.startswith("{"):
        return json.loads(text)
    path = Path(text)
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return json.loads(text)


def register_cli(sub) -> None:
    ssub = sub.add_parser("scenario", help="六类增长服务场景定义、推荐与结果验收").add_subparsers(dest="scenario_action", required=True)
    ssub.add_parser("list", help="列出全部六类增长服务场景")
    ssub.add_parser("show", help="查看单个增长服务场景定义").add_argument("scenario_id")
    rc = ssub.add_parser("recommend", help="按业务目标和产品类型推荐主/次增长场景")
    rc.add_argument("--goal", required=True)
    rc.add_argument("--product-type", default="")
    ev = ssub.add_parser("evaluate", help="按场景验收标准评估真实观察结果")
    ev.add_argument("scenario_id")
    ev.add_argument("--metrics", required=True, help="观察指标 JSON 字符串或文件路径")


def handle_cli(args, _data_dir=None) -> Dict[str, Any]:
    action = getattr(args, "scenario_action", "")
    if action == "list": return {"schema": SCHEMA, "count": len(SCENARIO_ORDER), "scenarios": list_scenarios()}
    if action == "show": return get_scenario(getattr(args, "scenario_id", "")).to_dict()
    if action == "recommend": return recommend_scenario(getattr(args, "goal", ""), product_type=getattr(args, "product_type", "") or None)
    if action == "evaluate": return evaluate_outcomes(getattr(args, "scenario_id", ""), _parse_metrics_arg(getattr(args, "metrics", "")))
    raise ValueError(f"未知 scenario 动作: {action}")
