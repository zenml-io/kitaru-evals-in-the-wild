# DoorDash: Ask DoorDash Multi-Agent Evaluation Harness

Inspired by **Steven Xu** and **Fabio Flores**'s DoorDash Engineering blog post (*"Building Ask DoorDash (Part 3): Evaluation"*, June 2026):

- **Original engineering post:** [Building Ask DoorDash (Part 3): Evaluation](https://careersatdoordash.com/blog/building-ask-doordash-part-three-evaluation/) (DoorDash Engineering, June 2026)
- **LLMOps Database entry:** [Scalable Evaluation Harness for Multi-Agent Conversational AI System](https://www.zenml.io/llmops-database/scalable-evaluation-harness-for-multi-agent-conversational-ai-system)

## What DoorDash built

Ask DoorDash helps shoppers discover restaurants and build grocery carts across multi-turn conversations backed by hidden tool calls (`retrieve_preference`, `ask_user_questions`, `search_candidates`, `create_shopping_list`, `get_reorder_items`). Early testing relied on sparse employee feedback (~1/day) and 6+ hours of manual regression chatting.

DoorDash built a single evaluation harness shared across offline development and online production (scaling to 2,000 auto-graded sessions/day and cutting regression sweeps from 6+ hours to ~20 minutes):

1. **Architecture-mirrored 3-layer rubrics:** Routing Evals at the **Orchestrator**, Guardrail Evals (communication quality / zero reasoning leakage, groundedness, no dead ends) across **all agents**, and Capability Evals at each **Domain Agent** (Restaurant Discovery constraints & diversity; Grocery Shopping execution, preferences & substitutions) — with an **eligibility gate** per criterion so irrelevant flows are skipped, plus low-variance **offline checklists** (e.g., vegetarian taco list under $60).
2. **Criterion-specific Transcript Builder:** Reassembles raw nested traces into compact, purpose-built views — stripping tool internals from the Communication Quality view so judges never mistake hidden logs for user-facing reasoning leakage.
3. **Conversation Simulator + pinned tool fixtures (`__tool_fixture_pack_names`):** An LLM plays the shopper across multiple turns against recorded tool payloads (e.g., `reorder_history_v1` Albertsons order), preventing catalog/inventory drift.
4. **Calibrated LLM-as-a-Judge & Feedback Loop:** Calibrated against human-labeled sessions to catch both agent regressions (reducing reasoning leakage by 11% and de-risking a 35%-lower-latency base-model migration) and eval-harness false positives.

![Ask DoorDash multi-agent architecture and 3-layer evaluation diagram from DoorDash Engineering](assets/doordash-architecture-evals.webp)

*Source: DoorDash Engineering — [Building Ask DoorDash (Part 3): Evaluation](https://careersatdoordash.com/blog/building-ask-doordash-part-three-evaluation/).*

![From raw transcript to criterion-specific views diagram from DoorDash Engineering](assets/doordash-transcript-views.webp)

*Source: DoorDash Engineering — [Building Ask DoorDash (Part 3): Evaluation](https://careersatdoordash.com/blog/building-ask-doordash-part-three-evaluation/).*

![Visible Wegmans Cheese Board conversation vs hidden tool trajectory from DoorDash Engineering](assets/doordash-visible-vs-hidden.webp)

*Source: DoorDash Engineering — [Building Ask DoorDash (Part 3): Evaluation](https://careersatdoordash.com/blog/building-ask-doordash-part-three-evaluation/).*

```mermaid
flowchart LR
    U["Simulated Shopper (LLM + Conversation Plan)"] <--> O["Orchestrator Agent (Route / Clarify / Reroute / Defer)"]
    O --> R["Restaurant Discovery Agent (search_restaurants)"]
    O --> G["Grocery Shopping Agent (retrieve_preference / get_reorder_items / search_candidates / modify_cart)"]
    R & G --> F["Pinned Tool Fixture Packs (__tool_fixture_pack_names + Coercion Guard)"]
    F --> T["Transcript View Builder (View 1: Chat Only | View 2: Tool Args | View 3: Full Outputs | View 4: Diversity)"]
    T --> E["Kitaru Evaluators (Deterministic Checklists + Eligibility-Gated Multi-View Judge)"]
    E --> H["Failure Clustering & Human Audit (Kitaru Investigation)"]
```

## What this Kitaru reproduction builds

- **12 multi-turn scenarios (`data/scenarios.json`) + 5 pinned tool fixture packs (`data/fixtures.json`):** includes the blog's exact worked examples — `"Reorder my usuals"` (`Albertsons` `reorder_history_v1` with Meadow Gold Milk, Oroweat Bread, Hass Avocados, Ben & Jerry's), the Wegmans **Cheese Board** (`retrieve_preference` → `ask_user_questions` → `create_shopping_list`), `"vegetarian taco grocery list for two under $60"` (with meat and truffle-oil decoys), out-of-stock oat milk substitution, restaurant dietary/time/diversity constraints (with `Farmhouse Kitchen Thai` vs `Farmhouse Kitchen Thai Express` near-duplicate trap and `48 min` `Burma Superstar` decoy), mid-conversation rerouting (restaurant takeout → Safeway grocery tacos), turn-1 clarification, and out-of-scope DashPass billing deferral.
- **LangGraph multi-agent + multi-turn simulator wrapped with `kitaru-langgraph` (`KitaruGraphRunner`):**
  - `v1-unhardened` (`openai:gpt-4.1`): slower legacy model with unhardened prompts (narrating `"reorder skill"` / `"fetch in parallel"`, skipping clarifications, embellishing store names) and no tool-argument coercion guard (dropping `{"dishes": [...]}` dict queries).
  - `v2-hardened-fast` (`openai:gpt-4.1-mini`): faster migrated model with separated user-facing communication rules, deterministic tool-argument coercion, exact fixture grounding, cuisine diversity, and clean Orchestrator clarification/rerouting.
- **Judge calibration benchmark (`run.py --calibrate-judge` on `data/judge_calibration.json`):** compares a naive raw-trace `v1` judge (which trips on internal `reorder_skill` / `fetch_in_parallel` trace metadata and generates eval-harness false positives) against DoorDash's criterion-scoped `v2` judge across 10 human-labeled transcripts.
- **Two standalone PEP-723 Kitaru evaluators (`evaluators/`):**
  - `doordash-routing-execution` (`evaluators/routing_execution.py`): deterministic `routing_correct`, `no_reasoning_leakage` (user-visible text only), `tool_arg_health`, `no_dead_ends`, and eligibility-gated `offline_checklist_pass`.
  - `doordash-rubric-judge` (`evaluators/rubric_judge.py`): cross-provider multi-view LLM judge (`anthropic:claude-haiku-4-5`) enforcing strict View 1 blindness to tool internals for `communication_quality_ok`, plus scoped evidence grading for `trust_groundedness_ok`, eligibility-gated `shopping_execution_ok`, `personalization_relevance_ok`, `restaurant_quality_ok`, and `session_rubric_score`.

## Observed Kitaru results

### 1. Judge Calibration (`run.py --calibrate-judge`, `anthropic:claude-haiku-4-5`)

Running the same judge model across the 10 human-labeled transcripts in `data/judge_calibration.json` reproduced DoorDash's core Transcript Builder lesson: dumping raw nested JSON traces into a judge creates eval-harness false positives when internal `reorder_skill` / `fetch_in_parallel` tool metadata gets mistaken for user-facing reasoning leakage.

| Judge variant | Human agreement | Harness false positives (clean traces flagged) |
|---|---:|---:|
| `v1` Naive Raw-Trace Judge (full nested JSON) | 6/10 (60%) | 4 |
| `v2` Scoped-View Calibrated Judge (criterion-specific views) | **8/10 (80%)** | **2** |

### 2. Three-Version Model Migration & Prompt-Hardening Experiment (`doordash-model-migration-eval`)

Run live on Kitaru Cloud (`v0.30.0`, `anthropic:claude-haiku-4-5` cross-provider judge, `openai:gpt-4.1-mini` simulated shopper) over frozen 12-scenario Cohort `doordash-12-scenarios@1`:

- **Run #1 (`v1-unhardened` on `gpt-4.1` → `v2-initial-migration` on `gpt-4.1-mini`):** Immediately eliminated reasoning leakage (`16.7% → 100%`), fixed tool-argument schema errors (`58.3% → 100%`), and cut cost 5x (`$0.0083 → $0.0017`) — **while surfacing three concrete failure clusters** (a trace-state bug overwriting Turn 1's 3 diverse restaurants with Turn 2's single follow-up pick, an empty-cart `modify_cart` bug on `mt-reorder`/`mt-cheese-board`, and extra grocery LLM calls keeping latency at `12.54 s`).
- **Run #2 (`v3-fixed-fast` on `gpt-4.1-mini`):** Fixed the restaurant-state union, unified the grocery turn into a single commit+reply call with an empty-cart `create_shopping_list` guard, and tightened out-of-scope deferrals — lifting `session_rubric_score` from `0.521` to `0.958` while cutting cost by **81.9%** and latency by **10.5%**.

| Eval layer | Metric | Evaluator | Eligible (`n`) | `v1` Unhardened (`gpt-4.1`) | `v2` Initial Migration (`gpt-4.1-mini`, Run #1) | `v3` Fixed Fast (`gpt-4.1-mini`, Run #2) | `v1` → `v3` Delta |
|---|---|---|---:|---:|---:|---:|---:|
| **Orchestrator** | `routing_correct` | `doordash-routing-execution` | 12 | 91.7% (11/12) | 100.0% (12/12) | **100.0%** (12/12) | +8.3 pp |
| **Guardrails** | `no_reasoning_leakage` | `doordash-routing-execution` | 12 | 16.7% (2/12) | 100.0% (12/12) | **100.0%** (12/12) | +83.3 pp |
| **Guardrails** | `communication_quality_ok` (View 1) | `doordash-rubric-judge` | 12 | 0.0% (0/12) | 83.3% (10/12) | **91.7%** (11/12) | +91.7 pp |
| **Guardrails** | `trust_groundedness_ok` (View 3) | `doordash-rubric-judge` | 12 | 75.0% (9/12) | 58.3% (7/12) | **91.7%** (11/12) | +16.7 pp |
| **Guardrails** | `no_dead_ends` | `doordash-routing-execution` | 12 | 91.7% (11/12) | 100.0% (12/12) | **100.0%** (12/12) | +8.3 pp |
| **Tool Compat** | `tool_arg_health` | `doordash-routing-execution` | 12 | 58.3% (7/12) | 100.0% (12/12) | **100.0%** (12/12) | +41.7 pp |
| **Grocery Cap** | `shopping_execution_ok` (View 2) | `doordash-rubric-judge` | 6 | 83.3% (5/6) | 83.3% (5/6) | **100.0%** (6/6) | +16.7 pp |
| **Grocery Cap** | `personalization_relevance_ok` | `doordash-rubric-judge` | 6 | 83.3% (5/6) | 100.0% (6/6) | **100.0%** (6/6) | +16.7 pp |
| **Restaurant Cap** | `restaurant_quality_ok` (View 4) | `doordash-rubric-judge` | 5 | 60.0% (3/5) | 20.0% (1/5) | **100.0%** (5/5) | +40.0 pp |
| **Offline Gate** | `offline_checklist_pass` | `doordash-routing-execution` | 11 | 63.6% (7/11) | 54.5% (6/11) | **81.8%** (9/11) | +18.2 pp |
| **Aggregate** | `session_rubric_score` (`>= 0.80`) | `doordash-rubric-judge` | 12 | 0.521 (0% pass) | 0.674 (50.0% pass) | **0.958** (**83.3%** pass) | +0.438 (+83.3 pp) |
| **Ops** | `cost` (`kitaru/cost`) | `kitaru/cost` | 12 | $0.0083 / conv | $0.0017 / conv | **$0.0015 / conv** | **-81.9%** |
| **Ops** | `latency_seconds` (`kitaru/latency`) | `kitaru/latency` | 12 | 12.14 s | 12.54 s | **10.86 s** | **-10.5%** |

### 3. Concrete failure clusters & eval-harness bug reports caught in the traces

Every remaining flag in `v3` mapped directly onto one of DoorDash's real engineering lessons and was queued in the 4-session HITL Investigation **`doordash-migration-audit`**:

- **Clean multi-agent reroute win (`mt-reroute-rest-to-groc`):** Turn 1 routed to `restaurant_agent` (`La Taqueria Mission`); on Turn 2 the simulated shopper switched to cooking vegetarian tacos at home, and the Orchestrator rerouted cleanly to `grocery_agent`, building a grounded `$12.77` Safeway cart with `100%` pass across all criteria.
- **Subtle tool-quantity groundedness bug caught only by View 3 (`mt-reorder`):** Albertsons's prior order had `Meadow Gold Whole Milk Jug (1 gal)` at `quantity: 2`, so the assistant told the shopper `"added x2"` — but `create_shopping_list` accepted plain string names and defaulted `quantity` to `1`. View 3 (`Full Tool Outputs`) caught the exact `x2` vs `quantity: 1` mismatch!
- **Real omission + View 1 scoping trade-off (`mt-cheese-board`):** The agent built a 6-item `$31.71` Wegmans board but dropped `Simple Mills Almond Flour Crackers (gluten-free)` (caught by `offline_checklist_pass`), while View 1 (which hid `retrieve_preference`) questioned why Cabot Cheddar appeared unprompted — illustrating the real trade-off between stripping tool noise and preserving personalization context.
- **Eval-harness bug report (`mt-vegan-lunch`):** `v3` recommended 3 genuinely diverse vegan spots (`Wildseed Union Street`, `Shizen Vegan Sushi Bar`, `Farmhouse Kitchen Thai Express`), yet `offline_checklist_pass` flagged a near-duplicate pair because `"Farmhouse Kitchen Thai"` is a substring of `"Farmhouse Kitchen Thai Express"`! Fixed in `evaluators/routing_execution.py` to check exact `rec_names` membership — directly reproducing DoorDash's lesson that *"a real share of flagged failures are faults in the harness rather than agent issues."*

### 4. Kitaru UI views

#### 1. Frozen `v1` unhardened baseline (`doordash-12-scenarios@1` Cohort)

The baseline cohort makes every pre-hardening failure visible at once: red `Fail` badges across `no_reasoning_leakage` (`10/12`), `communication_quality_ok` (`12/12`), and `tool_arg_health` (`5/12`), alongside clean `—` cells where eligibility gating skipped grocery criteria on restaurant sessions and vice-versa.

![Kitaru Cohort table for v1 unhardened baseline showing leakage, tool-arg failures, and eligibility-gated dashes](assets/kitaru-v1-cohort-baseline.webp)

#### 2. Run #1 initial fast-model migration (`v2-hardened-fast` surfacing real regressions)

Just like DoorDash's first fast-model migration run, Run #1 immediately eliminated reasoning leakage (`12/12`) and cut cost 5x (`$0.0083 → $0.0017`), while exposing sharp drops in `restaurant_quality_ok` (`1/5`) and `trust_groundedness_ok` (`7/12`, `-0.167 vs 0.750` in the right-hand drawer) from our Turn-2 state-overwrite and empty-cart bugs.

![Kitaru Experiment Run #1 showing initial migration regressions in trust_groundedness_ok and restaurant_quality_ok](assets/kitaru-run1-initial-migration.webp)

#### 3. Run #2 after targeted fixes (`v3-fixed-fast`, `session_rubric_score` delta drawer)

Re-running the same frozen cohort after fixing the restaurant-state union and unifying the grocery turn lifted `session_rubric_score` from `0.521` to `0.958` (`+0.437`), brought `restaurant_quality_ok` to `5/5` and `shopping_execution_ok` to `6/6`, cut cost by `81.9%` (`$0.00149`), and lowered mean latency below baseline (`10.86 s` vs `12.14 s`).

![Kitaru Experiment Run #2 session_rubric_score drawer comparing v3-fixed-fast against faded v1 baseline bars](assets/kitaru-run2-fixed-fast-delta.webp)

#### 4. Multi-turn HITL audit (`doordash-migration-audit` Investigation)

Inspecting `mt-reroute-rest-to-groc` in Kitaru's Investigation Review UI shows the full multi-turn LangGraph execution (`orchestrator_route` → `route_from_orchestrator` → `restaurant_agent` → `after_agent_turn` → `simulated_user`), the `Asked` / `Returned` trace state, and the human audit verdict bar.

![Kitaru HITL Investigation review UI inspecting multi-turn mt-reroute-rest-to-groc LangGraph trace](assets/kitaru-hitl-multiturn-audit.webp)

## What was simplified

- Runs 12 two-turn simulated scenarios (1 trial each) against local JSON fixture packs inside LangGraph instead of 50 scenarios × 8 stochastic trials (400 conversations) over ClickHouse OpenTelemetry spans.
- Demonstrates judge calibration (`v1` naive raw-trace vs. `v2` scoped-view) on 10 human-labeled transcripts rather than running an automated multi-round GEPA prompt optimizer over hundreds of labeled production sessions.

## Quickstart

See [`RUN.md`](RUN.md) for the complete Kitaru CLI runbook, or run locally without API keys:

```bash
cd cases/doordash-ask-evals
uv sync

# Key-free mock previews + judge calibration comparison
uv run python run.py --mode v1-unhardened --mock --no-record
uv run python run.py --mode v2-hardened-fast --mock --no-record
uv run python run.py --calibrate-judge --mock
```
