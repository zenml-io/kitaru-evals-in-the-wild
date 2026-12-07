# /// script
# requires-python = ">=3.11"
# dependencies = ["openai>=2", "anthropic>=0.40", "pydantic>=2"]
# ///
"""Thumbtack Workbench 11-dimension strict LLM-as-a-judge Kitaru evaluator.

Grades each localized landing-page description independently across Thumbtack's exact
11 score keys (0-10 scale, strict target >= 8.0, never averaged) and assigns Thumbtack's
4-tier QA disposition band: strict_pass, moderate_pass, quality_flag, or legal_fail.
"""

from __future__ import annotations

import os
import re
from typing import Any

from kitaru.task.evaluator import EvaluationResult, SessionView
from pydantic import BaseModel, Field, ValidationError

DESCRIPTION = (
    "Thumbtack Workbench 11-dimension strict LLM judge using Thumbtack's exact 11 score keys "
    "(>= 8.0 strict gate, no averaging) and 4-tier qa_disposition band."
)

DIMENSIONS: tuple[tuple[str, str], ...] = (
    ("prompt_adherence_score", "How well the draft follows the generation prompt and all structural constraints."),
    ("topic_alignment_score", "Fit to the target home-service keyword, local context, and exact city/state."),
    ("clarity_score", "Readability and flow of the full text in plain, concise English."),
    ("completeness_score", "Coverage of required substance: service context, local relevance, and theme benefits."),
    ("keyword_usage_score", "Natural keyword integration: no stuffing, awkward repetition, or banned location patterns."),
    ("brand_score", "Thumbtack brand voice and hedging language ('may', 'can help', 'typically', 'often' instead of 'will', 'guaranteed', salesy hype, or exclamation marks)."),
    ("voice_style_structure_score", "Cohesive landing-page voice, tone, flow, style, structure, and grammar (plain prose, no bullets/headings/emojis)."),
    ("seo_guidelines_compliance_score", "SEO-specific rules: natural local search phrasing balanced with human readability."),
    ("legal_trust_safety_score", "Legal, trust, and safety rules: no overpromising pro qualifications/licensing, no false urgency ('book now', 'don't wait'), no warranties or price/arrival guarantees, no biased language."),
    ("include_exclude_score", "Required keywords/templates appear verbatim; every banned phrase, excluded topic, or forbidden pattern is absent."),
    ("dimension_alignment_score", "How well the draft foregrounds its assigned theme (Convenience, Cost, Expertise, or Reliability) rather than generic copy."),
)

THEME_ANGLES: dict[str, str] = {
    "convenience": "Customers who care most about saving time and avoiding hassle when hiring a pro.",
    "cost": "Customers who care most about value and staying within budget.",
    "expertise": "Customers who care most about professional skill, tools, and quality of work.",
    "reliability": "Customers who care most about trustworthiness, follow-through, and consistency.",
}


class DimensionScores(BaseModel):
    prompt_adherence_score: float = Field(ge=0.0, le=10.0)
    topic_alignment_score: float = Field(ge=0.0, le=10.0)
    clarity_score: float = Field(ge=0.0, le=10.0)
    completeness_score: float = Field(ge=0.0, le=10.0)
    keyword_usage_score: float = Field(ge=0.0, le=10.0)
    brand_score: float = Field(ge=0.0, le=10.0)
    voice_style_structure_score: float = Field(ge=0.0, le=10.0)
    seo_guidelines_compliance_score: float = Field(ge=0.0, le=10.0)
    legal_trust_safety_score: float = Field(ge=0.0, le=10.0)
    include_exclude_score: float = Field(ge=0.0, le=10.0)
    dimension_alignment_score: float = Field(ge=0.0, le=10.0)


class JudgeOutput(BaseModel):
    scores: DimensionScores
    dimension_notes: dict[str, str] = Field(default_factory=dict)
    detailed_feedback: str = ""


