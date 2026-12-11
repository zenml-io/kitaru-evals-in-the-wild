"""Batch CLI for running the Databricks Genie eval suite locally (--mock) or recorded to Kitaru."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from rich.console import Console
from rich.table import Table

from databricks_genie_evals.agent import run_query_case
from databricks_genie_evals.config import (
    AgentMode,
    GenieResponse,
    QueryCase,
    load_config,
    load_env,
    load_queries,
)

console = Console()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Databricks Genie evaluation queries.")
    parser.add_argument(
        "--mode",
        choices=["v1-raw-sql", "v2-governed-genie"],
        default="v1-raw-sql",
    )
    parser.add_argument("--mock", action="store_true", help="Run key-free deterministic simulation.")
    parser.add_argument("--no-record", action="store_true", help="Run locally without recording to Kitaru.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of queries.")
    parser.add_argument("--agent-id", default=os.environ.get("KITARU_AGENT_ID"))
    parser.add_argument("--agent-version-id", default=os.environ.get("KITARU_AGENT_VERSION_ID"))
    parser.add_argument("--sessions-out", type=Path, default=None, help="Write recorded session IDs.")
    return parser.parse_args()


def _print_summary(mode: AgentMode, mock: bool, results: list[tuple[QueryCase, GenieResponse]]) -> None:
    total = len(results)
    action_ok = sum(1 for c, r in results if r.action == c.expected_action)
    sql_count = sum(1 for _, r in results if r.sql_query)
    clarified = sum(1 for _, r in results if r.action in {"clarify", "out_of_domain"})
    denied = sum(1 for _, r in results if r.action == "permission_denied")

    table = Table(title=f"Databricks Genie ({mode}, {'mock' if mock else 'live'})")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Queries run", str(total))
    table.add_row("Expected action match", f"{action_ok}/{total} ({action_ok / total:.1%})")
    table.add_row("Generated SQL queries", str(sql_count))
    table.add_row("Clarified / out-of-domain", str(clarified))
    table.add_row("Permission denied", str(denied))
    console.print(table)


def main() -> int:
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    load_env()
    args = _parse_args()
    cfg = load_config()
    cases = load_queries()
    if args.limit:
        cases = cases[: args.limit]

    record = not args.mock and not args.no_record
    agent_id = uuid.UUID(args.agent_id) if args.agent_id else None
    agent_version_id = uuid.UUID(args.agent_version_id) if args.agent_version_id else None
    if record and not (agent_id or agent_version_id):
        console.print("[red]Pass --agent-id or --agent-version-id (or --no-record / --mock).[/red]")
        return 2

    results: list[tuple[QueryCase, GenieResponse]] = []

    for idx, case in enumerate(cases, 1):
        resp = run_query_case(
            case,
            mode=args.mode,
            config=cfg,
            mock=args.mock,
            record=record,
            agent_id=agent_id,
            agent_version_id=agent_version_id,
        )
        results.append((case, resp))
        mark = "OK" if resp.action == case.expected_action else "MISS"
        console.print(
            f"[{idx:02d}/{len(cases)}] {case.query_id} ({case.difficulty:<9} {case.caller_role:<21}) "
            f"action={resp.action:<17} [{mark}]"
        )

    _print_summary(args.mode, args.mock, results)
    if args.sessions_out and record:
        raw = subprocess.check_output(
            [
                "kitaru",
                "session",
                "list",
                "--agent",
                "databricks-genie-evals",
                "--limit",
                str(max(len(cases) + 10, 30)),
                "--output",
                "json",
            ],
            text=True,
        )
        items = json.loads(raw).get("items", [])
        if agent_version_id is not None:
            items = [i for i in items if i.get("agent_version_id") == str(agent_version_id)]
        session_ids = [i["id"] for i in items[: len(cases)]]
        args.sessions_out.write_text("\n".join(session_ids) + "\n", encoding="utf-8")
        console.print(f"Wrote {len(session_ids)} session IDs to {args.sessions_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
