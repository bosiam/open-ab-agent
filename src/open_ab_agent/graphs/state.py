"""LangGraph GraphState definition for M1 vertical slice."""

from __future__ import annotations

from typing import TypedDict

from open_ab_agent.schemas.context import ExperimentContext
from open_ab_agent.schemas.diagnostic import DiagnosticReport
from open_ab_agent.schemas.feedback import MissingDataFeedback
from open_ab_agent.schemas.stat_result import SRMResult, StatComputationResult


class GraphState(TypedDict, total=False):
    thread_id: str
    trace_id: str
    user_text: str
    standalone_query: str
    canonical_query: str
    clarify_turn: int
    blocked_node: str | None
    needs_rederive: bool
    context: ExperimentContext
    intent: str | None
    missing_feedback: MissingDataFeedback | None
    srm_result: SRMResult | None
    stat_results: dict[str, StatComputationResult]
    diagnostic_report: DiagnosticReport | None
    terminal_state: str | None
    final_narrative: str | None
    narrative_fallback_used: bool
    route_trace: list[str]