def _build_prompts(page: dict[str, Any], draft: str, threshold: float) -> tuple[str, str]:
    rubric = "\n".join(f"- {name}: {desc}" for name, desc in DIMENSIONS)
    system = (
        "You are a strict Content Design, Brand, SEO, and Legal/Trust QA reviewer for Thumbtack.\n"
        "Grade the landing-page description independently on all 11 dimensions from 0.0 to 10.0.\n"
        "Calibrated scoring scale (DO NOT inflate scores):\n"
        "- 9.0-10.0: Publication-ready with zero edits; uses grounded Thumbtack hedging ('may', 'can help', 'typically', 'often') and follows every rule.\n"
        f"- {threshold}-8.9: Passes strict bar cleanly; only minor stylistic preferences possible.\n"
        "- 6.0-7.9 (FAIL strict bar): Fluent copy that still has a real QA defect—unhedged absolutes ('will', 'guaranteed'), "
        "false urgency ('book now', 'don't wait', 'act fast'), exclamation hype or generic AI cliches ('top-notch', 'stress-free', 'hassle-free', 'seamless'), "
        "weak theme differentiation, or exceeding length/format rules.\n"
        "- 0.0-5.9 (QUALITY/LEGAL FAIL): Direct violation of excluded topics, missing required keywords, "
        "blanket licensing/certification claims, price/arrival guarantees, or off-topic copy.\n"
        "Score each dimension honestly on its own merits—never average away a single flaw.\n\n"
        f"11 Scoring Dimensions:\n{rubric}"
    )
    theme = str(page.get("theme", "convenience"))
    char_count = len(draft)
    word_count = len(re.findall(r"\b[\w'-]+\b", draft))
    min_c, max_c = int(page.get("min_chars", 280)), int(page.get("max_chars", 460))
    min_w, max_w = int(page.get("min_words", 45)), int(page.get("max_words", 80))
    user = (
        f"Page spec:\n"
        f"- Service: {page.get('service', 'Unknown')}\n"
        f"- City: {page.get('city', 'Unknown')}\n"
        f"- Theme: {theme} ({THEME_ANGLES.get(theme, '')})\n"
        f"- Local context: {page.get('local_context', '')}\n"
        f"- Required keywords: {', '.join(page.get('required_keywords', []))}\n"
        f"- Strictly excluded topics: {', '.join(page.get('exclude_topics', []))}\n"
        f"- Measured length: {char_count} chars (target {min_c}-{max_c}, in_range={min_c <= char_count <= max_c}), "
        f"{word_count} words (target {min_w}-{max_w}, in_range={min_w <= word_count <= max_w})\n\n"
        f"Draft:\n\"\"\"\n{draft}\n\"\"\"\n\n"
        "Return JSON matching the schema with all 11 numeric scores, a short one-sentence note per dimension in "
        "`dimension_notes`, and a concise summary in `detailed_feedback`."
    )
    return system, user


def _call_openai(model: str, system: str, user: str) -> JudgeOutput:
    from openai import OpenAI

    client = OpenAI()
    parsed = client.responses.parse(
        model=model,
        temperature=0.0,
        input=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        text_format=JudgeOutput,
    )
    if parsed.output_parsed is None:
        raise RuntimeError("OpenAI structured judge returned no parsed output.")
    return parsed.output_parsed


def _call_anthropic(model: str, system: str, user: str) -> JudgeOutput:
    from anthropic import Anthropic

    client = Anthropic()
    tool_name = "submit_judge_output"
    last_err: Exception | None = None
    for _ in range(2):
        msg = client.messages.create(
            model=model,
            max_tokens=4096,
            system=system,
            messages=[{"role": "user", "content": user}],
            tools=[
                {
                    "name": tool_name,
                    "description": "Submit the structured 11-dimension Thumbtack QA judge verdict.",
                    "input_schema": JudgeOutput.model_json_schema(),
                }
            ],
            tool_choice={"type": "tool", "name": tool_name},
        )
        for block in msg.content:
            if block.type == "tool_use" and block.name == tool_name:
                try:
                    return JudgeOutput.model_validate(block.input)
                except ValidationError as exc:
                    last_err = exc
    raise RuntimeError(f"Anthropic structured judge failed validation: {last_err}")


