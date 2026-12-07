# AGENTS.md

Conventions for adding and maintaining production-eval case-study reproductions in `kitaru-evals-in-the-wild`.

## Adding or refreshing a case study

Read [`.agents/skills/reproduce-eval-case-study/SKILL.md`](.agents/skills/reproduce-eval-case-study/SKILL.md) before designing, building, or updating any case study under `cases/<slug>/` (including visual inspection, Kitaru fit checks, live Cohort/Experiment/Investigation runs, UI screenshot compression, and friction reporting). For Anthropic SDK `2.x`, Kitaru CLI/SDK, and adapter quirks, read [`.agents/skills/reproduce-eval-case-study/KITARU-GOTCHAS.md`](.agents/skills/reproduce-eval-case-study/KITARU-GOTCHAS.md).

## Repo invariants

- **Self-contained cases:** each reproduction lives in `cases/<slug>/` with its own `pyproject.toml`, `uv.lock`, `data/`, `src/<package>/`, `evaluators/`, `run.py` (live + `--mock`), `RUN.md` (case-specific Kitaru CLI runbook used by root `RUN_WITH_KITARU.md`), and `README.md`.
- **Standalone PEP-723 evaluators:** every script in `cases/<slug>/evaluators/` must declare `# /// script ... # ///` metadata with zero local package imports and pass `uv run kitaru evaluator test <script> --entrypoint evaluate`.
- **Shared credentials:** store API keys once in a gitignored `.env` at the repo root (template in `.env.example`). Case loaders fall back to the main checkout `.env` when running inside a git worktree.
- **Verification before commit:** every modified case must pass `uv run ruff check src evaluators run.py`, `uv run ty check --python .venv src evaluators run.py`, `uv run kitaru evaluator test` on every evaluator, and key-free `--mock --no-record` smoke runs (also enforced in `.github/workflows/ci.yml`).
- **Git hygiene:** stage only intended files (`git add <paths>`), wrap code identifiers in backticks in commit subjects, and keep `.env`, `.venv/`, and any `design/` notes out of git history.
