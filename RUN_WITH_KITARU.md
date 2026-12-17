---
name: run-evals-in-the-wild-with-kitaru
description: Reproduce a production-eval case study from zenml-io/kitaru-evals-in-the-wild inside the user's Kitaru workspace. Installs Kitaru and skills, signs up or logs in (hands-free via cloudapi.zenml.io or browser device login), clones the repo, runs the case study's agent versions, evaluators, cohort, experiment, and human-audit investigation, and hands over to the user's own agent.
---

# Run an Evals-in-the-Wild Case Study in Kitaru

You are reproducing a production LLM evaluation case study from `zenml-io/kitaru-evals-in-the-wild` inside the user's Kitaru workspace so they can inspect the live traces, version-to-version experiment comparison, custom evaluators, and human-audit investigation in the Kitaru UI.

Follow this guide end-to-end. Speak as the person doing the setup ("I'll connect the Kitaru CLI"), not "the guide says to".

## Principles

- **Collaborative.** Ask one clear question when you need input (account preference, email, verification code, or run size). Do not guess personal details or silently spend more LLM tokens than expected.
- **Safe with credentials.** Never print API keys, bearer tokens, or verification codes back into chat or command logs. Pipe secrets through standard input (`--api-key-stdin`), process memory, or a temporary `0600` file that you delete immediately after use. When checking `.env` files for LLM keys, inspect variable **names** only (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`); never echo key values.
- **No non-TTY stalls.** Never use interactive `input()` or `getpass()` inside a non-interactive shell. Split email code requests and verification into separate steps/commands.
- **CLI + Cloud REST only.** You do not need an MCP server for this setup. Use the `kitaru` CLI and direct HTTPS calls to `https://cloudapi.zenml.io`.
- **Leave the machine clean.** Stop any background `kitaru worker` process once the experiment and evaluator jobs finish, and delete temporary auth files.

## Progress checklist

Copy this checklist into your first reply and tick items off as they finish. If an item does not apply (for example, the user already has a workspace or chooses a mock-only run), note why next to it.

- [ ] Install Kitaru CLI and skills
- [ ] Connect to a Kitaru workspace (existing login, browser login, or hands-free signup)
- [ ] Clone `zenml-io/kitaru-evals-in-the-wild` and read the case's `RUN.md`
- [ ] Verify LLM API key availability and confirm run size
- [ ] Register agent versions & evaluators, run baseline + experiment + human audit
- [ ] Stop the local worker, share Kitaru UI links, and offer handover

## Phase 1: Install Kitaru and connect to a workspace

### 1.1 Check prerequisites and install Kitaru

1. Check `uv --version` and Python `>= 3.11`. Install `uv` if missing (`https://docs.astral.sh/uv/getting-started/installation/`).
2. Check `kitaru --version`. If missing or older than `0.28.0`, install globally outside the project:
   ```bash
   uv tool install "kitaru[cli,worker]>=0.28.0"
   ```
   (Or `uv tool upgrade kitaru` if already installed.)
3. Install Kitaru's agent skills with:
   ```bash
   kitaru setup --no-mcp
   ```

### 1.2 Check for an existing connection

Run `kitaru status`. If the CLI is already connected to a Kitaru workspace, show the workspace name and URL and ask whether to run the case study there. If yes, skip straight to **Phase 2**.

### 1.3 Choose how to connect

Ask the user one short question with three clear choices:
1. **Hands-free setup right here (no account yet):** you ask for their email and the 6-digit code from their inbox, then create their free ZenML Cloud / Kitaru account, organization, and Kitaru workspace via API.
2. **Browser sign-in (already have an account, or prefer Google/GitHub sign-in):** you run `kitaru login --output text`, which opens a browser tab to sign in and pick a workspace.
3. **Key-free mock preview only (no account right now):** skip login and run the case study's `--mock --no-record` local preview.

---

#### Path A — Existing account or browser sign-in

1. Tell the user in one line that a browser tab is opening to approve CLI login.
2. Run:
   ```bash
   kitaru login --output text
   ```
   Always pass `--output text` (without a TTY, the CLI otherwise refuses browser login). Give the command a timeout of at least 10 minutes. If you cannot open a browser, add `--no-browser` and print the link for the user.
3. Verify the connected workspace with `kitaru status`.

---

#### Path B — Hands-free signup & Kitaru workspace creation (`https://cloudapi.zenml.io`)

Before creating a new account, share links to the [Terms of Service](https://www.zenml.io/terms-of-service) and [Privacy Policy](https://www.zenml.io/privacy-policy) and ask for the email address the user wants to register.

1. **Request a 6-digit email code:**
   - Call `POST https://cloudapi.zenml.io/auth/passwordless/start` with JSON `{"email": "<email>"}`.
   - If the request times out, ask the user to check their inbox before sending a second request. Respect `Retry-After` on HTTP 429.
   - Ask the user for the 6-digit code from their email (preserve leading zeros as a string).

2. **Verify the code (separate command/process):**
   - Call `POST https://cloudapi.zenml.io/auth/passwordless/verify` with JSON:
     ```json
     {
       "email": "<email>",
       "code": "<6-digit-code>",
       "signup_attribution": {
         "utm_source": "evals-in-the-wild",
         "utm_medium": "agent-prompt",
         "utm_campaign": "<case-slug>",
         "landing_page": "https://github.com/zenml-io/kitaru-evals-in-the-wild"
       }
     }
     ```
   - Save the returned `access_token` privately (in memory or a `0600` temp file; never print it).
   - If verification times out and retrying rejects the code, request a fresh code and re-list organizations before creating anything (verification may have already succeeded or accepted invitations).
   - If HTTP 409 reports enterprise SSO is required, switch to **Path A** (`kitaru login --output text`).

3. **Find or create the organization:**
   - Using `Authorization: Bearer <access_token>`, call `GET https://cloudapi.zenml.io/organizations`.
   - Reuse an existing organization if one is present (ask if there are multiple).
   - Otherwise call `POST https://cloudapi.zenml.io/organizations` with JSON:
     ```json
     {
       "name": "<short-org-name>",
       "signup_source": "kitaru_cloud"
     }
     ```
     Pick a sensible short name (for example from the email local-part or domain, or ask if unclear). Save `organization_id`.

4. **Find or create a Kitaru workspace:**
   - Call `GET https://cloudapi.zenml.io/workspaces?organization_id=<organization_id>&workspace_type=kitaru`.
   - If an `available` Kitaru workspace already exists, reuse it (or ask if there are multiple).
   - Otherwise call `POST https://cloudapi.zenml.io/workspaces` with JSON:
     ```json
     {
       "name": "evals-in-the-wild",
       "organization_id": "<organization_id>",
       "workspace_type": "kitaru"
     }
     ```
   - Save `workspace_id`. Tell the user the workspace is provisioning (usually 1–3 minutes) and poll `GET https://cloudapi.zenml.io/workspaces/<workspace_id>` every 10 seconds (up to 10 minutes) until:
     - `status == "available"`, AND
     - `kitaru_service.status.server_url` is a non-empty HTTPS URL.
   - If `status == "failed"` or polling times out, report the workspace ID and status and stop.
   - Confirm `<server_url>/api/v1/info` returns HTTP 200 before continuing.

5. **Authenticate the Kitaru CLI to `<server_url>`:**
   - **Headless service-account login (default):**
     1. Call `GET https://cloudapi.zenml.io/organizations/<organization_id>/roles` and pick a role with workspace access (for example `Organization Admin` or the org's owner/admin role).
     2. Call `GET https://cloudapi.zenml.io/organizations/<organization_id>/service_accounts` to check if `kitaru-evals-agent` already exists; if not, call `POST https://cloudapi.zenml.io/organizations/<organization_id>/service_accounts` with JSON `{"username": "kitaru-evals-agent", "role_id": "<role_id>"}`. Save `service_account_id`.
     3. Call `POST https://cloudapi.zenml.io/organizations/<organization_id>/service_accounts/<service_account_id>/api_keys` with JSON `{"name": "evals-in-the-wild"}`. Capture `key` directly in memory/temp file (`0600`) without ever printing it.
     4. Pipe the key into `kitaru login "<server_url>" --api-key-stdin` (no echo to stdout or chat).
     5. Delete any temporary token/key files immediately.
   - **Browser fallback:** if the user prefers browser approval over creating a service-account key, run `kitaru login "<server_url>" --output text` instead.

6. Verify with `kitaru status`.

## Phase 2: Clone the repository and check API keys

1. Check whether the current directory is already a checkout of `zenml-io/kitaru-evals-in-the-wild`. If not, clone it into a clean subfolder:
   ```bash
   git clone https://github.com/zenml-io/kitaru-evals-in-the-wild.git
   cd kitaru-evals-in-the-wild
   ```
2. Open `cases/<case-slug>/RUN.md` (where `<case-slug>` is the case named in the user's prompt, e.g., `thumbtack-workbench`). Read it completely before running commands.
3. Check whether `OPENAI_API_KEY` and/or `ANTHROPIC_API_KEY` are already set in the shell environment or listed (by variable **name** only) in `.env` at the repo root.
   - Never ask the user to paste an API key into chat. If no key is present yet, tell them to copy `.env.example` to `.env` at the repo root and add `OPENAI_API_KEY` and/or `ANTHROPIC_API_KEY` locally, then reply when saved — or offer the key-free `--mock --no-record` preview.
4. Ask once which run size they want:
   - **Fast live run (recommended default):** small subset (defined in `cases/<case-slug>/RUN.md`, typically 4 examples, ~1–2 minutes, pennies in API spend) recorded end-to-end in Kitaru.
   - **Full live run:** full synthetic dataset matching the case study's `README.md`.
   - **Key-free mock preview:** `--mock --no-record` local dry run only.

## Phase 3: Execute the case study

Follow `cases/<case-slug>/RUN.md` step-by-step:

1. Run `uv sync` inside `cases/<case-slug>/`.
2. Register the case's agent versions and standalone PEP-723 evaluators.
3. **Start a local Kitaru worker with API keys exported in its environment** (hosted Kitaru does not execute custom evaluators or local agent replays server-side; on Kitaru `0.31.0+`, pass `--claim agent --claim evaluator` because agent replay claims are opt-in):
   ```bash
   set -a && source ../../.env && set +a
   uv run kitaru worker start --claim agent --claim evaluator --concurrency 4
   ```
   Run this in the background and record its PID so you can stop it cleanly at the end.
4. Record the baseline sessions, freeze the Cohort (reading `cohort_version.id` directly from the JSON response), create and run the Experiment (`--wait`), and create the human-audit Investigation.
5. **Stop the background Kitaru worker** once the experiment and evaluator tasks settle, and verify it has exited.

## Phase 4: Present results and hand over

1. Show a concise Markdown table comparing baseline vs. candidate metrics from the completed Experiment run (including cost and latency where available).
2. Print direct links into the user's Kitaru workspace UI (`https://cloud.zenml.io` or their workspace URL from `kitaru status`) pointing them to:
   - The **Experiment** comparison drawer (before vs. after scores across every evaluator)
   - A contrasting **Session trace** (baseline vs. candidate)
   - The **Investigation** review queue (human-in-the-loop audit questions)
3. Offer the next step honestly:
   > *"Now that you've seen this evaluation loop running in Kitaru, would you like help applying the same pattern to an agent in one of your own repositories?"*
   If they say yes, use the Kitaru skills installed in Phase 1 (`kitaru-investigation`, `kitaru-replay-experiment`, `kitaru-validate-evaluator`).
