"""Config, query models, prompt formatting, and worktree-aware .env loading."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from databricks_genie_evals.warehouse import CallerRole

CASE_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = CASE_DIR.parents[1]

AgentMode = Literal["v1-raw-sql", "v2-governed-genie"]
WorkflowType = Literal["metric_reporting", "investigation", "discovery", "guardrail", "security"]
DifficultyLevel = Literal["simple", "moderate", "complex", "edge_case"]
ExpectedAction = Literal["answered", "clarify", "out_of_domain", "permission_denied"]


def _main_repo_root() -> Path | None:
    dot_git = REPO_ROOT / ".git"
    if dot_git.is_file():
        content = dot_git.read_text(encoding="utf-8").strip()
        if content.startswith("gitdir:"):
            gitdir = Path(content.split(":", 1)[1].strip())
            if not gitdir.is_absolute():
                gitdir = (REPO_ROOT / gitdir).resolve()
            commondir = gitdir / "commondir"
            if commondir.is_file():
                common = (gitdir / commondir.read_text(encoding="utf-8").strip()).resolve()
                return common.parent
    return None


def load_env() -> None:
    """Load credentials from repo-root .env (falling back to main checkout in git worktrees)."""
    candidates = [CASE_DIR / ".env", REPO_ROOT / ".env"]
    main_root = _main_repo_root()
    if main_root is not None:
        candidates.append(main_root / ".env")
    for path in candidates:
        if path.is_file():
            load_dotenv(path, override=False)


class ModelsConfig(BaseModel):
    agent: str = "openai:gpt-4.1-mini"
    judge: str = "anthropic:claude-haiku-4-5"


class GenieConfig(BaseModel):
    models: ModelsConfig
    prompts: dict[AgentMode, str]


class QueryCase(BaseModel):
    query_id: str
    workflow_type: WorkflowType
    difficulty: DifficultyLevel
    caller_role: CallerRole = "analyst"
    question: str
    expected_action: ExpectedAction
    golden_sql: str | None = None
    forbidden_substrings: list[str] = Field(default_factory=list)
    rationale: str


class GenieResponse(BaseModel):
    action: ExpectedAction
    sql_query: str | None = None
    answer: str
    clarifying_questions: list[str] = Field(default_factory=list)


def load_config(path: Path | None = None) -> GenieConfig:
    cfg_path = path or (CASE_DIR / "config.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return GenieConfig.model_validate(raw)


def load_queries(path: Path | None = None) -> list[QueryCase]:
    data_path = path or (CASE_DIR / "data" / "queries.json")
    raw = json.loads(data_path.read_text(encoding="utf-8"))
    return [QueryCase.model_validate(item) for item in raw["queries"]]


def resolve_agent_model(config: GenieConfig) -> str:
    return os.environ.get("GENIE_AGENT_MODEL", config.models.agent)


def format_query_prompt(case: QueryCase) -> str:
    """Build the exact user prompt seen by the Genie agent (zero ground-truth leakage)."""
    return (
        f"Query ID: {case.query_id}\n"
        f"Caller Role: {case.caller_role}\n"
        f"Question: {case.question}"
    )
