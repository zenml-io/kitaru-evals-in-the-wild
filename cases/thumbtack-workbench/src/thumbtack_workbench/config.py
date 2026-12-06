"""Configuration loading for the Thumbtack Workbench reproduction."""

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
DEFAULT_CONFIG_PATH = CASE_DIR / "config.yaml"
DEFAULT_DATA_PATH = CASE_DIR / "data" / "pages.json"

ThemeName = Literal["convenience", "cost", "expertise", "reliability"]


def _main_git_repo_root() -> Path | None:
    """When running inside a git worktree, find the main checkout so root .env still loads."""
    git_entry = REPO_ROOT / ".git"
    if not git_entry.is_file():
        return None
    text = git_entry.read_text(encoding="utf-8").strip()
    if not text.startswith("gitdir:"):
        return None
    gitdir = Path(text.split(":", 1)[1].strip())
    if not gitdir.is_absolute():
        gitdir = (REPO_ROOT / gitdir).resolve()
    commondir_file = gitdir / "commondir"
    if commondir_file.is_file():
        common = (gitdir / commondir_file.read_text(encoding="utf-8").strip()).resolve()
        return common.parent
    return None


def load_env() -> None:
    """Load credentials from repo-root .env (or main worktree checkout), then case-local .env."""
    candidates = [REPO_ROOT / ".env", CASE_DIR / ".env"]
    main_root = _main_git_repo_root()
    if main_root is not None:
        candidates.insert(1, main_root / ".env")
    for env_path in candidates:
        if env_path.is_file():
            load_dotenv(env_path, override=False)


class ModelsConfig(BaseModel):
    generator: str = "openai:gpt-4.1-mini"
    judge: str = "openai:gpt-4.1-mini"


class RetryConfig(BaseModel):
    max_attempts: int = 3


class AuditConfig(BaseModel):
    sample_rate: float = 0.05
    min_sample_size: int = 4


class ThemeConfig(BaseModel):
    label: str
    angle: str


class DeterministicDefaults(BaseModel):
    min_chars: int = 280
    max_chars: int = 460
    min_words: int = 45
    max_words: int = 80
    forbidden_phrases: list[str] = Field(default_factory=list)


class DimensionSpec(BaseModel):
    name: str
    description: str


class JudgeConfig(BaseModel):
    strict_threshold: float = 8.0
    scale_min: float = 0.0
    scale_max: float = 10.0
    dimensions: list[DimensionSpec]


class ContentTypeConfig(BaseModel):
    content_type: str
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    retry: RetryConfig = Field(default_factory=RetryConfig)
    audit: AuditConfig = Field(default_factory=AuditConfig)
    themes: dict[str, ThemeConfig]
    deterministic_defaults: DeterministicDefaults = Field(default_factory=DeterministicDefaults)
    judge: JudgeConfig


class PageSpec(BaseModel):
    page_id: str
    service: str
    city: str
    theme: ThemeName
    min_chars: int = 280
    max_chars: int = 460
    min_words: int = 45
    max_words: int = 80
    required_keywords: list[str] = Field(default_factory=list)
    exclude_topics: list[str] = Field(default_factory=list)
    local_context: str = ""


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> ContentTypeConfig:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return ContentTypeConfig.model_validate(raw)


def load_pages(path: Path = DEFAULT_DATA_PATH) -> list[PageSpec]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [PageSpec.model_validate(item) for item in raw]


def resolve_model_spec(role: Literal["generator", "judge"], config: ContentTypeConfig) -> str:
    """Pick model from env override, config default, or available provider key."""
    env_key = "THUMBTACK_GEN_MODEL" if role == "generator" else "THUMBTACK_JUDGE_MODEL"
    override = os.environ.get(env_key, "").strip()
    if override:
        return override

    has_openai = bool(os.environ.get("OPENAI_API_KEY", "").strip())
    has_anthropic = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())

    configured = config.models.generator if role == "generator" else config.models.judge
    if configured.startswith("openai:") and not has_openai and has_anthropic:
        return "anthropic:claude-haiku-4-5"
    if configured.startswith("anthropic:") and not has_anthropic and has_openai:
        return "openai:gpt-4.1-mini"
    return configured
