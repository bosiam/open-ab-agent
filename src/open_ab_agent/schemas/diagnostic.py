"""Structured diagnostic report and optional ActionProposal contracts."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ActionProposal(BaseModel):
    action_type: str
    experiment_id: str | None = None
    payload_diff: dict[str, object] = Field(default_factory=dict)
    risk_level: str = "HIGH"
    requires_human_confirm: bool = True
    idempotency_key: str
    rationale_summary: str


class DiagnosticReport(BaseModel):
    terminal_state: str
    issue_codes: list[str] = Field(default_factory=list)
    summary: str
    reliability: str = "VALID"
    action_proposal: ActionProposal | None = None
