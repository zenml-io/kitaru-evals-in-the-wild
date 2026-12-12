"""Configuration, worktree-aware .env loading, and dataset loaders."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

CASE_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = CASE_DIR.parents[1]
DATA_DIR = CASE_DIR / "data"


def load_env() -> None:
    """Load credentials from repo-root .env, falling back to the main checkout in worktrees."""
    candidates: list[Path] = [REPO_ROOT / ".env", CASE_DIR / ".env"]
    git_ptr = REPO_ROOT / ".git"
    if git_ptr.is_file():
        text = git_ptr.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            gitdir = Path(text.split(":", 1)[1].strip())
            if not gitdir.is_absolute():
                gitdir = (REPO_ROOT / gitdir).resolve()
            commondir_file = gitdir / "commondir"
            if commondir_file.is_file():
                commondir = (gitdir / commondir_file.read_text(encoding="utf-8").strip()).resolve()
                candidates.append(commondir.parent / ".env")
    for path in candidates:
        if path.is_file():
            load_dotenv(path, override=False)
            break
    if not os.getenv("OPENAI_API_KEY") and not os.getenv("ANTHROPIC_API_KEY"):
        load_dotenv(override=False)


class ModelsConfig(BaseModel):
    v1_agent: str = "openai:gpt-4.1"
    v2_agent: str = "openai:gpt-4.1-mini"
    simulator: str = "openai:gpt-4.1-mini"
    judge: str = "anthropic:claude-haiku-4-5"
    judge_fallback: str = "openai:gpt-4.1-mini"


class SimulationConfig(BaseModel):
    default_max_turns: int = 3


class RubricConfig(BaseModel):
    session_pass_threshold: float = 0.80
    leakage_patterns: list[str] = Field(default_factory=list)


class AppConfig(BaseModel):
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    simulation: SimulationConfig = Field(default_factory=SimulationConfig)
    rubric: RubricConfig = Field(default_factory=RubricConfig)


class ScenarioInputState(BaseModel):
    tool_fixture_pack_names: list[str] = Field(
        default_factory=list, alias="__tool_fixture_pack_names"
    )
    max_turns: int = 2


class ScenarioInput(BaseModel):
    state: ScenarioInputState


class ConversationScenario(BaseModel):
    startingPrompt: str
    conversationPlan: str


class EvalScenario(BaseModel):
    evalId: str
    category: str
    sessionInput: ScenarioInput
    conversationScenario: ConversationScenario
    expected_route: str
    eligible_criteria: list[str] = Field(default_factory=list)
    offline_checklist: dict[str, Any] = Field(default_factory=dict)


def load_config() -> AppConfig:
    raw = yaml.safe_load((CASE_DIR / "config.yaml").read_text(encoding="utf-8"))
    return AppConfig.model_validate(raw or {})


def load_fixtures() -> dict[str, Any]:
    return json.loads((DATA_DIR / "fixtures.json").read_text(encoding="utf-8"))


def load_scenarios() -> list[EvalScenario]:
    raw = json.loads((DATA_DIR / "scenarios.json").read_text(encoding="utf-8"))
    return [EvalScenario.model_validate(item) for item in raw]


def load_calibration_samples() -> list[dict[str, Any]]:
    return json.loads((DATA_DIR / "judge_calibration.json").read_text(encoding="utf-8"))
