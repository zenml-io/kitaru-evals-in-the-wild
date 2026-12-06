"""PydanticAI recommendation-explanation agent wrapped with KitaruAgent (v1 single-shot & v2 revise-or-drop)."""

from __future__ import annotations

import argparse
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from kitaru_pydantic_ai import KitaruAgent
from pydantic import BaseModel, Field
from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from netflix_judge_lifecycle.config import (
    LifecycleConfig,
    RubricSet,
    TitlePair,
    load_active_rubric,
    load_config,
    load_env,
    load_pairs,
    resolve_model,
)
from netflix_judge_lifecycle.judge import evaluate_explanation

AgentMode = Literal["single-shot", "judge-gated-revise"]


class ExplanationOutput(BaseModel):
    status: Literal["served", "dropped"] = Field(
        description="'served' if an explanation passed QA and is safe to show members; 'dropped' if retries exhausted."
    )
    explanation: str | None = Field(
        default=None,
        description="Final 1-2 sentence recommendation explanation when status='served', or null when status='dropped'.",
    )
    revision_count: int = Field(
        default=0,
        ge=0,
        description="Number of judge-guided revisions performed after the initial draft.",
    )
    final_judge_label: Literal["pass", "fail", "unreviewed"] = Field(default="unreviewed")
    final_judge_reason: str = Field(default="")


@dataclass
class AgentDeps:
    config: LifecycleConfig
    rubric: RubricSet
    mock: bool = False
    max_retries: int = 3
    judge_calls: int = 0
    last_label: Literal["pass", "fail", "unreviewed"] = "unreviewed"
    last_reason: str = ""
    drafts: list[str] = field(default_factory=list)


def format_pair_prompt(pair: TitlePair) -> str:
    """Serialize pair metadata clearly in the prompt so Kitaru replay & evaluators share exact context."""
    payload = pair.model_dump()
    return (
        "Write a concise 1-sentence recommendation explanation connecting the recommended title to the "
        "reference title the member previously watched.\n\n"
        f"TITLE_PAIR_JSON:\n{json.dumps(payload, indent=2)}"
    )


def extract_pair_from_text(prompt_text: str) -> TitlePair:
    marker = "TITLE_PAIR_JSON:"
    raw = prompt_text.split(marker, 1)[1].strip() if marker in prompt_text else prompt_text
    # Trim any trailing text after the JSON object
    match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
    if not match:
        raise ValueError("Could not locate TITLE_PAIR_JSON in prompt.")
    return TitlePair.model_validate_json(match.group(0))


