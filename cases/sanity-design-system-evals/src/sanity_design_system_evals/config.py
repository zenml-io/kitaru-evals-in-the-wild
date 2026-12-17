"""Config, synthetic Sanity UI task dataset, and worktree-aware .env loading."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

CASE_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = CASE_DIR.parents[1]

AgentMode = Literal["v1-prose-docs", "v2-json-docs", "v3-docs-chunks-lint"]
TaskCategory = Literal[
    "empty_state",
    "navigation_semantics",
    "responsive_grid",
    "form_and_a11y",
    "toolbar_and_icons",
    "dialog_and_tone",
    "tabs_and_inspector",
    "interactive_list",
]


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


class SanityEvalConfig(BaseModel):
    models: ModelsConfig
    prompts: dict[AgentMode, str]


class UITask(BaseModel):
    task_id: str
    category: TaskCategory
    title: str
    prompt: str
    require_responsive: bool = True
    recommended_chunk: str | None = None
    expected_components: list[str] = Field(default_factory=list)
    forbidden_patterns: list[str] = Field(default_factory=list)
    notes: str


class TaskDataset(BaseModel):
    description: str
    tasks: list[UITask]


def load_config(path: Path | None = None) -> SanityEvalConfig:
    cfg_path = path or (CASE_DIR / "config.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return SanityEvalConfig.model_validate(raw)


def load_dataset(path: Path | None = None) -> TaskDataset:
    data_path = path or (CASE_DIR / "data" / "tasks.json")
    raw = json.loads(data_path.read_text(encoding="utf-8"))
    return TaskDataset.model_validate(raw)


def resolve_agent_model(config: SanityEvalConfig) -> str:
    return os.environ.get("SANITY_AGENT_MODEL", config.models.agent)


def format_task_prompt(task: UITask) -> str:
    """Format the UI build request seen by the coding agent (zero ground-truth leakage)."""
    return (
        f"Task ID: {task.task_id}\n"
        f"Title: {task.title}\n\n"
        f"Requirements:\n{task.prompt}\n\n"
        "Return a complete React/TypeScript component using `@sanity/ui` inside a single ```tsx code block, "
        "followed by a concise `Agent feedback:` note describing anything unclear or missing in the docs."
    )
