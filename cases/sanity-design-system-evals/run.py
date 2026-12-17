"""Batch CLI for running Sanity UI design-system evals locally (--mock) or recorded to Kitaru."""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from pathlib import Path

from rich.console import Console
from rich.table import Table

from sanity_design_system_evals.agent import TaskRunOutcome, run_task_case
from sanity_design_system_evals.config import (
    AgentMode,
    UITask,
    load_config,
    load_dataset,
    load_env,
)

console = Console()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the Sanity UI design-system coding-agent eval suite.")
    parser.add_argument(
        "--mode",
        choices=["v1-prose-docs", "v2-json-docs", "v3-docs-chunks-lint"],
        default="v1-prose-docs",
    )
    parser.add_argument("--mock", action="store_true", help="Run key-free deterministic simulation.")
    parser.add_argument("--no-record", action="store_true", help="Run locally without recording to Kitaru.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of UI tasks.")
    parser.add_argument("--agent-id", default=os.environ.get("KITARU_AGENT_ID"))
    parser.add_argument("--agent-version-id", default=os.environ.get("KITARU_AGENT_VERSION_ID"))
    parser.add_argument("--sessions-out", type=Path, default=None, help="Write recorded Kitaru session IDs.")
    return parser.parse_args()


def _print_summary(mode: AgentMode, mock: bool, pairs: list[tuple[UITask, TaskRunOutcome]]) -> None:
    total = len(pairs)
    builds = sum(1 for _, o in pairs if o.lint_report["build_passed"])
    a11y_ok = sum(1 for _, o in pairs if len(o.lint_report["a11y_violations"]) == 0)
    mean_a11y = sum(len(o.lint_report["a11y_violations"]) for _, o in pairs) / total
    mean_styles = sum(o.lint_report["inline_style_count"] for _, o in pairs) / total
    responsive = sum(1 for _, o in pairs if o.lint_report["is_responsive"])
    no_leaks = sum(1 for _, o in pairs if len(o.lint_report["placeholder_leaks"]) == 0)

    table = Table(title=f"Sanity Design-System Evals ({mode}, {'mock' if mock else 'live'})")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("UI tasks run", str(total))
    table.add_row("Successful builds ↑", f"{builds}/{total} ({builds / total:.1%})")
    table.add_row("A11y clean ↑ (mean violations ↓)", f"{a11y_ok}/{total} ({mean_a11y:.2f}/task)")
    table.add_row("Mean inline styles ↓", f"{mean_styles:.2f}/task")
    table.add_row("Responsive builds ↑", f"{responsive}/{total} ({responsive / total:.1%})")
    table.add_row("Placeholders replaced ↑", f"{no_leaks}/{total} ({no_leaks / total:.1%})")
    console.print(table)


def main() -> int:
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    load_env()
    args = _parse_args()
    cfg = load_config()
    dataset = load_dataset()
    tasks = dataset.tasks[: args.limit] if args.limit else dataset.tasks

    record = not args.mock and not args.no_record
    agent_id = uuid.UUID(args.agent_id) if args.agent_id else None
    agent_version_id = uuid.UUID(args.agent_version_id) if args.agent_version_id else None
    if record and not (agent_id or agent_version_id):
        console.print("[red]Pass --agent-id or --agent-version-id (or --no-record / --mock).[/red]")
        return 2

    pairs: list[tuple[UITask, TaskRunOutcome]] = []
    session_ids: list[str] = []

    for idx, task in enumerate(tasks, 1):
        outcome = run_task_case(
            task,
            mode=args.mode,
            config=cfg,
            mock=args.mock,
            record=record,
            agent_id=agent_id,
            agent_version_id=agent_version_id,
        )
        pairs.append((task, outcome))
        if outcome.session_id:
            session_ids.append(outcome.session_id)

        rep = outcome.lint_report
        b_tag = "BUILD:OK" if rep["build_passed"] else f"BUILD:FAIL({len(rep['build_errors'])})"
        a_tag = f"a11y={len(rep['a11y_violations'])}"
        s_tag = f"styles={rep['inline_style_count']}"
        r_tag = "resp=Y" if rep["is_responsive"] else "resp=N"
        console.print(
            f"[{idx:02d}/{len(tasks)}] {task.task_id} ({task.category:<20}) {b_tag:<14} {a_tag} {s_tag} {r_tag}",
            markup=False,
        )

    _print_summary(args.mode, args.mock, pairs)
    if args.sessions_out and session_ids:
        args.sessions_out.write_text("\n".join(session_ids) + "\n", encoding="utf-8")
        console.print(f"Wrote {len(session_ids)} session IDs to {args.sessions_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
