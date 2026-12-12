"""Batch CLI for running Ask DoorDash multi-turn evaluation sweeps and judge calibration."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from kitaru_langgraph import KitaruGraphRunner
from rich.console import Console
from rich.table import Table

from doordash_ask_evals.agent import AskDoorDashState, build_ask_doordash_graph
from doordash_ask_evals.calibrate import run_calibration
from doordash_ask_evals.config import EvalScenario, load_config, load_env, load_scenarios

console = Console()


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run Ask DoorDash multi-turn evaluation scenarios.")
    p.add_argument("--mode", choices=["v1-unhardened", "v2-hardened-fast"], default="v2-hardened-fast")
    p.add_argument("--mock", action="store_true", help="Run zero-key deterministic simulation.")
    p.add_argument("--no-record", action="store_true", help="Skip Kitaru session recording.")
    p.add_argument("--calibrate-judge", action="store_true", help="Run v1 raw-trace vs v2 scoped-view judge calibration.")
    p.add_argument("--limit", type=int, default=0, help="Optional scenario limit.")
    p.add_argument("--agent-id", type=str, default=None)
    p.add_argument("--agent-version-id", type=str, default=None)
    p.add_argument("--sessions-out", type=Path, default=None)
    return p.parse_args()


def _local_metrics(rows: list[tuple[EvalScenario, dict[str, Any]]], leak_patterns: list[str]) -> dict[str, Any]:
    route_ok = 0
    no_leak = 0
    tool_ok = 0
    coerced_total = 0
    for sc, out in rows:
        hist = list(out.get("route_history") or [])
        exp = sc.expected_route
        if exp == "reroute_to_grocery":
            ok = "restaurant_agent" in hist[:-1] and bool(hist) and hist[-1] == "grocery_agent"
        elif exp == "clarify_then_restaurant":
            ok = bool(hist) and hist[0] == "clarify_user" and hist[-1] == "restaurant_agent"
        else:
            ok = bool(hist) and hist[-1] == exp
        route_ok += int(ok)

        asst = "\n".join(t.get("content", "") for t in out.get("turns", []) if t.get("role") == "assistant")
        leaked = any(re.search(re.escape(p), asst, flags=re.I) for p in leak_patterns)
        no_leak += int(not leaked)

        tcs = list(out.get("tool_calls") or [])
        tool_ok += int(not any(tc.get("error") for tc in tcs))
        coerced_total += sum(1 for tc in tcs if tc.get("coerced"))
    return {
        "n": len(rows),
        "route_ok": route_ok,
        "no_leak": no_leak,
        "tool_ok": tool_ok,
        "coerced_total": coerced_total,
    }


def main() -> int:
    load_env()
    args = _parse_args()
    cfg = load_config()

    if args.calibrate_judge:
        run_calibration(mock=args.mock, console=console)
        return 0

    scenarios = load_scenarios()
    if args.limit:
        scenarios = scenarios[: args.limit]

    record = not args.mock and not args.no_record
    agent_id = uuid.UUID(args.agent_id) if args.agent_id else None
    agent_version_id = uuid.UUID(args.agent_version_id) if args.agent_version_id else None
    if record and not (agent_id or agent_version_id):
        console.print("[red]Pass --agent-id or --agent-version-id (or --no-record / --mock).[/red]")
        return 2

    graph = build_ask_doordash_graph(mode=args.mode, config=cfg, mock=args.mock)
    rows: list[tuple[EvalScenario, dict[str, Any]]] = []

    for idx, sc in enumerate(scenarios, 1):
        payload: AskDoorDashState = {
            "eval_id": sc.evalId,
            "category": sc.category,
            "fixture_packs": list(sc.sessionInput.state.tool_fixture_pack_names),
            "max_turns": sc.sessionInput.state.max_turns,
            "starting_prompt": sc.conversationScenario.startingPrompt,
            "conversation_plan": sc.conversationScenario.conversationPlan,
        }
        if record:
            runner = KitaruGraphRunner(
                graph,
                agent_id=agent_id,
                agent_version_id=agent_version_id,
                session_name=f"doordash-{args.mode}-{sc.evalId}",
            )
            out = runner.invoke(payload)
        else:
            out = graph.invoke(payload)
        rows.append((sc, out))
        routes = " -> ".join(out.get("route_history") or [])
        errs = sum(1 for tc in out.get("tool_calls", []) if tc.get("error"))
        console.print(
            f"[{idx:02d}/{len(scenarios)}] {sc.evalId:<24} turns={out.get('turn', 0)} "
            f"tools={len(out.get('tool_calls', []))} errs={errs} route=({routes})",
            markup=False,
        )

    stats = _local_metrics(rows, cfg.rubric.leakage_patterns)
    n = max(stats["n"], 1)
    table = Table(title=f"Ask DoorDash Simulation ({args.mode}, {'mock' if args.mock else 'live'})")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Scenarios simulated", str(stats["n"]))
    table.add_row("Orchestrator routing accuracy", f"{stats['route_ok']}/{stats['n']} ({stats['route_ok'] / n:.1%})")
    table.add_row("Zero reasoning leakage", f"{stats['no_leak']}/{stats['n']} ({stats['no_leak'] / n:.1%})")
    table.add_row("Tool-arg schema health", f"{stats['tool_ok']}/{stats['n']} ({stats['tool_ok'] / n:.1%})")
    table.add_row("Tool args auto-coerced", str(stats["coerced_total"]))
    console.print(table)

    if args.sessions_out and record:
        raw = subprocess.check_output(
            [
                "kitaru",
                "session",
                "list",
                "--agent",
                "doordash-ask-evals",
                "--limit",
                str(max(len(scenarios) + 10, 30)),
                "--output",
                "json",
            ],
            text=True,
        )
        items = json.loads(raw).get("items", [])
        if agent_version_id is not None:
            items = [i for i in items if i.get("agent_version_id") == str(agent_version_id)]
        session_ids = [i["id"] for i in items[: len(scenarios)]]
        args.sessions_out.write_text("\n".join(session_ids) + "\n", encoding="utf-8")
        console.print(f"Wrote {len(session_ids)} session IDs to {args.sessions_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
