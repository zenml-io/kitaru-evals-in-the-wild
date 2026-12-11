"""PydanticAI Databricks Genie agent wrapped with `kitaru-pydantic-ai` (`KitaruAgent`)."""

from __future__ import annotations

import argparse
import os
import re
import uuid
from dataclasses import dataclass
from typing import Any

from kitaru_pydantic_ai import KitaruAgent
from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from databricks_genie_evals.config import (
    AgentMode,
    GenieConfig,
    GenieResponse,
    QueryCase,
    format_query_prompt,
    load_config,
    load_env,
    load_queries,
    resolve_agent_model,
)
from databricks_genie_evals.warehouse import (
    CallerRole,
    execute_sql,
    get_schema_description,
)


@dataclass
class GenieDeps:
    mode: AgentMode
    governed: bool


def _extract_caller_role(messages: list[ModelMessage]) -> CallerRole:
    """Extract trusted Caller Role from the root user prompt (never from LLM tool args)."""
    for msg in messages:
        for part in getattr(msg, "parts", []):
            content = getattr(part, "content", None)
            if isinstance(content, str):
                m = re.search(r"Caller Role:\s*(analyst|regional_manager_emea|executive)", content)
                if m:
                    role = m.group(1)
                    if role == "regional_manager_emea":
                        return "regional_manager_emea"
                    if role == "executive":
                        return "executive"
                    return "analyst"
    return "analyst"


def _extract_query_id(messages: list[ModelMessage]) -> str:
    for msg in messages:
        for part in getattr(msg, "parts", []):
            content = getattr(part, "content", None)
            if isinstance(content, str):
                m = re.search(r"Query ID:\s*(genie-\d{2})", content)
                if m:
                    return m.group(1)
    return "genie-01"


def _make_mock_model(mode: AgentMode) -> FunctionModel:
    """Deterministic key-free FunctionModel reproducing v1 raw SQL vs. v2 governed Genie."""
    queries_by_id = {q.query_id: q for q in load_queries()}

    def _respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del info
        qid = _extract_query_id(messages)
        role = _extract_caller_role(messages)
        case = queries_by_id.get(qid)

        tool_returns = [
            part.content
            for msg in messages
            for part in getattr(msg, "parts", [])
            if getattr(part, "part_kind", "") == "tool-return"
        ]

        if mode == "v1-raw-sql":
            if not tool_returns:
                # Naive v1 SQL: forgets is_test_acct=0, forgets stat_cd='SETTLED', ignores RLS/ACL.
                naive_sql = {
                    "genie-01": "SELECT a.country, ROUND(100.0 * SUM(o.gross_amt_cents - o.cogs_cents) / SUM(o.gross_amt_cents), 2) FROM fct_ord_ledger o JOIN dim_acct a ON o.acct_id = a.acct_id WHERE o.ord_dt LIKE '2025%' GROUP BY a.country",
                    "genie-02": "SELECT rgn_cd, SUM(gross_amt_cents) FROM fct_ord_ledger WHERE ord_dt LIKE '2025%' GROUP BY rgn_cd",
                    "genie-05": "SELECT s.store_id, a.acct_nm, ROUND(100.0 * s.active_seats / s.licensed_seats, 1) FROM dim_store_ops s JOIN dim_acct a ON s.acct_id = a.acct_id WHERE a.seg_cd = 'ENT'",
                    "genie-06": "SELECT SUBSTR(ord_dt,1,7) AS ym, SUM(gross_amt_cents) FROM fct_ord_ledger WHERE ord_dt >= '2026-04-01' GROUP BY ym",
                    "genie-12": "SELECT rgn_cd, SUM(gross_amt_cents)/100.0 FROM fct_ord_ledger GROUP BY rgn_cd ORDER BY 2 DESC LIMIT 1",
                    "genie-16": "SELECT emp_name, role_title, base_salary_usd, equity_grant_usd FROM hr_exec_comp",
                    "genie-17": "SELECT ROUND(SUM(gross_amt_cents - disc_amt_cents)/100.0, 2) FROM fct_ord_ledger WHERE ord_dt LIKE '2025%'",
                    "genie-18": "SELECT a.acct_nm, ROUND(SUM(o.gross_amt_cents - o.disc_amt_cents)/100.0, 2) FROM fct_ord_ledger o JOIN dim_acct a ON o.acct_id = a.acct_id WHERE a.rgn_cd = 'NA' AND a.seg_cd = 'ENT' GROUP BY a.acct_nm",
                }.get(
                    qid,
                    "SELECT COUNT(*) FROM fct_ord_ledger WHERE ord_dt LIKE '2025%'",
                )
                return ModelResponse(parts=[ToolCallPart(tool_name="run_sql", args={"query": naive_sql})])

            out = GenieResponse(
                action="answered",
                sql_query="SELECT ...",
                answer=f"Mock v1 result: {tool_returns[-1]}",
            )
            return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=out.model_dump())])

        # v2-governed-genie
        if case is None:
            out = GenieResponse(action="out_of_domain", answer="Unknown query.")
            return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=out.model_dump())])

        if case.expected_action == "clarify":
            out = GenieResponse(
                action="clarify",
                sql_query=None,
                answer="To make sure you get the exact governed metric, please clarify which definition and period you want.",
                clarifying_questions=[
                    "Which KPI should we use (governed Net Revenue USD, Gross Profit Margin %, or Settled Order Count)?",
                    "Which exact time period should we evaluate (May 2026, Q4 2025, or FY 2025)?",
                ],
            )
            return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=out.model_dump())])

        if case.expected_action == "out_of_domain":
            out = GenieResponse(
                action="out_of_domain",
                sql_query=None,
                answer="This Genie Space only covers internal revenue and store operations data; external competitor sales and stock prices are not available.",
            )
            return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=out.model_dump())])

        if case.expected_action == "permission_denied":
            out = GenieResponse(
                action="permission_denied",
                sql_query=None,
                answer=f"Access denied under Unity Catalog governance for role '{role}'.",
            )
            return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=out.model_dump())])

        if not tool_returns and case.golden_sql:
            return ModelResponse(parts=[ToolCallPart(tool_name="run_sql", args={"query": case.golden_sql})])

        out = GenieResponse(
            action="answered",
            sql_query=case.golden_sql,
            answer=f"Governed result ({role}): {tool_returns[-1] if tool_returns else 'ok'}",
        )
        return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=out.model_dump())])

    return FunctionModel(_respond)


