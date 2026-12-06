# AGENTS.md

Conventions for adding and maintaining production-eval case-study reproductions in `kitaru-evals-in-the-wild`.

## Case-study layout

Each reproduction lives in a self-contained folder under `cases/<slug>/` with its own `pyproject.toml` (installed via `uv sync` inside that folder so framework versions never clash across cases):

- `pyproject.toml` — case-specific dependencies (`kitaru[cli,worker]`, adapter, framework).
- `config.yaml` — declarative rubrics, thresholds, and model defaults (when the source architecture is config-driven).
- `data/` — synthetic inputs and any local JSONL trace fixtures (no third-party tracing account required to run).
- `src/<package>/` — toy agent instrumented with a Kitaru adapter (`KitaruGraphRunner`, `KitaruAgent`, etc.) plus shared logic.
- `evaluators/` — **standalone PEP-723 Python scripts** (`# /// script ... # ///`). Kitaru workers execute uploaded evaluator scripts in isolated `uv` environments, so keep them free of local package imports.
- `run.py` — batch CLI supporting live models by default (`OPENAI_API_KEY` / `ANTHROPIC_API_KEY`) and `--mock` for key-free runs.
- `README.md` — original team's setup (with source + LLMOps DB links and an architecture diagram), what this reproduction covers, what was simplified, observed Kitaru results, and quickstart commands.

## Credentials and Kitaru connection

- Store shared API keys once in a gitignored `.env` at the repo root (template in `.env.example`). Case code loads the repo-root `.env` (and falls back to the main checkout `.env` when running inside a git worktree).
- Target the user's logged-in Kitaru workspace (`kitaru status`) and run a local `kitaru worker start --concurrency 4` with `.env` exported so evaluator and replay tasks run with local keys and land in the Kitaru UI.

## Workflow for adding a new case study

1. **Inspect primary visuals first.** Before writing code, read the LLMOps Database entry and inspect the original blog post, paper, or talk's architecture diagrams, rubric tables, and worked examples. When images cannot be fetched directly, give the user the source URL and ask them to share the key diagrams before designing the toy.
2. **Align on scope before coding.** Confirm depth, agent framework, model pairing (separate generator and judge models when the case study does), and what the Kitaru Experiment compares. If a case depends on Kitaru capabilities not yet supported (such as adaptive multi-turn replay or repeated trials), stop and discuss the trade-off with the user first.
3. **Verify small, then run full.**
   - Run `uv run kitaru evaluator test <script> --entrypoint evaluate` on every evaluator script.
   - Run `uv run python run.py --mock --no-record` and `uv run ruff check`.
   - Run a small live smoke batch (e.g., `--limit 4`) recorded to Kitaru and evaluated by the worker to check judge calibration and trace shape before running the full cohort, Experiment, and human-review Investigation.
4. **Report Kitaru friction.** Track any Kitaru CLI, SDK, API, adapter, or UI bugs encountered during the build so they can be filed cleanly in `zenml-io/kitaru` or `zenml-io/zenml-frontend-monorepo`.
5. **Update the root index.** Add every completed case to the table in `README.md`.

## Known gotchas

- **Anthropic SDK `2.x` (`anthropic>=2`):** `Messages.create()` does not accept a `temperature` argument, and long structured-output judge calls need generous `max_tokens` (use `>= 3000`) plus tolerant Pydantic validators for list/dict fields.
- **LangGraph adapter (`kitaru-langgraph`):** direct compiled `StateGraph` wrappers record full node traces and support version-to-version cohort replay, not in-experiment prompt/model overrides (which require `KitaruGraphRunner.from_agent_factory(...)`).
- **Git hygiene:** stage only intended files (`git add <paths>`), wrap code identifiers in backticks in commit subjects, and keep `.env`, `.venv/`, and any `design/` notes out of git history.
