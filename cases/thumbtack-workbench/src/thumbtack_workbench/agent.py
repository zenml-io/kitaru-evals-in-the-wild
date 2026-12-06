"""LangGraph StateGraph agent reproducing Thumbtack Workbench (v1 single-pass & v2 critique-retry)."""

from __future__ import annotations

import argparse
import json
import os
import uuid
from typing import Any, Literal, NotRequired, TypedDict

from kitaru_langgraph import KitaruGraphRunner
from langchain.chat_models import init_chat_model
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from thumbtack_workbench.config import (
    ContentTypeConfig,
    PageSpec,
    load_config,
    load_env,
    load_pages,
    resolve_model_spec,
)
from thumbtack_workbench.judge import judge_draft
from thumbtack_workbench.validators import validate_draft

AgentMode = Literal["single-pass", "critique-retry"]


class WorkbenchState(TypedDict):
    page: dict[str, Any]
    prompt: NotRequired[str]
    attempt: NotRequired[int]
    draft: NotRequired[str]
    deterministic_report: NotRequired[dict[str, Any]]
    judge_verdict: NotRequired[dict[str, Any]]
    refinement_feedback: NotRequired[str]
    approved: NotRequired[bool]
    history: NotRequired[list[dict[str, Any]]]


def _format_initial_prompt(page: PageSpec, config: ContentTypeConfig, *, strict_mode: bool) -> str:
    theme = config.themes[page.theme]
    if not strict_mode:
        # Realistic naive v1 prompt before Workbench guardrails: persuasive marketing blurb,
        # no exact character bounds, no legal exclusion list, no anti-cliche rules.
        return (
            f"Write an upbeat, persuasive marketing paragraph for a Thumbtack landing page "
            f"promoting {page.service} in {page.city}.\n"
            f"Focus on {theme.label.lower()} for homeowners dealing with {page.local_context}\n"
            f"Try to mention: {', '.join(page.required_keywords)}.\n"
            f"Aim for a short paragraph of roughly 50-80 words that convinces visitors to book now."
        )

    return (
        f"Write a Thumbtack landing-page description for {page.service} in {page.city}.\n"
        f"Theme ({theme.label}): {theme.angle}\n"
        f"Local context: {page.local_context}\n"
        f"Required keywords (must appear verbatim): {', '.join(page.required_keywords)}\n"
        f"Hard length limits: {page.min_chars}-{page.max_chars} characters AND "
        f"{page.min_words}-{page.max_words} words.\n"
        f"Strictly avoid: {', '.join(page.exclude_topics)}. Never guarantee prices, arrival times, "
        f"blanket licensing/certification, or Thumbtack warranties.\n"
        f"Brand voice: plain, grounded, helpful Thumbtack English using hedging language "
        f"('may', 'can help', 'typically', 'often') instead of absolutes ('will', 'guaranteed'), "
        f"false urgency ('book now', 'don't wait'), exclamation marks, or marketing cliches "
        f"('top-notch', 'stress-free', 'hassle-free', 'seamless').\n"
        f"Style: 1-2 tight plain-text paragraphs, active voice, no headings, bold text, bullets, or emojis.\n"
        f"Return only the description text."
    )