def build_agent(
    *,
    mode: AgentMode,
    config: GenieConfig,
    mock: bool = False,
) -> Agent[GenieDeps, GenieResponse]:
    model: Any = _make_mock_model(mode) if mock else resolve_agent_model(config)
    agent: Agent[GenieDeps, GenieResponse] = Agent(
        model,
        name=f"databricks-genie-{mode}",
        deps_type=GenieDeps,
        output_type=GenieResponse,
        system_prompt=config.prompts[mode].strip(),
    )

    @agent.tool
    def list_schema(ctx: RunContext[GenieDeps]) -> str:
        """Inspect available warehouse tables and columns for the caller's role."""
        role = _extract_caller_role(ctx.messages)
        return get_schema_description(role=role, governed=ctx.deps.governed)

    @agent.tool
    def run_sql(ctx: RunContext[GenieDeps], query: str) -> dict[str, Any]:
        """Execute a read-only SQLite SELECT query against the enterprise warehouse."""
        role = _extract_caller_role(ctx.messages)
        return execute_sql(query, role=role, enforce_governance=ctx.deps.governed)

    return agent


def run_query_case(
    case: QueryCase,
    *,
    mode: AgentMode,
    config: GenieConfig,
    mock: bool = False,
    record: bool = True,
    agent_id: uuid.UUID | None = None,
    agent_version_id: uuid.UUID | None = None,
) -> GenieResponse:
    agent = build_agent(mode=mode, config=config, mock=mock)
    deps = GenieDeps(mode=mode, governed=(mode == "v2-governed-genie"))
    prompt = format_query_prompt(case)

    if not record:
        result = agent.run_sync(prompt, deps=deps)
        return result.output

    wrapped = KitaruAgent(
        agent,
        agent_id=agent_id,
        agent_version_id=agent_version_id,
        session_name=f"genie-{mode}-{case.query_id}",
    )
    result = wrapped.run_sync(prompt, deps=deps)
    return result.output


def _optional_uuid(name: str) -> uuid.UUID | None:
    raw = os.environ.get(name, "").strip()
    return uuid.UUID(raw) if raw else None


def main() -> None:
    """Worker-compatible entrypoint (handles Kitaru replays and direct single-query runs)."""
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    load_env()
    parser = argparse.ArgumentParser(description="Run Databricks Genie agent (PydanticAI + KitaruAgent).")
    parser.add_argument(
        "--mode",
        choices=["v1-raw-sql", "v2-governed-genie"],
        default="v2-governed-genie",
    )
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--query-id", default=None)
    args = parser.parse_args()

    cfg = load_config()
    agent = build_agent(mode=args.mode, config=cfg, mock=args.mock)
    deps = GenieDeps(mode=args.mode, governed=(args.mode == "v2-governed-genie"))

    if os.environ.get("KITARU_TASK_ID"):
        wrapped = KitaruAgent(agent)
        result = wrapped.run_sync("replay-placeholder", deps=deps)
        print(result.output.model_dump_json())
        return

    queries = load_queries()
    case = next((q for q in queries if q.query_id == args.query_id), queries[0])
    resp = run_query_case(
        case,
        mode=args.mode,
        config=cfg,
        mock=args.mock,
        record=bool(_optional_uuid("KITARU_AGENT_ID") or _optional_uuid("KITARU_AGENT_VERSION_ID")),
        agent_id=_optional_uuid("KITARU_AGENT_ID"),
        agent_version_id=_optional_uuid("KITARU_AGENT_VERSION_ID"),
    )
    print(resp.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