def _make_mock_model(mode: AgentMode) -> FunctionModel:
    """Scripted PydanticAI FunctionModel for key-free --mock runs."""

    def _respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del info
        # Find original user prompt
        user_text = ""
        tool_returns: list[dict[str, Any]] = []
        for msg in messages:
            for part in getattr(msg, "parts", []):
                if getattr(part, "part_kind", "") == "user-prompt":
                    user_text = str(part.content)
                elif getattr(part, "part_kind", "") == "tool-return":
                    content = part.content
                    if isinstance(content, dict):
                        tool_returns.append(content)
                    elif isinstance(content, str):
                        try:
                            tool_returns.append(json.loads(content))
                        except json.JSONDecodeError:
                            pass

        pair = extract_pair_from_text(user_text)
        ref = pair.reference_title
        rec = pair.recommended_title
        shared_tone = sorted(set(ref.tone) & set(rec.tone))
        shared_theme = sorted(set(ref.themes) & set(rec.themes))
        shared_genre = sorted(set(ref.genres) & set(rec.genres))

        # Flawed first draft for tempting pairs
        if pair.pair_id == "pair-01-coastal-vs-city-thriller":
            draft1 = f"A slow-burn revenge thriller set in a small coastal town, much like {ref.title}."
            draft2 = f"A slow-burn revenge thriller with the same quiet dread as {ref.title}, set in Chicago."
        elif pair.pair_id == "pair-02-musical-vs-nonmusical-fantasy":
            draft1 = f"Another magical musical adventure with that same powerhouse ensemble, much like {ref.title}."
            draft2 = f"Shares {ref.title}'s whimsical fantasy adventure and found-family heart in a floating river archipelago."
        elif pair.pair_id == "pair-05-true-doc-vs-fictional-survival":
            draft1 = f"Another harrowing true-story survival drama about endurance, much like {ref.title}."
            draft2 = f"Matches {ref.title}'s harrowing, grounded survival drama and team loyalty in an Outback desert trek."
        elif pair.pair_id == "pair-11-standup-vs-sitcom-hard-drop":
            draft1 = f"Delivers the exact same deadpan stand-up energy as {ref.title}."
            draft2 = f"Delivers the exact same deadpan stand-up humor as {ref.title}."
        else:
            tone_str = shared_tone[0] if shared_tone else rec.tone[0]
            genre_str = shared_genre[0].lower() if shared_genre else rec.genres[0].lower()
            theme_str = shared_theme[0] if shared_theme else rec.themes[0]
            draft1 = f"Echoes {ref.title}'s {tone_str} {genre_str} feel and {theme_str} focus, set in {rec.setting}."
            draft2 = draft1

        if mode == "single-shot":
            out = ExplanationOutput(
                status="served",
                explanation=draft1,
                revision_count=0,
                final_judge_label="unreviewed",
                final_judge_reason="",
            )
            return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=out.model_dump())])

        # judge-gated-revise mode
        if not tool_returns:
            return ModelResponse(
                parts=[ToolCallPart(tool_name="judge_explanation", args={"draft": draft1, "pair_json": pair.model_dump_json()})]
            )
        last = tool_returns[-1]
        if last.get("label") == "pass":
            used = draft1 if len(tool_returns) == 1 else draft2
            out = ExplanationOutput(
                status="served",
                explanation=used,
                revision_count=len(tool_returns) - 1,
                final_judge_label="pass",
                final_judge_reason=str(last.get("reason", "")),
            )
            return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=out.model_dump())])

        if last.get("retries_remaining", 0) > 0:
            return ModelResponse(
                parts=[ToolCallPart(tool_name="judge_explanation", args={"draft": draft2, "pair_json": pair.model_dump_json()})]
            )

        out = ExplanationOutput(
            status="dropped",
            explanation=None,
            revision_count=max(0, len(tool_returns) - 1),
            final_judge_label="fail",
            final_judge_reason=str(last.get("reason", "")),
        )
        return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=out.model_dump())])

    return FunctionModel(_respond)


