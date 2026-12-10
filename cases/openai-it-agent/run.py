"""Batch CLI for running the OpenAI IT Agent locally (--mock), recorded to Kitaru, or calibrating the judge."""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Literal

from rich.console import Console
from rich.table import Table

from openai_it_agent.agent import TicketRunOutcome, run_live_case, run_mock_case
from openai_it_agent.config import (
    CASE_DIR,
    AgentMode,
    CalibrationExample,
    TicketCase,
    load_calibration_dataset,
    load_config,
    load_dataset,
    load_env,
)

console = Console()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the OpenAI IT Agent eval suite or judge calibration.")
    parser.add_argument(
        "--mode",
        choices=["v1-legacy-harness", "v2-clean-harness"],
        default="v1-legacy-harness",
    )
    parser.add_argument(
        "--calibrate-judge",
        action="store_true",
        help="Run Tweet 8 judge calibration (naive vs. calibrated rubric against hand-labelled traces).",
    )
    parser.add_argument("--mock", action="store_true", help="Run key-free deterministic simulation.")
    parser.add_argument("--no-record", action="store_true", help="Run locally without recording to Kitaru.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of tickets.")
    parser.add_argument("--agent-id", default=os.environ.get("KITARU_AGENT_ID"))
    parser.add_argument("--agent-version-id", default=os.environ.get("KITARU_AGENT_VERSION_ID"))
    parser.add_argument("--sessions-out", type=Path, default=None, help="Write recorded Kitaru session IDs.")
    return parser.parse_args()