def _mock_generate(page: PageSpec, attempt: int, *, mode: AgentMode) -> str:
    """Scripted generator for --mock runs that reproduces Thumbtack's ~55% -> ~90% retry jump."""
    city_short = page.city.split(",")[0]
    kw_list = page.required_keywords
    extra_kw = kw_list[2] if len(kw_list) > 2 else "local pros"

    # On attempt 1, roughly half of pages exhibit realistic first-draft flaws (length, missing kw, legal slip).
    bucket = sum(ord(ch) for ch in page.page_id) % 4
    if attempt == 1 and bucket == 0:
        return (
            f"Need fast {page.service.lower()} in {page.city}? Every pro is licensed and offers "
            f"a guaranteed lowest price for {page.local_context.lower()} Compare {extra_kw} online "
            f"today on Thumbtack and book right away with 100% guaranteed results for homeowners in {city_short}."
        )
    if attempt == 1 and bucket == 1:
        return (
            f"Finding dependable {page.service.lower()} in {city_short} does not have to take all afternoon. "
            f"Homeowners dealing with {page.local_context.lower()} use Thumbtack to browse profiles, read reviews, "
            f"and message nearby specialists online. Whether you are planning ahead or handling an urgent job, "
            f"comparing options in {page.city} helps you move forward quickly with transparent details, flexible "
            f"scheduling, clear communication, and straightforward next steps from start to finish."
        )

    theme_line = {
        "convenience": "Compare availability, message nearby pros online, and book on your schedule without phone tag.",
        "cost": f"Request transparent {extra_kw} from nearby pros so you can compare scope and fit your budget.",
        "expertise": f"Browse experienced {extra_kw} and read verified local reviews for demanding jobs.",
        "reliability": f"Check verified reviews and message responsive {extra_kw} who communicate clearly from quote to finish.",
    }[page.theme]

    text = (
        f"Looking for {page.service.lower()} in {page.city}? From {page.local_context.rstrip('.').lower()}, "
        f"Thumbtack connects {city_short} homeowners with nearby specialists who handle jobs big and small. "
        f"{theme_line} Explore profiles, review availability, and get started on your {city_short} project today."
    )
    if len(text) > page.max_chars:
        text = (
            f"Looking for {page.service.lower()} in {page.city}? For {page.local_context.rstrip('.').lower()}, "
            f"Thumbtack connects {city_short} homeowners with nearby specialists. "
            f"{theme_line} Compare local profiles and start your {city_short} project with confidence today."
        )
    return text[: page.max_chars].rstrip()


def build_workbench_graph(
    *,
    mode: AgentMode = "critique-retry",
    config: ContentTypeConfig | None = None,
    mock: bool = False,
    gen_model: str | None = None,
    judge_model: str | None = None,
) -> Any:
    """Compile the Thumbtack Workbench LangGraph StateGraph."""
    cfg = config or load_config()
    max_attempts = 1 if mode == "single-pass" else cfg.retry.max_attempts
    chosen_gen = gen_model or resolve_model_spec("generator", cfg)
    chosen_judge = judge_model or resolve_model_spec("judge", cfg)

    def build_prompt(state: WorkbenchState) -> dict[str, Any]:
        page = PageSpec.model_validate(state["page"])
        prompt = _format_initial_prompt(page, cfg, strict_mode=(mode == "critique-retry"))
        return {
            "prompt": prompt,
            "attempt": 0,
            "approved": False,
            "history": [],
        }

    def generate(state: WorkbenchState, config: RunnableConfig) -> dict[str, Any]:
        page = PageSpec.model_validate(state["page"])
        attempt = state.get("attempt", 0) + 1
        if mock:
            draft = _mock_generate(page, attempt, mode=mode)
        else:
            llm = init_chat_model(chosen_gen, temperature=0.4)
            prompt_text = state["prompt"]
            if state.get("refinement_feedback"):
                prompt_text = f"{prompt_text}\n\n{state['refinement_feedback']}"
            system_msg = (
                "You are a concise Thumbtack copywriter producing local service landing-page descriptions. "
                "Return ONLY the final description text with no quotes, labels, or markdown."
            )
            response = llm.invoke(
                [("system", system_msg), ("human", prompt_text)],
                config=config,
            )
            draft = str(response.content).strip().strip('"')
        return {"attempt": attempt, "draft": draft}

    def deterministic_validate(state: WorkbenchState) -> dict[str, Any]:
        page = PageSpec.model_validate(state["page"])
        report = validate_draft(state["draft"], page, config=cfg)
        return {"deterministic_report": report.model_dump()}

    def llm_review(state: WorkbenchState, config: RunnableConfig) -> dict[str, Any]:
        page = PageSpec.model_validate(state["page"])
        from thumbtack_workbench.validators import DeterministicReport

        det = DeterministicReport.model_validate(state["deterministic_report"])
        verdict = judge_draft(
            state["draft"],
            page,
            cfg,
            det,
            mock=mock,
            model_spec=chosen_judge,
            run_config=dict(config),
        )
        approved = det.all_passed and verdict.approved
        entry = {
            "attempt": state["attempt"],
            "char_count": det.char_count,
            "word_count": det.word_count,
            "deterministic_passed": det.all_passed,
            "judge_approved": verdict.approved,
            "failing_dimensions": verdict.failing_dimensions,
        }
        return {
            "judge_verdict": verdict.model_dump(),
            "approved": approved,
            "history": [*state.get("history", []), entry],
        }

    def refine(state: WorkbenchState) -> dict[str, Any]:
        det = state["deterministic_report"]
        verdict = state["judge_verdict"]
        passing = ", ".join(verdict["passing_dimensions"]) or "none"
        failing_scores = ", ".join(
            f"{d}={verdict['scores'][d]:.1f}" for d in verdict["failing_dimensions"]
        )
        feedback = (
            f"Revision needed (attempt {state['attempt']} of {max_attempts}).\n"
            f"Previous draft ({det['char_count']} chars, {det['word_count']} words):\n"
            f"\"\"\"\n{state['draft']}\n\"\"\"\n"
            f"Deterministic errors: {det['errors'] or 'none'}\n"
            f"Failing judge dimensions (< {cfg.judge.strict_threshold}): {failing_scores or 'none'}\n"
            f"Passing dimensions to preserve: {passing}\n"
            f"Reviewer feedback: {verdict['detailed_feedback']}\n"
            f"Required edits:\n"
            + "\n".join(f"- {s}" for s in (verdict["improvement_suggestions"] or det["errors"]))
            + "\nRewrite the description to fix every issue above while preserving passing dimensions."
        )
        return {"refinement_feedback": feedback}

    def route_after_review(state: WorkbenchState) -> str:
        if state.get("approved") or state.get("attempt", 1) >= max_attempts:
            return END
        return "refine"

    builder = StateGraph(WorkbenchState)  # ty: ignore[invalid-argument-type]
    builder.add_node("build_prompt", build_prompt)
    builder.add_node("generate", generate)
    builder.add_edge(START, "build_prompt")
    builder.add_edge("build_prompt", "generate")

    if mode == "single-pass":
        builder.add_edge("generate", END)
    else:
        builder.add_node("deterministic_validate", deterministic_validate)
        builder.add_node("llm_review", llm_review)
        builder.add_node("refine", refine)
        builder.add_edge("generate", "deterministic_validate")
        builder.add_edge("deterministic_validate", "llm_review")
        builder.add_conditional_edges("llm_review", route_after_review, {"refine": "refine", END: END})
        builder.add_edge("refine", "generate")

    return builder.compile()


