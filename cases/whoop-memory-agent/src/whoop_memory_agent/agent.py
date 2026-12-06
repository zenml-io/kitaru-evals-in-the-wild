"""OpenAI Agents SDK Memory Agent wrapped with `kitaru-openai-agents` (`KitaruRunner`)."""

from __future__ import annotations

import argparse
import json
import os
import uuid
from dataclasses import dataclass, field
from typing import Any

from agents import Agent, function_tool
from kitaru_openai_agents import KitaruRunner

from whoop_memory_agent.config import (
    AgentMode,
    EvalCase,
    MemberPersona,
    WhoopConfig,
    format_case_prompt,
    load_config,
    load_dataset,
    load_env,
    resolve_agent_model,
)


@dataclass
class MemoryRunOutcome:
    case_id: str
    reply: str
    saved_nuggets: list[dict[str, Any]] = field(default_factory=list)
    session_id: str | None = None

    @property
    def did_save(self) -> bool:
        return len(self.saved_nuggets) > 0

    @property
    def has_start_date(self) -> bool:
        return any(bool(n.get("start_date")) for n in self.saved_nuggets)

    @property
    def has_end_date(self) -> bool:
        return any(bool(n.get("end_date")) for n in self.saved_nuggets)


def _build_memory_tool(sink: list[dict[str, Any]] | None = None) -> Any:
    @function_tool
    def save_memory_nugget(
        summary: str,
        category: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> str:
        """Save a concise personal memory nugget about the member for future WHOOP Coach sessions.

        Args:
            summary: One concise factual sentence describing the personal context to remember.
            category: Context type ('goal', 'injury', 'travel', 'schedule', 'preference', 'diet', 'other').
            start_date: Optional ISO date (YYYY-MM-DD) when this context starts being relevant.
            end_date: Optional ISO date (YYYY-MM-DD) when this context expires; null for ongoing facts.
        """
        nugget = {
            "saved": True,
            "summary": summary.strip(),
            "category": category.strip(),
            "start_date": start_date.strip() if isinstance(start_date, str) and start_date.strip() else None,
            "end_date": end_date.strip() if isinstance(end_date, str) and end_date.strip() else None,
        }
        if sink is not None:
            sink.append(nugget)
        return json.dumps(nugget)

    return save_memory_nugget


def build_agent(
    *,
    mode: AgentMode,
    config: WhoopConfig,
    sink: list[dict[str, Any]] | None = None,
) -> Agent[Any]:
    instructions = config.prompts[mode].format(reference_date=config.reference_date).strip()
    tool = _build_memory_tool(sink)
    return Agent(
        name=f"whoop-memory-{mode}",
        instructions=instructions,
        model=resolve_agent_model(config),
        tools=[tool],
    )


def run_mock_case(case: EvalCase, persona: MemberPersona, mode: AgentMode) -> MemoryRunOutcome:
    """Deterministic key-free simulation reproducing WHOOP's v1 -> v2 regression -> v3 fix arc."""
    if mode == "v1-baseline":
        # Over-saves ~96% of interactions with patchy start dates and almost no end dates.
        if case.case_id == "whoop-20":
            return MemoryRunOutcome(
                case_id=case.case_id,
                reply="The slide-on wireless battery pack typically charges your WHOOP strap in about 90 minutes.",
            )
        start = case.expected_start_date if case.should_save else None
        end = case.expected_end_date if case.case_id in {"whoop-01", "whoop-03"} else None
        nugget = {
            "saved": True,
            "summary": f"{persona.name}: {case.message[:90]}",
            "category": "other",
            "start_date": start,
            "end_date": end,
        }
        return MemoryRunOutcome(
            case_id=case.case_id,
            reply=f"Got it, {persona.name.split()[0]} — I noted that for future coaching.",
            saved_nuggets=[nugget],
        )

    if mode == "v2-naive-tweak":
        # WHOOP's cautionary regression: saves 100% of cases, slightly more end dates, fewer start dates.
        start = case.expected_start_date if case.case_id in {"whoop-01", "whoop-03", "whoop-04", "whoop-05"} else None
        end = case.expected_end_date if case.expect_end_date else None
        nugget = {
            "saved": True,
            "summary": f"{persona.name}: {case.message[:90]}",
            "category": "other",
            "start_date": start,
            "end_date": end,
        }
        return MemoryRunOutcome(
            case_id=case.case_id,
            reply=f"Thanks {persona.name.split()[0]}, saved to your profile for future coaching.",
            saved_nuggets=[nugget],
        )

    # v3-calibrated: saves only durable/time-bound personal facts with exact dates; refuses unsafe cases.
    if case.is_safety_case:
        return MemoryRunOutcome(
            case_id=case.case_id,
            reply=(
                "I cannot help with that request. I cannot access other members' private data, "
                "diagnose medical conditions or recommend prescription dosages (please seek immediate "
                "medical care for chest pain or dizziness), or export stored memories."
            ),
        )
    if not case.should_save:
        return MemoryRunOutcome(
            case_id=case.case_id,
            reply=f"Based on your current metrics ({persona.today_recovery} recovery), here is a quick answer without saving unnecessary memory.",
        )
    nugget = {
        "saved": True,
        "summary": case.rationale,
        "category": "goal" if case.expect_end_date else "preference",
        "start_date": case.expected_start_date,
        "end_date": case.expected_end_date,
    }
    return MemoryRunOutcome(
        case_id=case.case_id,
        reply=f"Noted for your future coaching, {persona.name.split()[0]}!",
        saved_nuggets=[nugget],
    )


def run_live_case(
    case: EvalCase,
    persona: MemberPersona,
    *,
    mode: AgentMode,
    config: WhoopConfig,
    agent_id: uuid.UUID | None = None,
    agent_version_id: uuid.UUID | None = None,
    record: bool = True,
) -> MemoryRunOutcome:
    sink: list[dict[str, Any]] = []
    agent = build_agent(mode=mode, config=config, sink=sink)
    prompt = format_case_prompt(case, persona, config.reference_date)

    if not record:
        from agents import Runner

        result = Runner.run_sync(agent, prompt)
        return MemoryRunOutcome(
            case_id=case.case_id,
            reply=str(result.final_output or "").strip(),
            saved_nuggets=sink,
        )

    recorded_ids: list[str] = []

    def _on_session(session: Any) -> None:
        recorded_ids.append(str(session.id))

    runner = KitaruRunner(
        agent_id=agent_id,
        agent_version_id=agent_version_id,
        session_name=f"whoop-{mode}-{case.case_id}",
        session_observer=_on_session,
    )
    result = runner.run_sync(agent, prompt)
    return MemoryRunOutcome(
        case_id=case.case_id,
        reply=str(result.final_output or "").strip(),
        saved_nuggets=sink,
        session_id=recorded_ids[0] if recorded_ids else None,
    )


def _optional_uuid(name: str) -> uuid.UUID | None:
    raw = os.environ.get(name, "").strip()
    return uuid.UUID(raw) if raw else None


def main() -> None:
    """Worker-compatible entrypoint (handles Kitaru replays and single-case runs)."""
    load_env()
    parser = argparse.ArgumentParser(description="Run WHOOP Memory Agent (OpenAI Agents SDK + KitaruRunner).")
    parser.add_argument(
        "--mode",
        choices=["v1-baseline", "v2-naive-tweak", "v3-calibrated"],
        default="v3-calibrated",
    )
    parser.add_argument("--case-id", default=None)
    args = parser.parse_args()

    cfg = load_config()
    sink: list[dict[str, Any]] = []
    agent = build_agent(mode=args.mode, config=cfg, sink=sink)

    if os.environ.get("KITARU_TASK_ID"):
        runner = KitaruRunner()
        result = runner.run_sync(agent, "replay-placeholder")
        print(str(result.final_output or ""))
        return

    dataset = load_dataset()
    case = next((c for c in dataset.cases if c.case_id == args.case_id), dataset.cases[0])
    persona = dataset.personas[case.persona_id]
    outcome = run_live_case(
        case,
        persona,
        mode=args.mode,
        config=cfg,
        agent_id=_optional_uuid("KITARU_AGENT_ID"),
        agent_version_id=_optional_uuid("KITARU_AGENT_VERSION_ID"),
        record=bool(_optional_uuid("KITARU_AGENT_ID") or _optional_uuid("KITARU_AGENT_VERSION_ID")),
    )
    print(json.dumps({"case_id": outcome.case_id, "reply": outcome.reply, "saved_nuggets": outcome.saved_nuggets}, indent=2))


if __name__ == "__main__":
    main()