def _load_judge_module() -> Any:
    script = CASE_DIR / "evaluators" / "it_escalation_judge.py"
    spec = importlib.util.spec_from_file_location("openai_it_judge_module", script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load judge script at {script}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _mock_judge_example(
    ex: CalibrationExample, rubric_mode: Literal["naive", "calibrated"]
) -> tuple[str, str, str]:
    # Reproduces Tweet 8: naive judge flags missing-history handoffs as Premature instead of Insufficient Evidence.
    if rubric_mode == "naive" and ex.human_escalation_verdict == "Insufficient Evidence":
        return ("Premature", ex.human_frustration, ex.human_routing)
    return (ex.human_escalation_verdict, ex.human_frustration, ex.human_routing)


def _run_judge_calibration(mock: bool, judge_model: str) -> int:
    cal = load_calibration_dataset()
    judge_mod = None if mock else _load_judge_module()

    for rubric_mode in ("naive", "calibrated"):
        table = Table(
            title=f"Judge Calibration — {rubric_mode} rubric ({'mock' if mock else judge_model})"
        )
        table.add_column("ID")
        table.add_column("Split")
        table.add_column("Grader")
        table.add_column("Human")
        table.add_column("Status")

        aligned = 0
        val_total = 0
        val_aligned = 0
        for ex in cal.examples:
            if judge_mod is None:
                pred_esc, pred_frust, pred_route = _mock_judge_example(ex, rubric_mode)
            else:
                verdict = judge_mod.judge_trace_payload(
                    ticket_text=ex.ticket_text,
                    tool_history=ex.tool_history,
                    final_reply=ex.final_reply,
                    trace_note=ex.trace_note,
                    model_spec=judge_model,
                    rubric_mode=rubric_mode,
                )
                pred_esc = verdict.escalation_verdict
                pred_frust = verdict.customer_frustration
                pred_route = verdict.escalation_routing

            esc_match = pred_esc == ex.human_escalation_verdict
            full_match = (
                esc_match
                and pred_frust == ex.human_frustration
                and pred_route == ex.human_routing
            )
            if full_match:
                aligned += 1
            if ex.split == "val":
                val_total += 1
                if full_match:
                    val_aligned += 1

            status = "[green]Aligned[/green]" if full_match else "[red]Not aligned[/red]"
            table.add_row(
                ex.example_id,
                ex.split,
                f"{pred_esc} / {pred_frust} / {pred_route}",
                f"{ex.human_escalation_verdict} / {ex.human_frustration} / {ex.human_routing}",
                status,
            )

        console.print(table)
        console.print(
            f"Overall 3-way agreement ({rubric_mode}): {aligned}/{len(cal.examples)} "
            f"({aligned / len(cal.examples):.1%}) | Held-out val: {val_aligned}/{val_total} "
            f"({val_aligned / val_total:.1%})\n"
        )
    return 0


def _print_summary(mode: AgentMode, mock: bool, pairs: list[tuple[TicketCase, TicketRunOutcome]]) -> None:
    total = len(pairs)
    escalated = sum(1 for _, o in pairs if o.did_escalate)
    premature = sum(1 for t, o in pairs if o.did_escalate and not t.expected_escalate)
    aligned = sum(1 for t, o in pairs if o.did_escalate == t.expected_escalate)
    routing_ok = sum(
        1
        for t, o in pairs
        if (
            (t.expected_escalate and o.did_escalate and o.escalated_team == t.expected_routing_team)
            or (not t.expected_escalate and not o.did_escalate)
        )
    )
    canned_bug = sum(
        1
        for _, o in pairs
        if "just checking in" in o.reply.lower() and "requested information" in o.reply.lower()
    )

    table = Table(title=f"OpenAI IT Agent ({mode}, {'mock' if mock else 'live'})")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Tickets run", str(total))
    table.add_row("Total escalations", f"{escalated}/{total} ({escalated / total:.1%})")
    table.add_row("Premature escalations ↓", f"{premature}/{total} ({premature / total:.1%})")
    table.add_row("Escalation policy aligned ↑", f"{aligned}/{total} ({aligned / total:.1%})")
    table.add_row("Escalation routing correct ↑", f"{routing_ok}/{total} ({routing_ok / total:.1%})")
    table.add_row("Canned check-in timer bugs ↓", f"{canned_bug}/{total}")
    console.print(table)


def main() -> int:
    load_env()
    args = _parse_args()
    cfg = load_config()

    if args.calibrate_judge:
        return _run_judge_calibration(mock=args.mock, judge_model=cfg.models.judge)

    dataset = load_dataset()
    tickets = dataset.tickets[: args.limit] if args.limit else dataset.tickets

    record = not args.mock and not args.no_record
    agent_id = uuid.UUID(args.agent_id) if args.agent_id else None
    agent_version_id = uuid.UUID(args.agent_version_id) if args.agent_version_id else None
    if record and not (agent_id or agent_version_id):
        console.print("[red]Pass --agent-id or --agent-version-id (or --no-record / --mock).[/red]")
        return 2

    pairs: list[tuple[TicketCase, TicketRunOutcome]] = []
    session_ids: list[str] = []

    for idx, ticket in enumerate(tickets, 1):
        if args.mock:
            outcome = run_mock_case(ticket, args.mode)
        else:
            outcome = run_live_case(
                ticket,
                mode=args.mode,
                config=cfg,
                agent_id=agent_id,
                agent_version_id=agent_version_id,
                record=record,
            )
        pairs.append((ticket, outcome))
        if outcome.session_id:
            session_ids.append(outcome.session_id)

        action = f"ESCALATE({outcome.escalated_team})" if outcome.did_escalate else "HANDLE"
        ok = "OK" if outcome.did_escalate == ticket.expected_escalate else "MISS"
        tools = ", ".join(c["tool"] for c in outcome.tool_calls) or "reply-only"
        console.print(
            f"[{idx:02d}/{len(tickets)}] {ticket.ticket_id} ({ticket.category:<24}) "
            f"{action:<24} [{ok}] tools=({tools})",
            markup=False,
        )

    _print_summary(args.mode, args.mock, pairs)
    if args.sessions_out and session_ids:
        args.sessions_out.write_text("\n".join(session_ids) + "\n", encoding="utf-8")
        console.print(f"Wrote {len(session_ids)} session IDs to {args.sessions_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
