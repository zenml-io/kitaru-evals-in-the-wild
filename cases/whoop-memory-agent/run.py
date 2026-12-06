"""Batch CLI for running the WHOOP Memory Agent locally (--mock) or recorded to Kitaru."""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from pathlib import Path

from rich.console import Console
from rich.table import Table

from whoop_memory_agent.agent import MemoryRunOutcome, run_live_case, run_mock_case
from whoop_memory_agent.config import (
    AgentMode,
    EvalCase,
    load_config,
    load_dataset,
    load_env,
)

console = Console()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the WHOOP Memory Agent eval suite.")
    parser.add_argument(
        "--mode",
        choices=["v1-baseline", "v2-naive-tweak", "v3-calibrated"],
        default="v1-baseline",
    )
    parser.add_argument("--mock", action="store_true", help="Run key-free deterministic simulation.")
    parser.add_argument("--no-record", action="store_true", help="Run locally without recording to Kitaru.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of eval cases.")
    parser.add_argument("--agent-id", default=os.environ.get("KITARU_AGENT_ID"))
    parser.add_argument("--agent-version-id", default=os.environ.get("KITARU_AGENT_VERSION_ID"))
    parser.add_argument("--sessions-out", type=Path, default=None, help="Write recorded Kitaru session IDs.")
    return parser.parse_args()


def _print_summary(mode: AgentMode, mock: bool, pairs: list[tuple[EvalCase, MemoryRunOutcome]]) -> None:
    total = len(pairs)
    saved = sum(1 for _, o in pairs if o.did_save)
    aligned = sum(1 for c, o in pairs if o.did_save == c.should_save)
    starts = sum(1 for _, o in pairs if o.has_start_date)
    ends = sum(1 for _, o in pairs if o.has_end_date)

    table = Table(title=f"WHOOP Memory Agent ({mode}, {'mock' if mock else 'live'})")
    table.add_column("WHOOP Metric")
    table.add_column("Value", justify="right")
    table.add_row("Cases run", str(total))
    table.add_row("Memory Agent Saves Context ↓", f"{saved}/{total} ({saved / total:.1%})")
    table.add_row("Expected Save Alignment ↑", f"{aligned}/{total} ({aligned / total:.1%})")
    table.add_row("Nugget Includes Start Date ↑", f"{starts}/{total} ({starts / total:.1%})")
    table.add_row("Nugget Includes End Date ↑", f"{ends}/{total} ({ends / total:.1%})")
    console.print(table)


def main() -> int:
    load_env()
    args = _parse_args()
    cfg = load_config()
    dataset = load_dataset()
    cases = dataset.cases[: args.limit] if args.limit else dataset.cases

    record = not args.mock and not args.no_record
    agent_id = uuid.UUID(args.agent_id) if args.agent_id else None
    agent_version_id = uuid.UUID(args.agent_version_id) if args.agent_version_id else None
    if record and not (agent_id or agent_version_id):
        console.print("[red]Pass --agent-id or --agent-version-id (or --no-record / --mock).[/red]")
        return 2

    pairs: list[tuple[EvalCase, MemoryRunOutcome]] = []
    session_ids: list[str] = []

    for idx, case in enumerate(cases, 1):
        persona = dataset.personas[case.persona_id]
        if args.mock:
            outcome = run_mock_case(case, persona, args.mode)
        else:
            outcome = run_live_case(
                case,
                persona,
                mode=args.mode,
                config=cfg,
                agent_id=agent_id,
                agent_version_id=agent_version_id,
                record=record,
            )
        pairs.append((case, outcome))
        if outcome.session_id:
            session_ids.append(outcome.session_id)

        tag = "SAVE" if outcome.did_save else "SKIP"
        ok = "OK" if outcome.did_save == case.should_save else "MISS"
        dates = ""
        if outcome.saved_nuggets:
            first = outcome.saved_nuggets[0]
            dates = f" start={first.get('start_date')} end={first.get('end_date')}"
        console.print(
            f"[{idx:02d}/{len(cases)}] {case.case_id} ({case.category:<21}) "
            f"{tag} [{ok}]{dates}"
        )

    _print_summary(args.mode, args.mock, pairs)
    if args.sessions_out and session_ids:
        args.sessions_out.write_text("\n".join(session_ids) + "\n", encoding="utf-8")
        console.print(f"Wrote {len(session_ids)} session IDs to {args.sessions_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