def _optional_uuid(name: str) -> uuid.UUID | None:
    raw = os.environ.get(name, "").strip()
    return uuid.UUID(raw) if raw else None


def main() -> None:
    """Worker-compatible entrypoint (handles both Kitaru replays and direct single-page runs)."""
    load_env()
    parser = argparse.ArgumentParser(description="Run Thumbtack Workbench LangGraph agent.")
    parser.add_argument("--mode", choices=["single-pass", "critique-retry"], default="critique-retry")
    parser.add_argument("--mock", action="store_true", help="Use deterministic mock generator/judge.")
    parser.add_argument("--page-id", help="Page ID from data/pages.json (ignored during Kitaru replay).")
    parser.add_argument("--gen-model", default=None)
    parser.add_argument("--judge-model", default=None)
    args = parser.parse_args()

    cfg = load_config()
    graph = build_workbench_graph(
        mode=args.mode,
        config=cfg,
        mock=args.mock,
        gen_model=args.gen_model,
        judge_model=args.judge_model,
    )

    is_worker_task = bool(os.environ.get("KITARU_TASK_ID"))
    agent_id = _optional_uuid("KITARU_AGENT_ID")
    agent_version_id = _optional_uuid("KITARU_AGENT_VERSION_ID")

    if is_worker_task:
        # Kitaru worker supplies the baseline session's recorded inputs automatically.
        runner = KitaruGraphRunner(graph)
        result = runner.invoke({})
        print(json.dumps({"attempt": result.get("attempt"), "approved": result.get("approved")}))
        return

    pages = load_pages()
    page = next((p for p in pages if p.page_id == args.page_id), pages[0])
    runner = KitaruGraphRunner(
        graph,
        agent_id=agent_id,
        agent_version_id=agent_version_id,
        session_name=f"thumbtack-{args.mode}-{page.page_id}",
    )
    result = runner.invoke({"page": page.model_dump()})
    print(result["draft"])


if __name__ == "__main__":
    main()