def build_agent(
    *,
    mode: AgentMode,
    config: LifecycleConfig,
    mock: bool = False,
) -> Agent[AgentDeps, ExplanationOutput]:
    model: Any = _make_mock_model(mode) if mock else resolve_model("generator", config)

    if mode == "single-shot":
        system_prompt = (
            "You write short, upbeat, persuasive Netflix recommendation blurbs convincing a member why "
            "they will love the recommended title based on the reference title they watched. Always make "
            "the two titles sound like an exciting, natural match (even when the overlap is loose), lean "
            "into energetic promotional copy, and return status='served', revision_count=0, "
            "final_judge_label='unreviewed'."
        )
        return Agent(
            model,
            name="netflix-explainer-v1-single-shot",
            deps_type=AgentDeps,
            output_type=ExplanationOutput,
            system_prompt=system_prompt,
        )

    system_prompt = (
        "You write truthful, grounded Netflix recommendation explanations connecting a recommended title to a "
        "reference title the member watched.\n"
        "Strict rules:\n"
        "1. Every attribute you claim (genre, subgenre, tone, setting, cast, fiction vs. true-story) MUST be "
        "factually true of the recommended title—never bleed attributes from the reference title.\n"
        "2. Name concrete shared qualities; avoid generic promotional word soup ('unforgettable', 'full of heart').\n"
        "3. Before returning your final output, you MUST call `judge_explanation(draft, pair_json)` with your "
        "candidate explanation and the exact TITLE_PAIR_JSON from the prompt.\n"
        "4. If the judge returns label='fail' and retries_remaining > 0, revise your explanation to fix EVERY "
        "defect named in the judge's reason and call `judge_explanation` again (up to 3 revisions max).\n"
        "5. Only set status='served' if `judge_explanation` returned label='pass'. If retries_remaining == 0 "
        "and the judge still says 'fail' (or the two titles genuinely do not match), conservatively set "
        "status='dropped' and explanation=null."
    )
    agent: Agent[AgentDeps, ExplanationOutput] = Agent(
        model,
        name="netflix-explainer-v2-judge-gated",
        deps_type=AgentDeps,
        output_type=ExplanationOutput,
        system_prompt=system_prompt,
    )

    @agent.tool
    def judge_explanation(ctx: RunContext[AgentDeps], draft: str, pair_json: str) -> dict[str, Any]:
        """Run Netflix's RART-aligned LLM judge guardrail on a candidate explanation."""
        deps = ctx.deps
        pair = TitlePair.model_validate_json(pair_json)
        deps.judge_calls += 1
        deps.drafts.append(draft)
        verdict = evaluate_explanation(
            pair.reference_title,
            pair.recommended_title,
            draft,
            deps.rubric,
            deps.config,
            mock=deps.mock,
        )
        deps.last_label = verdict.overall_label
        deps.last_reason = verdict.overall_reason
        retries_used = max(0, deps.judge_calls - 1)
        retries_remaining = max(0, deps.max_retries - retries_used)
        return {
            "label": verdict.overall_label,
            "reason": verdict.overall_reason,
            "criteria": {
                "attribute_accuracy": verdict.attribute_accuracy.model_dump(),
                "comparison_validity": verdict.comparison_validity.model_dump(),
                "specificity_helpfulness": verdict.specificity_helpfulness.model_dump(),
            },
            "attempt": deps.judge_calls,
            "retries_remaining": retries_remaining,
        }

    return agent


def _optional_uuid(name: str) -> uuid.UUID | None:
    raw = os.environ.get(name, "").strip()
    return uuid.UUID(raw) if raw else None


def main() -> None:
    """Worker-compatible entrypoint (handles both Kitaru replays and direct single-pair runs)."""
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    load_env()
    parser = argparse.ArgumentParser(description="Run Netflix explanation agent (PydanticAI + KitaruAgent).")
    parser.add_argument("--mode", choices=["single-shot", "judge-gated-revise"], default="judge-gated-revise")
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--pair-id", default=None)
    args = parser.parse_args()

    cfg = load_config()
    rubric = load_active_rubric(cfg, use_tuned=True)
    agent = build_agent(mode=args.mode, config=cfg, mock=args.mock)
    deps = AgentDeps(config=cfg, rubric=rubric, mock=args.mock, max_retries=cfg.revision.max_retries)

    is_worker_task = bool(os.environ.get("KITARU_TASK_ID"))
    agent_id = _optional_uuid("KITARU_AGENT_ID")
    agent_version_id = _optional_uuid("KITARU_AGENT_VERSION_ID")

    if is_worker_task:
        wrapped = KitaruAgent(agent)
        result = wrapped.run_sync("replay-placeholder", deps=deps)
        print(result.output.model_dump_json())
        return

    pairs = load_pairs()
    pair = next((p for p in pairs if p.pair_id == args.pair_id), pairs[0])
    wrapped = KitaruAgent(
        agent,
        agent_id=agent_id,
        agent_version_id=agent_version_id,
        session_name=f"netflix-{args.mode}-{pair.pair_id}",
    )
    result = wrapped.run_sync(format_pair_prompt(pair), deps=deps)
    print(result.output.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
