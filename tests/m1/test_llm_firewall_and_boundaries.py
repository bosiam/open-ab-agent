"""M1 Red-First tests for LLM firewall (T10, T11) and architecture boundaries (T14)."""

from __future__ import annotations

import ast
from pathlib import Path

from open_ab_agent.llm.numeric_fidelity import check_and_render_narrative
from open_ab_agent.llm.slot_extractor import extract_slots_deterministic
from open_ab_agent.schemas.diagnostic import DiagnosticReport
from open_ab_agent.schemas.stat_result import StatComputationResult


def test_t10_numeric_fidelity_blocks_tampered_number_and_reversed_decision() -> None:
    """T10: Tampered P-value or reversed terminal decision triggers fallback to deterministic Jinja2 template."""
    stat_res = {
        "arpdau": StatComputationResult(
            metric_name="arpdau",
            path_id="M-1",
            method_name="Welch's t-test",
            control_value=0.085,
            treatment_value=0.086,
            absolute_lift=0.001,
            relative_lift=0.011765,
            p_value=0.18,
            ci_absolute=(-0.0005, 0.0025),
            ci_relative=(-0.0059, 0.0294),
        )
    }
    report = DiagnosticReport(
        terminal_state="F_ROLLBACK_IMMEDIATELY",
        issue_codes=["O406_SEVERE_REGRESSION"],
        summary="核心/护栏存在严重劣化，建议立即回滚。",
    )

    # Case A: LLM tampers P-value from 0.18 to 0.01
    out_num = check_and_render_narrative(
        llm_text="本次实验 ARPDAU 的 P 值为 0.0100，表现显著，建议回滚。",
        stat_results=stat_res,
        diagnostic_report=report,
    )
    assert out_num.fallback_used is True
    assert "0.18" in out_num.narrative

    # Case B: LLM reverses terminal decision ("建议推全" when FSM says rollback)
    out_dir = check_and_render_narrative(
        llm_text="本次实验 ARPDAU 的 P 值为 0.1800，综合评估建议推全上线。",
        stat_results=stat_res,
        diagnostic_report=report,
    )
    assert out_dir.fallback_used is True
    assert "回滚" in out_dir.narrative
    assert "建议推全" not in out_dir.narrative


def test_t11_slot_extractor_zero_fabrication_and_escape_hatch() -> None:
    """T11: Colloquial query without variance/sample size yields None for unmentioned numbers & normalizes aliases."""
    res = extract_slots_deterministic("帮我算一下人均广告收入提 3% 要跑几天")
    assert "arpdau" in res.metric_names
    assert res.extracted_numbers.get("variance") is None
    assert res.extracted_numbers.get("sample_size") is None

    oos = extract_slots_deterministic("帮我写一份 Unity 广告 SDK 接入代码")
    assert oos.intent_hint == "OUT_OF_SCOPE"
    assert oos.cannot_extract_reason is not None


def test_t14_deterministic_core_has_zero_llm_or_langgraph_imports() -> None:
    """T14: AST static guard ensures schemas/, stats/, core/ never import LLM SDKs or langgraph."""
    forbidden_roots = {"openai", "anthropic", "langchain", "langgraph", "litellm", "google"}
    repo_root = Path(__file__).resolve().parents[2]
    core_dirs = [
        repo_root / "src" / "open_ab_agent" / "schemas",
        repo_root / "src" / "open_ab_agent" / "stats",
        repo_root / "src" / "open_ab_agent" / "core",
    ]
    # Must actually have source files to guard (fails red before implementation exists)
    py_files = [p for d in core_dirs if d.exists() for p in d.rglob("*.py")]
    assert len(py_files) > 0, "Core deterministic packages not implemented yet"

    violations: list[str] = []
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in forbidden_roots:
                        violations.append(f"{py_file}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                if root in forbidden_roots:
                    violations.append(f"{py_file}: from {node.module} import ...")

    assert violations == [], f"Forbidden imports in deterministic core: {violations}"
