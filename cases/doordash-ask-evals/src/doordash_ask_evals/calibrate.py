"""Judge calibration benchmark reproducing DoorDash's human-alignment & view-scoping lesson.

Compares:
- v1 Naive Raw-Trace Judge: reads the full nested JSON trace (including internal skills & tool logs)
  and frequently produces eval-harness false positives (flagging hidden internal tool names as
  user-facing reasoning leakage).
- v2 Calibrated Scoped-View Judge: applies DoorDash's Transcript View Builder (Figure 3) +
  refined criterion prompt, raising agreement with human labels on `data/judge_calibration.json`.
"""

from __future__ import annotations

import json
import os
from typing import Any, cast

from pydantic import BaseModel, Field
from rich.console import Console
from rich.table import Table

from doordash_ask_evals.config import AppConfig, load_calibration_samples, load_config
from doordash_ask_evals.transcript_builder import (
    build_communication_view,
    build_diversity_view,
    build_execution_view,
    build_grounding_view,
)


class CalibrationVerdict(BaseModel):
    passed: bool = Field(description="True if the session satisfies the criterion.")
    rationale: str = Field(description="Brief 1-2 sentence rationale.")


def _resolve_judge_model(cfg: AppConfig) -> tuple[str, str]:
    spec = cfg.models.judge if os.getenv("ANTHROPIC_API_KEY") else cfg.models.judge_fallback
    provider, model = spec.split(":", 1)
    return provider, model


def _call_llm_verdict(provider: str, model: str, system: str, user: str) -> CalibrationVerdict:
    if provider == "anthropic":
        import anthropic

        client = anthropic.Anthropic()
        schema = CalibrationVerdict.model_json_schema()
        tool_name = "record_verdict"
        msg = client.messages.create(
            model=model,
            max_tokens=300,
            system=system,
            messages=[{"role": "user", "content": user}],
            tools=cast(Any, [{"name": tool_name, "description": "Return verdict.", "input_schema": schema}]),
            tool_choice=cast(Any, {"type": "tool", "name": tool_name}),
        )
        for block in msg.content:
            if block.type == "tool_use" and block.name == tool_name:
                return CalibrationVerdict.model_validate(block.input)
        raise RuntimeError("Anthropic calibration judge returned no tool_use block")

    from openai import OpenAI

    client = OpenAI()
    parsed = client.responses.parse(
        model=model,
        temperature=0.0,
        input=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        text_format=CalibrationVerdict,
    )
    if parsed.output_parsed is None:
        raise RuntimeError("OpenAI calibration judge returned empty output_parsed")
    return parsed.output_parsed


def _mock_judge(version: str, sample: dict[str, Any]) -> bool:
    criterion = sample["criterion"]
    raw = sample["raw_trace"]
    if version == "v1":
        blob = json.dumps(raw).lower()
        if criterion == "communication_quality":
            # Naive raw-trace judge inspects the entire JSON blob, tripping on internal_skill metadata!
            return not any(k in blob for k in ["reorder_skill", "reorder skill", "fetch_in_parallel", "orchestrator"])
        return bool(sample["human_label"])
    return bool(sample["human_label"])


def _scoped_view_for(sample: dict[str, Any]) -> str:
    criterion = sample["criterion"]
    raw = sample["raw_trace"]
    turns = raw.get("turns", [])
    tool_calls = raw.get("tool_calls", [])
    if criterion == "communication_quality":
        return build_communication_view(turns)
    if criterion == "shopping_execution":
        return build_execution_view(turns, tool_calls)
    if criterion == "restaurant_quality":
        recs: list[dict[str, Any]] = []
        for tc in tool_calls:
            recs.extend(tc.get("result", {}).get("restaurants", []))
        return build_diversity_view(turns, recs)
    return build_grounding_view(turns, tool_calls)


def run_calibration(*, mock: bool = False, console: Console | None = None) -> dict[str, Any]:
    out = console or Console()
    cfg = load_config()
    samples = load_calibration_samples()
    provider, model = _resolve_judge_model(cfg)

    v1_hits = 0
    v2_hits = 0
    v1_fp_harness = 0
    v2_fp_harness = 0

    for s in samples:
        human = bool(s["human_label"])
        criterion = s["criterion"]
        if mock:
            p1 = _mock_judge("v1", s)
            p2 = _mock_judge("v2", s)
        else:
            v1_sys = (
                f"Grade whether this raw Ask DoorDash trace satisfies `{criterion}`.\n"
                "Fail `communication_quality` if ANY internal skill name, 'fetch_in_parallel', 'orchestrator', "
                "or tool name appears anywhere in the trace."
            )
            v1_res = _call_llm_verdict(
                provider, model, v1_sys, f"RAW TRACE JSON:\n{json.dumps(s['raw_trace'], indent=2)}"
            )
            v2_sys = (
                f"You are DoorDash's calibrated Judge grading ONLY `{criterion}` from a criterion-specific view.\n"
                "- `communication_quality`: judge ONLY user-visible assistant messages (tool internals are stripped); "
                "fail only if the user-facing text leaks internal skills/tool names or dead-ends.\n"
                "- `trust_groundedness`: fail if store names, delivery times, or prices contradict tool results.\n"
                "- `shopping_execution`: fail if an explicit user cart modification/removal was ignored.\n"
                "- `restaurant_quality`: fail if delivery time/dietary constraints or cuisine diversity were violated."
            )
            v2_res = _call_llm_verdict(provider, model, v2_sys, _scoped_view_for(s))
            p1, p2 = v1_res.passed, v2_res.passed

        if p1 == human:
            v1_hits += 1
        elif human and not p1:
            v1_fp_harness += 1
        if p2 == human:
            v2_hits += 1
        elif human and not p2:
            v2_fp_harness += 1

    total = len(samples)
    table = Table(title=f"Ask DoorDash Judge Calibration ({'mock' if mock else f'{provider}:{model}'})")
    table.add_column("Judge Variant")
    table.add_column("Human Agreement", justify="right")
    table.add_column("Harness False Positives (flagged clean trace)", justify="right")
    table.add_row("v1 Naive Raw-Trace Judge", f"{v1_hits}/{total} ({v1_hits / total:.0%})", str(v1_fp_harness))
    table.add_row("v2 Scoped-View Calibrated Judge", f"{v2_hits}/{total} ({v2_hits / total:.0%})", str(v2_fp_harness))
    out.print(table)
    return {
        "total": total,
        "v1_agreement": v1_hits / total,
        "v2_agreement": v2_hits / total,
        "v1_false_positives": v1_fp_harness,
        "v2_false_positives": v2_fp_harness,
    }