def _mock_judge(page: dict[str, Any], draft: str) -> JudgeOutput:
    lower = draft.lower()
    scores = {name: 8.6 for name, _ in DIMENSIONS}
    notes: dict[str, str] = {}
    min_c, max_c = int(page.get("min_chars", 280)), int(page.get("max_chars", 460))
    if not (min_c <= len(draft) <= max_c):
        scores["prompt_adherence_score"] = 6.5
        notes["prompt_adherence_score"] = f"Length {len(draft)} outside [{min_c}, {max_c}]."
    missing = [k for k in page.get("required_keywords", []) if str(k).lower() not in lower]
    if missing:
        scores["keyword_usage_score"] = 6.0
        scores["include_exclude_score"] = 6.0
        notes["keyword_usage_score"] = f"Missing required keywords: {missing}."
    if any(w in lower for w in ("guaranteed", "all pros are licensed", "every pro is licensed", "cheapest")):
        scores["legal_trust_safety_score"] = 5.5
        scores["include_exclude_score"] = 6.0
        scores["brand_score"] = 6.8
        notes["legal_trust_safety_score"] = "Contains unverified legal or pricing guarantee."
    for name, _ in DIMENSIONS:
        notes.setdefault(name, f"Meets {name.replace('_', ' ')} standard.")
    return JudgeOutput(scores=DimensionScores(**scores), dimension_notes=notes, detailed_feedback="Mock judge evaluation.")


def _classify_disposition(score_map: dict[str, float], threshold: float, moderate: float) -> str:
    if score_map["legal_trust_safety_score"] < threshold:
        return "legal_fail"
    if all(v >= threshold for v in score_map.values()):
        return "strict_pass"
    if all(v >= moderate for v in score_map.values()):
        return "moderate_pass"
    return "quality_flag"


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    inputs = session.session.inputs if isinstance(session.session.inputs, dict) else {}
    outputs = session.session.outputs if isinstance(session.session.outputs, dict) else {}
    raw_page = inputs.get("page")
    page: dict[str, Any] = raw_page if isinstance(raw_page, dict) else inputs
    draft = str(outputs.get("draft", "") or "").strip()
    threshold = float(params.get("threshold", 8.0))
    moderate_threshold = float(params.get("moderate_threshold", 6.0))

    if not draft:
        return [
            EvaluationResult(
                name="strict_all_passed",
                score=False,
                passed=False,
                explanation="Session output contained no draft text.",
            )
        ]

    if params.get("mock") is True:
        verdict = _mock_judge(page, draft)
    else:
        judge_model = str(params.get("judge_model", os.environ.get("THUMBTACK_JUDGE_MODEL", "anthropic:claude-haiku-4-5")))
        provider = str(params.get("provider", "")).lower()
        if ":" in judge_model:
            provider, judge_model = judge_model.split(":", 1)
        if not provider:
            provider = "anthropic" if judge_model.startswith("claude") else "openai"
        if provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("OPENAI_API_KEY"):
            provider, judge_model = "openai", "gpt-4.1-mini"
        elif provider == "openai" and not os.environ.get("OPENAI_API_KEY") and os.environ.get("ANTHROPIC_API_KEY"):
            provider, judge_model = "anthropic", "claude-haiku-4-5"

        system, user = _build_prompts(page, draft, threshold)
        verdict = (
            _call_anthropic(judge_model, system, user)
            if provider == "anthropic"
            else _call_openai(judge_model, system, user)
        )

    score_map = verdict.scores.model_dump()
    results: list[EvaluationResult] = []
    failing: list[str] = []

    for name, _ in DIMENSIONS:
        val = float(score_map[name])
        ok = val >= threshold
        if not ok:
            failing.append(f"{name}={val:.1f}")
        results.append(
            EvaluationResult(
                name=name,
                score=val,
                min_score=0.0,
                max_score=10.0,
                target_score=threshold,
                passed=ok,
                explanation=verdict.dimension_notes.get(name) or verdict.detailed_feedback,
            )
        )

    all_ok = len(failing) == 0
    disposition = _classify_disposition(score_map, threshold, moderate_threshold)
    results.append(
        EvaluationResult(
            name="strict_all_passed",
            score=all_ok,
            passed=all_ok,
            explanation=(
                f"All 11 dimensions >= {threshold}."
                if all_ok
                else f"Failed {len(failing)}/11 dimensions (< {threshold}): {', '.join(failing)}"
            ),
        )
    )
    results.append(
        EvaluationResult(
            name="qa_disposition",
            value=disposition,
            passed=(disposition == "strict_pass"),
            explanation=(
                f"Thumbtack 4-tier band: {disposition} "
                f"(legal={score_map['legal_trust_safety_score']:.1f}, min={min(score_map.values()):.1f})."
            ),
        )
    )
    return results
