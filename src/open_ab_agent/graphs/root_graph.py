"""M1 LangGraph root orchestration: 7 nodes with standalone derive + interrupt/resume gate."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from open_ab_agent.core.diagnostics import run_minimal_diagnostics
from open_ab_agent.core.gates import apply_context_patch, evaluate_data_gate, normalize_and_derive
from open_ab_agent.graphs.state import GraphState
from open_ab_agent.llm.numeric_fidelity import check_and_render_narrative
from open_ab_agent.llm.slot_extractor import extract_slots_deterministic
from open_ab_agent.schemas.config import GlobalThresholds
from open_ab_agent.schemas.context import MetricType
from open_ab_agent.schemas.feedback import MissingDataFeedback
from open_ab_agent.schemas.stat_result import SRMResult, StatComputationResult
from open_ab_agent.stats import mean as mean_stats
from open_ab_agent.stats import proportion as prop_stats
from open_ab_agent.stats import ratio as ratio_stats
from open_ab_agent.stats import srm as srm_stats


def _pick_two_arms(cells: dict[str, Any], compare_arm: str | None = None) -> tuple[str, str]:
    keys = list(cells.keys())
    if "control" in cells:
        ctrl = "control"
        if compare_arm and compare_arm in cells and compare_arm != ctrl:
            return ctrl, compare_arm
        treat = next(k for k in keys if k != "control")
        return ctrl, treat
    if compare_arm and compare_arm in cells and compare_arm != keys[0]:
        return keys[0], compare_arm
    return keys[0], keys[1]


def build_m1_graph(
    checkpointer: Any = None,
    thresholds: GlobalThresholds | None = None,
    llm_narrator: Callable[[dict[str, StatComputationResult], Any], str] | None = None,
) -> Any:
    """Build and compile the deterministic M1 vertical slice StateGraph."""
    cfg = thresholds or GlobalThresholds()

    def session_check(state: GraphState) -> dict[str, Any]:
        trace = [*state.get("route_trace", []), "session_check"]
        if state.get("clarify_turn", 0) > cfg.max_clarify_turns:
            return {
                "terminal_state": "F_ABORT_INCOMPLETE_INPUT",
                "route_trace": trace,
            }
        return {"route_trace": trace}

    def route_after_session_check(state: GraphState) -> str:
        if state.get("terminal_state") == "F_ABORT_INCOMPLETE_INPUT":
            return END
        if state.get("blocked_node"):
            return "normalize_and_derive"
        return "entry_extract"

    def entry_extract(state: GraphState) -> dict[str, Any]:
        trace = [*state.get("route_trace", []), "entry_extract"]
        extracted = extract_slots_deterministic(state.get("user_text", ""))
        intent = extracted.intent_hint
        ctx = state["context"].model_copy(deep=True)
        if extracted.calc_scope is not None:
            ctx.stat_request.calc_scope = extracted.calc_scope
        if extracted.extracted_numbers.get("confidence_level") is not None:
            ctx.stat_request.confidence_level = float(
                extracted.extracted_numbers["confidence_level"]
            )
        # Keep design_spec.alpha strictly synchronized with stat_request.confidence_level
        ctx.design_spec.alpha = round(1.0 - ctx.stat_request.confidence_level, 12)
        return {
            "standalone_query": extracted.standalone_query,
            "canonical_query": extracted.canonical_query,
            "intent": intent,
            "context": ctx,
            "route_trace": trace,
        }

    def route_after_entry(state: GraphState) -> str:
        intent = state.get("intent")
        if intent in {"STAT_CALC", "DIAGNOSE"}:
            return "normalize_and_derive"
        return END

    def derive_node(state: GraphState) -> dict[str, Any]:
        trace = [*state.get("route_trace", []), "normalize_and_derive"]
        derived_ctx = normalize_and_derive(state["context"])
        return {
            "context": derived_ctx,
            "needs_rederive": False,
            "route_trace": trace,
        }

    def data_gate_node(state: GraphState) -> dict[str, Any]:
        trace = [*state.get("route_trace", []), "data_gate"]
        intent = state.get("intent") or "STAT_CALC"
        gate = evaluate_data_gate(state["context"], intent=intent, thresholds=cfg)

        if gate.math_invalid:
            return {
                "terminal_state": "F_CALC_INVALID",
                "missing_feedback": None,
                "needs_rederive": False,
                "route_trace": trace,
            }

        if gate.passed:
            return {
                "missing_feedback": None,
                "blocked_node": None,
                "needs_rederive": False,
                "route_trace": trace,
            }

        current_turn = state.get("clarify_turn", 0)
        if current_turn >= cfg.max_clarify_turns:
            return {
                "terminal_state": "F_ABORT_INCOMPLETE_INPUT",
                "blocked_node": None,
                "needs_rederive": False,
                "route_trace": trace,
            }

        feedback = MissingDataFeedback(
            blocked_module=intent,
            blocked_node="data_gate",
            clarify_turn=current_turn + 1,
            missing_required=gate.missing_required,
            missing_optional=gate.missing_optional,
            resume_token=f"{state.get('thread_id', 'default')}:turn-{current_turn + 1}",
        )
        resume_payload = interrupt(feedback.model_dump())
        patch_dict = resume_payload.get("patch", {}) if isinstance(resume_payload, dict) else {}
        patched_ctx = apply_context_patch(state["context"], patch_dict)
        return {
            "context": patched_ctx,
            "clarify_turn": current_turn + 1,
            "blocked_node": "data_gate",
            "missing_feedback": feedback,
            "needs_rederive": True,
            "route_trace": trace,
        }

    def route_after_gate(state: GraphState) -> str:
        if state.get("terminal_state") in {"F_CALC_INVALID", "F_ABORT_INCOMPLETE_INPUT"}:
            return END
        if state.get("needs_rederive"):
            return "normalize_and_derive"
        return "stat_compute"

    def stat_compute_node(state: GraphState) -> dict[str, Any]:
        trace = [*state.get("route_trace", []), "stat_compute"]
        ctx = state["context"].model_copy(deep=True)
        if not ctx.stat_request.calc_scope:
            ctx.stat_request.calc_scope = ["lift", "p_value", "ci"]
            if ctx.design_spec.expected_ratio:
                ctx.stat_request.calc_scope.append("srm")
            ctx.stat_request.default_scope_applied = True

        alpha = round(1.0 - ctx.stat_request.confidence_level, 12)
        ctx.design_spec.alpha = alpha
        alt = ctx.stat_request.alternative
        results: dict[str, StatComputationResult] = {}

        scope = list(ctx.stat_request.calc_scope)
        intent = state.get("intent") or "STAT_CALC"
        include_ci = (intent == "DIAGNOSE") or ("ci" in scope)

        for metric_name, mdata in ctx.runtime_data.metrics.items():
            ctrl_k, treat_k = _pick_two_arms(mdata.cells, compare_arm=ctx.design_spec.compare_arm)
            c_cell = mdata.cells[ctrl_k]
            t_cell = mdata.cells[treat_k]

            if mdata.metric_type == MetricType.PROPORTION:
                res = prop_stats.two_sample_proportion_test(
                    n_c=int(c_cell.n or 0),
                    x_c=int(c_cell.x or 0),
                    n_t=int(t_cell.n or 0),
                    x_t=int(t_cell.x or 0),
                    alpha=alpha,
                    alternative=alt,
                    metric_name=metric_name,
                )
            elif mdata.metric_type == MetricType.MEAN:
                res = mean_stats.welch_t_test(
                    n_c=int(c_cell.n or 0),
                    mean_c=float(c_cell.mean or 0.0),
                    var_c=float(c_cell.variance or 0.0),
                    n_t=int(t_cell.n or 0),
                    mean_t=float(t_cell.mean or 0.0),
                    var_t=float(t_cell.variance or 0.0),
                    alpha=alpha,
                    alternative=alt,
                    metric_name=metric_name,
                )
            elif mdata.metric_type == MetricType.RATIO:
                res = ratio_stats.delta_method_ratio_test(
                    n_c=int(c_cell.n or 0),
                    num_mean_c=float(c_cell.numerator_mean or 0.0),
                    num_var_c=float(c_cell.numerator_var or 0.0),
                    den_mean_c=float(c_cell.denominator_mean or 0.0),
                    den_var_c=float(c_cell.denominator_var or 0.0),
                    cov_c=float(c_cell.cov_xy or 0.0),
                    n_t=int(t_cell.n or 0),
                    num_mean_t=float(t_cell.numerator_mean or 0.0),
                    num_var_t=float(t_cell.numerator_var or 0.0),
                    den_mean_t=float(t_cell.denominator_mean or 0.0),
                    den_var_t=float(t_cell.denominator_var or 0.0),
                    cov_t=float(t_cell.cov_xy or 0.0),
                    alpha=alpha,
                    alternative=alt,
                    metric_name=metric_name,
                )
            else:
                continue

            res.requested_scope = scope
            if not include_ci:
                res.ci_absolute = None
                res.ci_relative = None

            # Propagate approximate derivation warning (P1-11)
            approx_prefix = f"runtime_data.metrics.{metric_name}.cells."
            if any(
                k.startswith(approx_prefix) and v == "DERIVED_APPROX"
                for k, v in ctx.field_provenance.items()
            ):
                res.warnings.append("转化数 x 由转化率 p 近似反推，可能存在舍入误差")

            results[metric_name] = res

        srm_res: SRMResult | None = None
        if (
            (intent == "DIAGNOSE" or "srm" in scope)
            and ctx.design_spec.expected_ratio
            and ctx.runtime_data.groups
        ):
            observed = {
                g: int(gs.sample_size)
                for g, gs in ctx.runtime_data.groups.items()
                if gs.sample_size is not None
            }
            if len(observed) >= 2:
                srm_res = srm_stats.srm_chi_square_test(
                    observed=observed,
                    expected_ratio=ctx.design_spec.expected_ratio,
                    srm_alpha=cfg.srm_alpha,
                )

        return {
            "context": ctx,
            "stat_results": results,
            "srm_result": srm_res,
            "route_trace": trace,
        }

    def route_after_stat(state: GraphState) -> str:
        if state.get("intent") == "DIAGNOSE":
            return "diagnose"
        return "narrate_and_verify"

    def diagnose_node(state: GraphState) -> dict[str, Any]:
        trace = [*state.get("route_trace", []), "diagnose"]
        report = run_minimal_diagnostics(
            ctx=state["context"],
            stat_results=state.get("stat_results", {}),
            srm_result=state.get("srm_result"),
            thresholds=cfg,
        )
        return {
            "diagnostic_report": report,
            "terminal_state": report.terminal_state,
            "route_trace": trace,
        }

    def narrate_and_verify_node(state: GraphState) -> dict[str, Any]:
        trace = [*state.get("route_trace", []), "narrate_and_verify"]
        stat_results = state.get("stat_results", {})
        diag_report = state.get("diagnostic_report")
        raw_llm_text = llm_narrator(stat_results, diag_report) if llm_narrator else None
        checked = check_and_render_narrative(
            llm_text=raw_llm_text,
            stat_results=stat_results,
            diagnostic_report=diag_report,
            tol=cfg.numeric_fidelity_tol,
            confidence_level=state["context"].stat_request.confidence_level,
        )
        terminal = state.get("terminal_state") or "F_STAT_RESULT"
        return {
            "terminal_state": terminal,
            "final_narrative": checked.narrative,
            "narrative_fallback_used": checked.fallback_used,
            "route_trace": trace,
        }

    builder: StateGraph[GraphState] = StateGraph(GraphState)
    builder.add_node("session_check", session_check)
    builder.add_node("entry_extract", entry_extract)
    builder.add_node("normalize_and_derive", derive_node)
    builder.add_node("data_gate", data_gate_node)
    builder.add_node("stat_compute", stat_compute_node)
    builder.add_node("diagnose", diagnose_node)
    builder.add_node("narrate_and_verify", narrate_and_verify_node)

    builder.add_edge(START, "session_check")
    builder.add_conditional_edges(
        "session_check",
        route_after_session_check,
        {
            "entry_extract": "entry_extract",
            "normalize_and_derive": "normalize_and_derive",
            END: END,
        },
    )
    builder.add_conditional_edges(
        "entry_extract",
        route_after_entry,
        {"normalize_and_derive": "normalize_and_derive", END: END},
    )
    builder.add_edge("normalize_and_derive", "data_gate")
    builder.add_conditional_edges(
        "data_gate",
        route_after_gate,
        {
            "normalize_and_derive": "normalize_and_derive",
            "stat_compute": "stat_compute",
            END: END,
        },
    )
    builder.add_conditional_edges(
        "stat_compute",
        route_after_stat,
        {"diagnose": "diagnose", "narrate_and_verify": "narrate_and_verify"},
    )
    builder.add_edge("diagnose", "narrate_and_verify")
    builder.add_edge("narrate_and_verify", END)

    return builder.compile(checkpointer=checkpointer)
