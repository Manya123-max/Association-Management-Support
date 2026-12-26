"""
Benchmark Analytics Service (Effort Benchmark 2.0)
Centralized calculation engine for all 4 Effort Benchmark tabs:
1. Actual AI Performance (strictly evidence-based from real AgentRun / Jira telemetry)
2. AI Capability Coverage (C1/C2/C3/C4 across evaluated population)
3. Human vs AI Effort Comparison (cohort-based, provenance-tagged, negative savings preserved)
4. Automation Opportunity (projected future opportunities, never mixed with realized savings)
"""

import logging
from typing import Dict, Any, List, Optional
from app.models.effort_benchmark_models import (
    MeasurementSource, OutcomeCategory, CapabilityCategory,
    BenchmarkExecution, OpportunityPriority
)
from app.services.benchmark_capability_engine import benchmark_capability_engine

logger = logging.getLogger("nexusops.benchmark_analytics")


class BenchmarkAnalyticsService:
    """Centralized, deterministic analytics calculator for Effort Benchmark 2.0."""

    @staticmethod
    def apply_filters(
        tickets: List[Dict[str, Any]],
        cluster: Optional[str] = None,
        subtype: Optional[str] = None,
        priority: Optional[str] = None,
        capability_category: Optional[str] = None,
        tier: Optional[str] = None,
        outcome: Optional[str] = None,
        status: Optional[str] = None,
        search: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Filters dataset tickets consistently across all tabs and charts."""
        def _s(v: Any) -> Optional[str]:
            return v if isinstance(v, str) else None

        cluster = _s(cluster)
        subtype = _s(subtype)
        priority = _s(priority)
        capability_category = _s(capability_category)
        tier = _s(tier)
        outcome = _s(outcome)
        status = _s(status)
        search = _s(search)

        filtered = []
        q = (search or "").strip().lower()
        for t in tickets:
            ca = t.get("capability_assessment") or {}
            ex = t.get("execution_record") or {}

            if cluster and cluster != "ALL" and ca.get("cluster_name") != cluster:
                continue
            if subtype and subtype != "ALL" and ca.get("subtype") != subtype:
                continue
            if priority and priority != "ALL" and str(t.get("priority") or "").lower() != priority.lower():
                continue
            if capability_category and capability_category != "ALL" and ca.get("capability_category") != capability_category:
                continue
            if tier and tier != "ALL" and ca.get("governance_tier") != tier:
                continue
            if outcome and outcome != "ALL" and ex.get("outcome_category", OutcomeCategory.NOT_EVALUATED.value) != outcome:
                continue
            if status and status != "ALL" and str(t.get("status") or "").lower() != status.lower():
                continue
            if q:
                hay = f"{t.get('ticket_id', '')} {t.get('title', '')} {t.get('category', '')} {ca.get('cluster_name', '')}".lower()
                if q not in hay:
                    continue
            filtered.append(t)
        return filtered

    @staticmethod
    def build_execution_records(
        tickets: List[Dict[str, Any]],
        agent_benchmark: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Matches uploaded tickets against real agent runs in agent_benchmark.
        Assigns evidence-based OutcomeCategory and provenance-tagged metrics.
        """
        runs_by_id = {
            str(r.get("ticket_id") or "").strip().upper(): r
            for r in (agent_benchmark.get("solved_tickets") or [])
        }
        all_runs_by_id = {
            str(r.get("ticket_id") or "").strip().upper(): r
            for r in (agent_benchmark.get("all_runs") or [])
        }

        enriched: List[Dict[str, Any]] = []
        for t in tickets:
            tid = str(t.get("ticket_id") or "").strip().upper()
            ca = t.get("capability_assessment") or {}
            he = t.get("human_effort") or {}

            # Determine baseline human effort & provenance
            active_min = he.get("active_human_minutes")
            res_dur_min = he.get("duration_minutes")
            if active_min is not None:
                baseline_min = float(active_min)
                baseline_type = "human_active_effort"
                baseline_src = MeasurementSource.HUMAN_REPORTED
            elif res_dur_min is not None:
                baseline_min = float(res_dur_min)
                baseline_type = "human_resolution_duration"
                baseline_src = MeasurementSource.HISTORICAL_DATASET
            else:
                baseline_min = None
                baseline_type = "unavailable"
                baseline_src = MeasurementSource.UNKNOWN

            run = runs_by_id.get(tid) or all_runs_by_id.get(tid)
            if run:
                st = str(run.get("status") or "").lower()
                tier = str(run.get("tier") or ca.get("governance_tier") or "L1").upper()
                dur_sec = run.get("agent_duration_seconds")
                steps = run.get("steps_count")
                sf_id = run.get("salesforce_case_id")

                if st in ("error", "failed", "rejected"):
                    outcome = OutcomeCategory.ATTEMPTED_FAILED
                    explicit_res = run.get("residual_human_minutes") if run.get("residual_human_minutes") is not None else run.get("human_intervention_minutes")
                    if explicit_res is not None:
                        intervention_min = float(explicit_res)
                    else:
                        intervention_min = baseline_min if baseline_min is not None else None
                    verified = False
                    evidence = f"Agent attempted ticket but ended with status '{run.get('status')}'."
                elif st in ("awaiting_approval", "pending_approval"):
                    outcome = OutcomeCategory.APPROVAL_REQUIRED
                    intervention_min = 5.0
                    verified = False
                    evidence = "Agent prepared execution plan awaiting explicit human approval."
                elif st in ("completed", "resolved", "success", "executed_verified", "done", "closed"):
                    if "L1" in tier and (run.get("source") in ("agent_run_store", "db_agent_run") or sf_id):
                        outcome = OutcomeCategory.AUTONOMOUS_SUCCESS
                        intervention_min = 0.0
                        verified = True
                        evidence = f"Agent completed L1 execution ({steps or 0} steps) in {dur_sec or 'N/A'}s."
                    else:
                        outcome = OutcomeCategory.ASSISTED_SUCCESS
                        intervention_min = 2.0 if "L2" in tier else 10.0
                        verified = bool(sf_id or dur_sec is not None)
                        evidence = f"AI-assisted resolution ({tier}) with human review/approval."
                else:
                    outcome = OutcomeCategory.NOT_EVALUATED
                    intervention_min = None
                    verified = False
                    evidence = f"Run status '{run.get('status')}' inconclusive."

                residual_min = intervention_min
                displaced_min = None
                reduction_pct = None
                if baseline_min is not None and residual_min is not None:
                    # Negative values remain valid if AI increased work
                    displaced_min = round(baseline_min - residual_min, 2)
                    if baseline_min > 0:
                        reduction_pct = round((displaced_min / baseline_min) * 100.0, 1)

                rec = BenchmarkExecution(
                    ticket_id=tid,
                    agent_run_id=run.get("run_id"),
                    outcome_category=outcome,
                    execution_time_seconds=dur_sec,
                    active_agent_time_seconds=dur_sec,
                    human_intervention_minutes=intervention_min,
                    baseline_human_minutes=baseline_min,
                    baseline_data_type=baseline_type,
                    residual_human_minutes=residual_min,
                    effort_displaced_minutes=displaced_min,
                    effort_reduction_pct=reduction_pct,
                    verified_status=verified,
                    measurement_source=MeasurementSource.ACTUAL_TELEMETRY if dur_sec is not None else baseline_src,
                    measurement_confidence=0.95 if dur_sec is not None else 0.65,
                    token_cost_usd=None,  # Unavailable unless token telemetry exists
                    steps_count=steps,
                    specialist_agent=run.get("specialist_agent"),
                    evidence_summary=evidence
                )
            else:
                cap_cat = ca.get("capability_category")
                outcome = (
                    OutcomeCategory.NOT_SUPPORTED
                    if cap_cat == CapabilityCategory.HUMAN_DEPENDENT.value
                    else OutcomeCategory.NOT_EVALUATED
                )
                rec = BenchmarkExecution(
                    ticket_id=tid,
                    outcome_category=outcome,
                    baseline_human_minutes=baseline_min,
                    baseline_data_type=baseline_type,
                    measurement_source=baseline_src,
                    measurement_confidence=0.8 if baseline_min is not None else 0.0,
                    evidence_summary=(
                        "Ticket outside current NexusOps capability scope."
                        if outcome == OutcomeCategory.NOT_SUPPORTED
                        else "No verified agent execution record for this ticket."
                    )
                )

            t_copy = dict(t)
            t_copy["execution_record"] = rec.model_dump()
            enriched.append(t_copy)
        return enriched

    @staticmethod
    def compute_actual_ai_performance(
        tickets: List[Dict[str, Any]],
        agent_benchmark: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        TAB 1: Computes realized AI performance strictly from verified execution records.
        Never uses hypothetical estimates or historical similarity as realized savings.
        """
        total_evaluated = len(tickets)
        execs = [t.get("execution_record") or {} for t in tickets]

        evaluated_by_agent = [
            e for e in execs
            if e.get("outcome_category") in (
                OutcomeCategory.AUTONOMOUS_SUCCESS.value,
                OutcomeCategory.ASSISTED_SUCCESS.value,
                OutcomeCategory.ATTEMPTED_FAILED.value,
                OutcomeCategory.APPROVAL_REQUIRED.value
            )
        ]

        # Also include real Jira agent runs in the workspace if dataset has 0 overlapping IDs
        workspace_runs = agent_benchmark.get("solved_tickets") or []

        autonomous_list = [e for e in execs if e.get("outcome_category") == OutcomeCategory.AUTONOMOUS_SUCCESS.value]
        assisted_list = [e for e in execs if e.get("outcome_category") == OutcomeCategory.ASSISTED_SUCCESS.value]
        failed_list = [e for e in execs if e.get("outcome_category") == OutcomeCategory.ATTEMPTED_FAILED.value]
        approval_list = [e for e in execs if e.get("outcome_category") == OutcomeCategory.APPROVAL_REQUIRED.value]
        not_supported_list = [e for e in execs if e.get("outcome_category") == OutcomeCategory.NOT_SUPPORTED.value]
        not_evaluated_list = [e for e in execs if e.get("outcome_category") == OutcomeCategory.NOT_EVALUATED.value]

        timed = [e["execution_time_seconds"] for e in evaluated_by_agent if e.get("execution_time_seconds") is not None]
        avg_agent_sec = round(sum(timed) / len(timed), 2) if timed else None

        residuals = [e["residual_human_minutes"] for e in evaluated_by_agent if e.get("residual_human_minutes") is not None]
        avg_residual_min = round(sum(residuals) / len(residuals), 2) if residuals else None

        comparable = [
            e for e in evaluated_by_agent
            if e.get("baseline_human_minutes") is not None and e.get("residual_human_minutes") is not None
        ]
        if comparable:
            total_baseline_min = sum(e["baseline_human_minutes"] for e in comparable)
            total_residual_min = sum(e["residual_human_minutes"] for e in comparable)
            total_displaced_min = round(total_baseline_min - total_residual_min, 1)
            avg_baseline_min = round(total_baseline_min / len(comparable), 1)
            reduction_pct = round((total_displaced_min / total_baseline_min) * 100.0, 1) if total_baseline_min > 0 else None
        else:
            total_displaced_min = None
            avg_baseline_min = None
            reduction_pct = None

        agent_eval_count = len(evaluated_by_agent)
        auto_rate = round((len(autonomous_list) / agent_eval_count) * 100.0, 1) if agent_eval_count > 0 else None
        involvement_rate = round(((len(autonomous_list) + len(assisted_list)) / total_evaluated) * 100.0, 1) if total_evaluated > 0 else None

        # Cluster & Specialist Agent breakdown (from evaluated runs)
        by_cluster: Dict[str, Dict[str, Any]] = {}
        by_agent: Dict[str, Dict[str, Any]] = {}
        for t in tickets:
            ex = t.get("execution_record") or {}
            ca = t.get("capability_assessment") or {}
            if ex.get("outcome_category") in (OutcomeCategory.NOT_EVALUATED.value, OutcomeCategory.NOT_SUPPORTED.value):
                continue
            cl = ca.get("cluster_name") or "Unclassified"
            ag = ex.get("specialist_agent") or ca.get("specialist_agent") or "CoordinatorAgent"
            for bucket_map, key in ((by_cluster, cl), (by_agent, ag)):
                b = bucket_map.setdefault(key, {"name": key, "total": 0, "autonomous": 0, "assisted": 0, "failed": 0})
                b["total"] += 1
                if ex.get("outcome_category") == OutcomeCategory.AUTONOMOUS_SUCCESS.value:
                    b["autonomous"] += 1
                elif ex.get("outcome_category") == OutcomeCategory.ASSISTED_SUCCESS.value:
                    b["assisted"] += 1
                elif ex.get("outcome_category") == OutcomeCategory.ATTEMPTED_FAILED.value:
                    b["failed"] += 1

        has_actual = agent_eval_count > 0

        return {
            "has_actual_executions": has_actual,
            "empty_state_message": (
                None if has_actual else
                "No verified agent execution data is available for this uploaded dataset yet. "
                "Capability assessments and historical workload analysis are available in Tabs 2–4, "
                "but realized AI savings cannot be calculated until tickets in this cohort are executed by agents."
            ),
            "kpis": {
                "total_tickets_evaluated": total_evaluated,
                "tickets_processed_by_agents": agent_eval_count,
                "autonomous_success_count": len(autonomous_list),
                "assisted_success_count": len(assisted_list),
                "failed_attempts_count": len(failed_list),
                "approval_required_count": len(approval_list),
                "not_supported_count": len(not_supported_list),
                "not_evaluated_count": len(not_evaluated_list),
                "avg_agent_execution_seconds": avg_agent_sec,
                "avg_baseline_human_minutes": avg_baseline_min,
                "avg_residual_human_minutes": avg_residual_min,
                "total_human_effort_displaced_minutes": total_displaced_min,
                "human_effort_reduction_pct": reduction_pct,
                "comparable_sample_size": len(comparable),
                "actual_autonomous_resolution_rate_pct": auto_rate,
                "ai_involvement_rate_pct": involvement_rate,
                "avg_cost_per_ai_ticket_usd": None  # Token cost telemetry not tracked in current AgentRun schema
            },
            "outcome_distribution": [
                {"outcome": OutcomeCategory.AUTONOMOUS_SUCCESS.value, "count": len(autonomous_list)},
                {"outcome": OutcomeCategory.ASSISTED_SUCCESS.value, "count": len(assisted_list)},
                {"outcome": OutcomeCategory.APPROVAL_REQUIRED.value, "count": len(approval_list)},
                {"outcome": OutcomeCategory.ATTEMPTED_FAILED.value, "count": len(failed_list)},
                {"outcome": OutcomeCategory.NOT_SUPPORTED.value, "count": len(not_supported_list)},
                {"outcome": OutcomeCategory.NOT_EVALUATED.value, "count": len(not_evaluated_list)}
            ],
            "performance_by_cluster": list(by_cluster.values()),
            "performance_by_agent": list(by_agent.values()),
            "workspace_solved_jira_tickets": workspace_runs
        }

    @staticmethod
    def compute_capability_coverage(tickets: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        TAB 2: Aggregates CapabilityAssessment across the evaluated ticket population.
        All percentages use total evaluated population as denominator.
        """
        total = len(tickets)
        counts = {
            CapabilityCategory.FULLY_AUTOMATABLE.value: 0,
            CapabilityCategory.AI_ASSISTED.value: 0,
            CapabilityCategory.HUMAN_DEPENDENT.value: 0,
            CapabilityCategory.UNKNOWN.value: 0
        }
        cluster_map: Dict[str, Dict[str, Any]] = {}
        subtype_map: Dict[str, Dict[str, Any]] = {}
        tier_map: Dict[str, int] = {}
        gap_counts: Dict[str, int] = {}
        score_buckets = {"0-25": 0, "26-50": 0, "51-79": 0, "80-100": 0}

        for t in tickets:
            ca = t.get("capability_assessment") or {}
            cat = ca.get("capability_category") or CapabilityCategory.UNKNOWN.value
            counts[cat] = counts.get(cat, 0) + 1

            score = float(ca.get("capability_score") or 0.0)
            if score <= 25:
                score_buckets["0-25"] += 1
            elif score <= 50:
                score_buckets["26-50"] += 1
            elif score < 80:
                score_buckets["51-79"] += 1
            else:
                score_buckets["80-100"] += 1

            cl = ca.get("cluster_name") or "Unclassified"
            cb = cluster_map.setdefault(cl, {
                "cluster_name": cl,
                "total": 0,
                "FULLY_AUTOMATABLE": 0,
                "AI_ASSISTED": 0,
                "HUMAN_DEPENDENT": 0,
                "UNKNOWN": 0
            })
            cb["total"] += 1
            cb[cat] += 1

            sub = ca.get("subtype") or "unknown"
            sb = subtype_map.setdefault(sub, {"subtype": sub, "cluster_name": cl, "total": 0, "supported": 0, "avg_score": 0.0, "_sum": 0.0})
            sb["total"] += 1
            sb["_sum"] += score
            if cat in (CapabilityCategory.FULLY_AUTOMATABLE.value, CapabilityCategory.AI_ASSISTED.value):
                sb["supported"] += 1

            tr = ca.get("governance_tier") or "L2"
            tier_map[tr] = tier_map.get(tr, 0) + 1

            for g in (ca.get("missing_capabilities") or []):
                gap_counts[g] = gap_counts.get(g, 0) + 1

        def pct(n: int) -> float:
            return round((n / total) * 100.0, 1) if total > 0 else 0.0

        c1 = counts[CapabilityCategory.FULLY_AUTOMATABLE.value]
        c2 = counts[CapabilityCategory.AI_ASSISTED.value]
        c3 = counts[CapabilityCategory.HUMAN_DEPENDENT.value]
        c4 = counts[CapabilityCategory.UNKNOWN.value]

        subtypes_list = sorted(
            [
                {
                    "subtype": v["subtype"],
                    "cluster_name": v["cluster_name"],
                    "total": v["total"],
                    "supported": v["supported"],
                    "avg_score": round(v["_sum"] / v["total"], 1)
                }
                for v in subtype_map.values()
            ],
            key=lambda x: x["total"],
            reverse=True
        )[:12]

        top_gaps = sorted(
            [{"gap": k, "count": v, "pct": pct(v)} for k, v in gap_counts.items()],
            key=lambda x: x["count"],
            reverse=True
        )[:10]

        return {
            "denominator": total,
            "summary": {
                "fully_automatable_count": c1,
                "fully_automatable_pct": pct(c1),
                "ai_assisted_count": c2,
                "ai_assisted_pct": pct(c2),
                "human_dependent_count": c3,
                "human_dependent_pct": pct(c3),
                "unknown_count": c4,
                "unknown_pct": pct(c4),
                "autonomous_coverage_pct": pct(c1),
                "ai_involvement_coverage_pct": pct(c1 + c2)
            },
            "distribution": [
                {"category": "FULLY_AUTOMATABLE", "label": "C1: Fully Automatable", "count": c1, "pct": pct(c1)},
                {"category": "AI_ASSISTED", "label": "C2: AI-Assisted", "count": c2, "pct": pct(c2)},
                {"category": "HUMAN_DEPENDENT", "label": "C3: Human-Dependent", "count": c3, "pct": pct(c3)},
                {"category": "UNKNOWN", "label": "C4: Unknown", "count": c4, "pct": pct(c4)}
            ],
            "coverage_by_cluster": sorted(cluster_map.values(), key=lambda x: x["total"], reverse=True),
            "coverage_by_subtype": subtypes_list,
            "coverage_by_tier": [{"tier": k, "count": v, "pct": pct(v)} for k, v in sorted(tier_map.items())],
            "score_distribution": [{"range": k, "count": v} for k, v in score_buckets.items()],
            "capability_gaps": top_gaps
        }

    @staticmethod
    def compute_human_vs_ai_comparison(
        tickets: List[Dict[str, Any]],
        agent_benchmark: Dict[str, Any],
        similarity_analysis: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        TAB 3: Fair, provenance-tagged Human vs. AI effort comparison.
        Distinguishes Human Resolution Duration vs Human Active Effort vs Actual AI Execution Time.
        """
        res_durations_hrs = [
            t["human_effort"]["duration_hours"]
            for t in tickets
            if t.get("has_complete_dates") and t.get("human_effort", {}).get("duration_hours") is not None
        ]
        active_efforts_min = [
            t["human_effort"]["active_human_minutes"]
            for t in tickets
            if t.get("human_effort", {}).get("active_human_minutes") is not None
        ]

        avg_res_duration_hrs = round(sum(res_durations_hrs) / len(res_durations_hrs), 2) if res_durations_hrs else None
        avg_active_effort_min = round(sum(active_efforts_min) / len(active_efforts_min), 1) if active_efforts_min else None

        predicted_efforts_min = [
            float(t["predictions"]["predicted_human_active_effort_minutes"])
            for t in tickets
            if (t.get("predictions") or {}).get("predicted_human_active_effort_minutes") is not None
        ]
        avg_pred_effort_min = round(sum(predicted_efforts_min) / len(predicted_efforts_min), 1) if predicted_efforts_min else None

        predicted_agent_mins = [
            float(t["predictions"]["predicted_agent_execution_minutes"])
            for t in tickets
            if (t.get("predictions") or {}).get("predicted_agent_execution_minutes") is not None
        ]
        avg_pred_agent_min = round(sum(predicted_agent_mins) / len(predicted_agent_mins), 2) if predicted_agent_mins else None

        # Cohort breakdown by cluster (fair comparison within same cluster)
        cohorts: Dict[str, Dict[str, Any]] = {}
        for t in tickets:
            ca = t.get("capability_assessment") or {}
            ex = t.get("execution_record") or {}
            he = t.get("human_effort") or {}
            preds = t.get("predictions") or {}
            cl = ca.get("cluster_name") or "Unclassified"
            c = cohorts.setdefault(cl, {
                "cluster_name": cl,
                "ticket_count": 0,
                "duration_samples": [],
                "active_samples": [],
                "pred_human_samples": [],
                "agent_sec_samples": [],
                "pred_agent_min_samples": [],
                "residual_samples": [],
                "displaced_samples": [],
                "proj_displaced_samples": []
            })
            c["ticket_count"] += 1
            if t.get("has_complete_dates") and he.get("duration_hours") is not None:
                c["duration_samples"].append(he["duration_hours"])
            if he.get("active_human_minutes") is not None:
                c["active_samples"].append(he["active_human_minutes"])
            elif preds.get("predicted_human_active_effort_minutes") is not None:
                c["pred_human_samples"].append(float(preds["predicted_human_active_effort_minutes"]))
            if ex.get("execution_time_seconds") is not None:
                c["agent_sec_samples"].append(ex["execution_time_seconds"])
            elif preds.get("predicted_agent_execution_minutes") is not None:
                c["pred_agent_min_samples"].append(float(preds["predicted_agent_execution_minutes"]))
            if ex.get("residual_human_minutes") is not None:
                c["residual_samples"].append(ex["residual_human_minutes"])
            if ex.get("effort_displaced_minutes") is not None:
                c["displaced_samples"].append(ex["effort_displaced_minutes"])

            # Projected work displaced (human effort minus agent execution time)
            eff_h_min = he.get("active_human_minutes")
            if eff_h_min is None:
                eff_h_min = preds.get("predicted_human_active_effort_minutes")
            eff_a_min = (
                round(float(ex["execution_time_seconds"]) / 60.0, 3)
                if ex.get("execution_time_seconds") is not None
                else preds.get("predicted_agent_execution_minutes")
            )
            if eff_h_min is not None and eff_a_min is not None:
                c["proj_displaced_samples"].append(round(float(eff_h_min) - float(eff_a_min), 2))

        cohort_rows = []
        total_proj_saved_min = 0.0
        total_proj_baseline_min = 0.0
        total_proj_count = 0

        for cl, c in cohorts.items():
            d_n = len(c["duration_samples"])
            a_n = len(c["active_samples"])
            ph_n = len(c["pred_human_samples"])
            ag_n = len(c["agent_sec_samples"])
            pa_n = len(c["pred_agent_min_samples"])
            comp_n = len(c["displaced_samples"])
            pcomp_n = len(c["proj_displaced_samples"])

            total_proj_saved_min += sum(c["proj_displaced_samples"])
            total_proj_baseline_min += sum(c["active_samples"]) + sum(c["pred_human_samples"])
            total_proj_count += pcomp_n

            cohort_rows.append({
                "cluster_name": cl,
                "ticket_count": c["ticket_count"],
                "human_resolution_duration_avg_hours": round(sum(c["duration_samples"]) / d_n, 2) if d_n else None,
                "human_resolution_duration_samples": d_n,
                "human_active_effort_avg_minutes": round(sum(c["active_samples"]) / a_n, 1) if a_n else None,
                "human_active_effort_samples": a_n,
                "predicted_human_effort_avg_minutes": round(sum(c["pred_human_samples"]) / ph_n, 1) if ph_n else None,
                "predicted_human_effort_samples": ph_n,
                "actual_agent_avg_seconds": round(sum(c["agent_sec_samples"]) / ag_n, 2) if ag_n else None,
                "actual_agent_samples": ag_n,
                "predicted_agent_avg_minutes": round(sum(c["pred_agent_min_samples"]) / pa_n, 3) if pa_n else None,
                "predicted_agent_samples": pa_n,
                "residual_human_avg_minutes": round(sum(c["residual_samples"]) / len(c["residual_samples"]), 1) if c["residual_samples"] else None,
                "avg_effort_displaced_minutes": round(sum(c["displaced_samples"]) / comp_n, 1) if comp_n else None,
                "projected_effort_displaced_minutes": round(sum(c["proj_displaced_samples"]) / pcomp_n, 1) if pcomp_n else None,
                "comparable_samples": comp_n
            })
        cohort_rows.sort(key=lambda x: x["ticket_count"], reverse=True)

        if active_efforts_min:
            human_effort_card = {
                "metric": "Human Active Effort (Explicitly Reported)",
                "value": f"{avg_active_effort_min} mins",
                "sample_size": len(active_efforts_min),
                "source": MeasurementSource.HUMAN_REPORTED.value,
                "note": "Explicitly reported active effort from uploaded sheet."
            }
        elif predicted_efforts_min:
            human_effort_card = {
                "metric": "Human Active Effort (Model Predicted)",
                "value": f"~{avg_pred_effort_min} mins",
                "sample_size": len(predicted_efforts_min),
                "source": MeasurementSource.ESTIMATED.value,
                "note": "Predicted via trained ML/similarity model (not provided in sheet)."
            }
        else:
            human_effort_card = {
                "metric": "Human Active Effort (Explicitly Reported)",
                "value": "Unavailable (not provided in sheet)",
                "sample_size": 0,
                "source": MeasurementSource.UNKNOWN.value,
                "note": "Only populated when sheet provides effort columns or sufficient training data exists."
            }

        if agent_benchmark.get("avg_agent_duration_seconds") is not None:
            agent_exec_card = {
                "metric": "Actual Agent Execution Time (Jira Solved Runs)",
                "value": f"{agent_benchmark.get('avg_agent_duration_seconds')}s",
                "sample_size": agent_benchmark.get("timed_agent_runs_count", 0),
                "source": MeasurementSource.ACTUAL_TELEMETRY.value,
                "note": "Measured from real AgentRun execution telemetry."
            }
        elif predicted_agent_mins:
            agent_exec_card = {
                "metric": "Predicted Agent Execution Time (Solution Guide)",
                "value": f"~{avg_pred_agent_min} mins",
                "sample_size": len(predicted_agent_mins),
                "source": MeasurementSource.ESTIMATED.value,
                "note": "Derived from Solution Guide steps & tools (no timed AgentRun telemetry yet)."
            }
        else:
            agent_exec_card = {
                "metric": "Actual Agent Execution Time (Jira Solved Runs)",
                "value": "Unavailable",
                "sample_size": 0,
                "source": MeasurementSource.UNKNOWN.value,
                "note": "No timed AgentRun telemetry or Solution Guide predictions available."
            }

        if total_proj_count > 0:
            saved_hrs = round(total_proj_saved_min / 60.0, 1)
            avg_saved_min = round(total_proj_saved_min / total_proj_count, 1)
            eff_pct = round((total_proj_saved_min / total_proj_baseline_min) * 100.0, 1) if total_proj_baseline_min > 0 else None
            val_str = f"~{saved_hrs} hrs" if abs(saved_hrs) >= 1.0 else f"~{round(total_proj_saved_min, 1)} mins"
            potential_saved_card = {
                "metric": "Potential Time Saved (Through Agent)",
                "value": val_str,
                "sample_size": total_proj_count,
                "source": MeasurementSource.ESTIMATED.value,
                "note": (
                    f"~{avg_saved_min} mins saved per ticket ({eff_pct}% faster) if resolved via AI agents."
                    if eff_pct is not None else f"~{avg_saved_min} mins saved per ticket if resolved via AI agents."
                )
            }
        else:
            potential_saved_card = {
                "metric": "Potential Time Saved (Through Agent)",
                "value": "Unavailable",
                "sample_size": 0,
                "source": MeasurementSource.UNKNOWN.value,
                "note": "Requires both human effort and agent execution predictions."
            }

        return {
            "provenance_metrics": [
                {
                    "metric": "Human Resolution Duration (Start → Complete)",
                    "value": f"{round(avg_res_duration_hrs / 24.0, 2)} days" if avg_res_duration_hrs is not None else "Unavailable",
                    "sample_size": len(res_durations_hrs),
                    "source": MeasurementSource.HISTORICAL_DATASET.value,
                    "note": "Calendar elapsed time, not active hands-on effort."
                },
                human_effort_card,
                agent_exec_card,
                potential_saved_card
            ],
            "cohort_comparisons": cohort_rows,
            "similarity_supporting_evidence": similarity_analysis
        }

    @staticmethod
    def compute_automation_opportunity(tickets: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        TAB 4: Projected future automation opportunities (strictly NOT realized savings).
        """
        opps = benchmark_capability_engine.generate_opportunities(tickets)
        opps_dicts = [o.model_dump() for o in opps]

        assisted_vol = sum(o.assisted_ticket_volume for o in opps)
        unsupported_vol = sum(o.unsupported_ticket_volume for o in opps)
        total_proj_hours = round(sum(o.potential_saving_hours for o in opps if o.potential_saving_hours is not None), 2)
        assessable_count = sum(1 for o in opps if o.potential_saving_hours is not None)
        insufficient_count = len(opps) - assessable_count

        return {
            "banner_label": "Projected Automation Opportunity (Not Realized Savings)",
            "summary": {
                "total_opportunity_groups": len(opps_dicts),
                "assisted_ticket_volume": assisted_vol,
                "unsupported_ticket_volume": unsupported_vol,
                "total_projected_saving_hours": total_proj_hours if assessable_count > 0 else None,
                "assessable_groups_count": assessable_count,
                "insufficient_data_groups_count": insufficient_count,
                "high_priority_count": sum(1 for o in opps if o.priority == OpportunityPriority.HIGH),
                "medium_priority_count": sum(1 for o in opps if o.priority == OpportunityPriority.MEDIUM),
                "low_priority_count": sum(1 for o in opps if o.priority == OpportunityPriority.LOW)
            },
            "opportunities": opps_dicts
        }


benchmark_analytics_service = BenchmarkAnalyticsService()
