"""Mandatory Data Gate feedback contracts."""

from __future__ import annotations

from pydantic import BaseModel, Field


class MissingFieldItem(BaseModel):
    field_path: str
    display_name: str
    reason: str
    how_to_provide: str


class MissingDataFeedback(BaseModel):
    blocked_module: str
    blocked_node: str
    clarify_turn: int
    missing_required: list[MissingFieldItem] = Field(default_factory=list)
    missing_optional: list[MissingFieldItem] = Field(default_factory=list)
    resume_token: str
