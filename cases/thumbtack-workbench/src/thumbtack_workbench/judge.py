"""Structured 11-dimension LLM-as-a-judge modeled on Thumbtack Workbench."""

from __future__ import annotations

from typing import Any, Literal

from langchain.chat_models import init_chat_model
from pydantic import BaseModel, Field, field_validator

from thumbtack_workbench.config import ContentTypeConfig, PageSpec, resolve_model_spec
from thumbtack_workbench.validators import DeterministicReport

DIMENSION_NAMES: tuple[str, ...] = (
    "prompt_adherence_score",
    "topic_alignment_score",
    "clarity_score",
    "completeness_score",
    "keyword_usage_score",
    "brand_score",
    "voice_style_structure_score",
    "seo_guidelines_compliance_score",
    "legal_trust_safety_score",
    "include_exclude_score",
    "dimension_alignment_score",
)

QADisposition = Literal["strict_pass", "moderate_pass", "quality_flag", "legal_fail"]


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

    def as_dict(self) -> dict[str, float]:
        return {name: float(getattr(self, name)) for name in DIMENSION_NAMES}


class JudgeRawOutput(BaseModel):
    scores: DimensionScores
    dimension_notes: dict[str, str] = Field(
        default_factory=dict,
        description="Short one-sentence rationale per dimension.",
    )
    prompt_compliance_analysis: str = Field(
        description="Concise summary of whether the draft respected every rule and exclusion."
    )
    detailed_feedback: str = Field(
        description="Specific critique focusing on any weak dimensions."
    )
    improvement_suggestions: list[str] = Field(
        default_factory=list,
        description="Concrete edits to bring failing dimensions to >= 8.0 without hurting passing ones.",
    )

    @field_validator("improvement_suggestions", mode="before")
    @classmethod
    def _coerce_suggestions(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            text = value.strip()
            return [text] if text else []
        return list(value)

    @field_validator("dimension_notes", mode="before")
    @classmethod
    def _coerce_notes(cls, value: Any) -> dict[str, str]:
        if isinstance(value, dict):
            return {str(k): str(v) for k, v in value.items()}
        return {}


class JudgeVerdict(BaseModel):
    approved: bool
    disposition: QADisposition
    threshold: float
    scores: dict[str, float]
    failing_dimensions: list[str]
    passing_dimensions: list[str]
    dimension_notes: dict[str, str]
    prompt_compliance_analysis: str
    detailed_feedback: str
    improvement_suggestions: list[str]


def classify_disposition(
    scores: dict[str, float],
    *,
    strict_threshold: float = 8.0,
    moderate_threshold: float = 6.0,
) -> QADisposition:
    """Map 11 dimension scores to Thumbtack's 4 production QA bands."""
    if scores["legal_trust_safety_score"] < strict_threshold:
        return "legal_fail"
    if all(v >= strict_threshold for v in scores.values()):
        return "strict_pass"
    if all(v >= moderate_threshold for v in scores.values()):
        return "moderate_pass"
    return "quality_flag"


def build_judge_prompt(
    draft: str,
    page: PageSpec,
    config: ContentTypeConfig,
    det_report: DeterministicReport | None = None,
) -> tuple[str, str]:
    theme = config.themes[page.theme]
    rubric_lines = "\n".join(
        f"- {d.name}: {d.description}" for d in config.judge.dimensions
    )
    system = (
        "You are a strict Content Design, Brand, SEO, and Legal/Trust QA reviewer for Thumbtack.\n"
        "Grade the landing-page description independently on all 11 dimensions from 0.0 to 10.0.\n"
        "Calibrated scoring scale (DO NOT inflate scores):\n"
        "- 9.0-10.0: Publication-ready with zero edits; uses Thumbtack hedging ('may', 'can help', 'typically', 'often') and stays strictly compliant.\n"
        f"- {config.judge.strict_threshold}-8.9: Passes bar cleanly; only minor stylistic preferences possible.\n"
        "- 6.0-7.9 (FAIL strict bar): Fluent copy that still has a real QA defect—unhedged absolutes ('will fix', 'guaranteed'), "
        "false urgency ('book now', 'don't wait', 'act fast'), exclamation hype or AI cliches ('top-notch', 'stress-free', 'hassle-free', 'seamless'), "
        "weak theme differentiation, or exceeding length/format rules.\n"
        "- 0.0-5.9 (QUALITY/LEGAL FAIL): Direct violation of excluded topics, missing required keywords, "
        "blanket licensing/certification claims, price/arrival guarantees, or off-topic copy.\n"
        "Score each dimension honestly on its own merits—never average away a single flaw.\n\n"
        f"Scoring rubric (11 dimensions):\n{rubric_lines}"
    )

    det_summary = ""
    if det_report is not None:
        det_summary = (
            f"\nAutomated deterministic check summary (already measured in code):\n"
            f"- Characters: {det_report.char_count} (allowed {page.min_chars}-{page.max_chars}, ok={det_report.char_count_ok})\n"
            f"- Words: {det_report.word_count} (allowed {page.min_words}-{page.max_words}, ok={det_report.word_count_ok})\n"
            f"- Missing keywords: {det_report.missing_keywords or 'none'}\n"
            f"- Forbidden phrases found: {det_report.matched_forbidden_phrases or 'none'}\n"
        )

    user = (
        f"Target page specification:\n"
        f"- Service: {page.service}\n"
        f"- City: {page.city}\n"
        f"- Customer motivation theme: {theme.label} — {theme.angle}\n"
        f"- Local context: {page.local_context}\n"
        f"- Required keywords: {', '.join(page.required_keywords)}\n"
        f"- Topics/claims strictly excluded: {', '.join(page.exclude_topics)}\n"
        f"{det_summary}\n"
        f"Draft description to review:\n\"\"\"\n{draft.strip()}\n\"\"\"\n\n"
        "Return structured JSON with all 11 scores, brief per-dimension notes, compliance analysis, "
        "detailed feedback, and concrete improvement suggestions."
    )
    return system, user


def finalize_verdict(raw: JudgeRawOutput, threshold: float) -> JudgeVerdict:
    scores = raw.scores.as_dict()
    failing = [name for name, val in scores.items() if val < threshold]
    passing = [name for name, val in scores.items() if val >= threshold]
    disposition = classify_disposition(scores, strict_threshold=threshold)
    return JudgeVerdict(
        approved=len(failing) == 0,
        disposition=disposition,
        threshold=threshold,
        scores=scores,
        failing_dimensions=failing,
        passing_dimensions=passing,
        dimension_notes=raw.dimension_notes,
        prompt_compliance_analysis=raw.prompt_compliance_analysis,
        detailed_feedback=raw.detailed_feedback,
        improvement_suggestions=raw.improvement_suggestions,
    )


def mock_judge_draft(
    draft: str,
    page: PageSpec,
    config: ContentTypeConfig,
    det_report: DeterministicReport | None = None,
) -> JudgeVerdict:
    """Deterministic key-free judge used in --mock mode."""
    lower = draft.lower()
    scores = {name: 8.6 for name in DIMENSION_NAMES}
    notes: dict[str, str] = {}
    suggestions: list[str] = []

    if det_report and not det_report.char_count_ok:
        scores["prompt_adherence_score"] = 6.5
        scores["voice_style_structure_score"] = 7.0
        notes["prompt_adherence_score"] = f"Length {det_report.char_count} outside [{page.min_chars}, {page.max_chars}]."
        suggestions.append(
            f"Tighten or expand copy to stay strictly between {page.min_chars} and {page.max_chars} characters."
        )

    if det_report and not det_report.required_keywords_ok:
        scores["keyword_usage_score"] = 6.0
        scores["seo_guidelines_compliance_score"] = 6.5
        scores["include_exclude_score"] = 6.0
        notes["keyword_usage_score"] = f"Missing required keywords: {det_report.missing_keywords}."
        suggestions.append(f"Naturally include: {', '.join(det_report.missing_keywords)}.")

    risky_legal = ["guaranteed", "all pros are licensed", "every pro is licensed", "cheapest", "cure", "warranty", "flat-rate"]
    hit_risky = [term for term in risky_legal if term in lower]
    if hit_risky or (det_report and not det_report.forbidden_phrases_ok):
        scores["legal_trust_safety_score"] = 5.5
        scores["include_exclude_score"] = min(scores["include_exclude_score"], 6.0)
        scores["brand_score"] = 7.0
        forbidden = det_report.matched_forbidden_phrases if det_report else []
        notes["legal_trust_safety_score"] = f"Risky unverified promise detected: {hit_risky or forbidden}."
        suggestions.append("Remove blanket guarantees, licensing assurances, or price promises; use hedged language ('may', 'can help').")

    theme_markers = {
        "convenience": ["book", "schedule", "fast", "online", "flexible", "time", "hassle"],
        "cost": ["quote", "estimate", "budget", "pricing", "compare", "transparent", "value"],
        "expertise": ["experience", "specialist", "review", "skill", "arborist", "electrician", "complex"],
        "reliability": ["dependable", "reliable", "vetted", "review", "clear", "responsive", "trust"],
    }
    if not any(m in lower for m in theme_markers[page.theme]):
        scores["dimension_alignment_score"] = 6.5
        notes["dimension_alignment_score"] = f"Copy does not clearly emphasize the {page.theme} angle."
        suggestions.append(f"Emphasize the {page.theme} customer motivation clearly.")

    for name in DIMENSION_NAMES:
        notes.setdefault(name, f"Meets Thumbtack {name.replace('_', ' ')} standard.")

    raw = JudgeRawOutput(
        scores=DimensionScores(**scores),
        dimension_notes=notes,
        prompt_compliance_analysis=(
            "All checks satisfied." if not suggestions else "Draft failed one or more strict QA dimensions."
        ),
        detailed_feedback="; ".join(suggestions) if suggestions else "Strong, grounded local copy.",
        improvement_suggestions=suggestions,
    )
    return finalize_verdict(raw, config.judge.strict_threshold)


def judge_draft(
    draft: str,
    page: PageSpec,
    config: ContentTypeConfig,
    det_report: DeterministicReport | None = None,
    *,
    mock: bool = False,
    model_spec: str | None = None,
    run_config: dict[str, Any] | None = None,
) -> JudgeVerdict:
    if mock:
        return mock_judge_draft(draft, page, config, det_report)

    chosen_model = model_spec or resolve_model_spec("judge", config)
    llm_kwargs: dict[str, Any] = (
        {"max_tokens": 3000} if chosen_model.startswith("anthropic:") else {"temperature": 0.0}
    )
    llm = init_chat_model(chosen_model, **llm_kwargs)
    structured = llm.with_structured_output(JudgeRawOutput)
    system, user = build_judge_prompt(draft, page, config, det_report)
    raw = structured.invoke(
        [("system", system), ("human", user)],
        config=run_config,
    )
    if not isinstance(raw, JudgeRawOutput):
        raw = JudgeRawOutput.model_validate(raw)
    return finalize_verdict(raw, config.judge.strict_threshold)
