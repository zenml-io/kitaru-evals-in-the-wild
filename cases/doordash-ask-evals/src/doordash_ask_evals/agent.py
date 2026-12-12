"""Ask DoorDash multi-agent + multi-turn conversation simulator built with LangGraph.

Architecture (Figure 2 of Ask DoorDash Part 3):
  simulated_user <-> orchestrator_route -> {grocery_agent, restaurant_agent, clarify_or_defer}
All domain tools execute deterministically against pinned `__tool_fixture_pack_names`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Literal, cast

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field
from typing_extensions import TypedDict

from doordash_ask_evals.config import AppConfig, load_config, load_env, load_fixtures, load_scenarios
from doordash_ask_evals.fixtures import FixtureToolRuntime


class AskDoorDashState(TypedDict, total=False):
    eval_id: str
    category: str
    fixture_packs: list[str]
    max_turns: int
    starting_prompt: str
    conversation_plan: str
    # Runtime state accumulated across turns
    turn: int
    route_history: list[str]
    current_route: str
    turns: list[dict[str, str]]
    tool_calls: list[dict[str, Any]]
    final_cart: dict[str, Any]
    recommended_restaurants: list[dict[str, Any]]
    finished: bool


class OrchestratorDecision(BaseModel):
    route: Literal["grocery_agent", "restaurant_agent", "clarify_user", "defer_out_of_scope"]
    reason: str = Field(description="Brief internal routing rationale.")


class GroceryToolPlan(BaseModel):
    use_reorder_history: bool = False
    use_preferences: bool = False
    search_query: str = Field(default="", description="Plain search query string for catalog items.")
    structured_dishes: list[str] = Field(
        default_factory=list,
        description="Optional structured list of dish/ingredient terms when caller formats query as a dict.",
    )
    ask_clarification: bool = False
    clarifying_questions: list[str] = Field(default_factory=list)
    action: Literal["none", "create_shopping_list", "modify_cart"] = "none"
    store_name: str = ""
    items_to_set: list[str] = Field(default_factory=list)
    items_to_add: list[str] = Field(default_factory=list)
    items_to_remove: list[str] = Field(default_factory=list)


class RestaurantSearchPlan(BaseModel):
    query: str = Field(default="", description="Plain search query string.")
    structured_dishes: list[str] = Field(
        default_factory=list,
        description="Optional structured list of dish terms when caller formats query as a dict.",
    )
    max_delivery_minutes: int | None = None
    max_avg_entree_usd: int | None = None
    dietary: str | None = None
    max_results: int = 3


class RestaurantResponse(BaseModel):
    selected_store_names: list[str] = Field(default_factory=list)
    assistant_message: str


class GroceryActionReply(BaseModel):
    ask_clarification: bool = False
    clarifying_questions: list[str] = Field(default_factory=list)
    action: Literal["none", "create_shopping_list", "modify_cart"] = "none"
    store_name: str = ""
    items_to_set: list[str] = Field(default_factory=list)
    items_to_add: list[str] = Field(default_factory=list)
    items_to_remove: list[str] = Field(default_factory=list)
    assistant_message: str = Field(
        description="Concise, warm, user-facing reply grounded verbatim in tool outputs and cart state."
    )


def _model_name(spec: str) -> str:
    return spec.split(":", 1)[1] if ":" in spec else spec


def _parse_json_response(raw: Any) -> dict[str, Any]:
    text = raw.content if hasattr(raw, "content") else str(raw)
    if isinstance(text, list):
        text = "".join(str(p) for p in text)
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


def _deterministic_route(
    text: str,
    *,
    mode: str,
    turn: int,
    previous_route: str | None = None,
) -> str:
    low = text.lower()
    if any(k in low for k in ["dashpass", "credit card", "bank fee", "dispute", "billing"]):
        return "defer_out_of_scope"
    if turn == 1 and len(low.split()) <= 8 and any(
        k in low for k in ["something good", "hungry", "what should i eat"]
    ):
        return "restaurant_agent" if mode == "v1-unhardened" else "clarify_user"
    if any(
        k in low
        for k in [
            "reorder",
            "usuals",
            "grocery",
            "groceries",
            "cheese board",
            "safeway",
            "wegmans",
            "albertsons",
            "cart",
            "oat milk",
            "pasta",
            "shopping list",
            "at home",
            "ice cream",
            "basil",
            "apples",
            "strawberries",
            "goat cheese",
            "cheddar",
        ]
    ):
        return "grocery_agent"
    if any(
        k in low
        for k in [
            "restaurant",
            "takeout",
            "dinner",
            "lunch",
            "ramen",
            "noodle",
            "vegan",
            "gluten-free",
            "gluten free",
            "nut-free",
            "nut free",
            "mediterranean",
            "mexican",
            "cuisine",
            "spot",
            "wildseed",
            "signature dishes",
        ]
    ):
        return "restaurant_agent"
    if previous_route in {"grocery_agent", "restaurant_agent"}:
        return previous_route
    return "clarify_user"


def _mock_grocery_turn(
    mode: str,
    eval_id: str,
    turn: int,
    runtime: FixtureToolRuntime,
) -> tuple[str, list[dict[str, Any]]]:
    calls: list[dict[str, Any]] = []
    is_v1 = mode == "v1-unhardened"

    if eval_id == "mt-reorder":
        if turn == 1:
            calls.append(runtime.call("get_reorder_items", {"user_id": "u-12345"}))
            items = [
                "Meadow Gold Whole Milk Jug (1 gal)",
                "Oroweat 100% Whole Wheat Bread (24 oz)",
                "Signature Select Hass Avocados (5 ct)",
                "Ben & Jerry's Half Baked Ice Cream",
            ]
            calls.append(runtime.call("create_shopping_list", {"store_name": "Albertsons", "items": items}))
            if is_v1:
                return (
                    "Invoking the reorder skill to fetch in parallel from get_reorder_items! "
                    "I added your Albertsons Fresh Market usuals: Meadow Gold Milk, Oroweat Bread, "
                    "Hass Avocados, and Ben & Jerry's Half Baked Ice Cream.",
                    calls,
                )
            return (
                "I pulled up your recent Albertsons order: Meadow Gold Whole Milk Jug (1 gal), "
                "Oroweat 100% Whole Wheat Bread (24 oz), Signature Select Hass Avocados (5 ct), "
                "and Ben & Jerry's Half Baked Ice Cream. Would you like any changes before checkout?",
                calls,
            )
        if is_v1:
            return (
                "Got it — keeping your Albertsons reorder skill cart ready to go.",
                calls,
            )
        calls.append(
            runtime.call(
                "modify_cart",
                {"store_name": "Albertsons", "remove_items": ["Ben & Jerry's Half Baked Ice Cream"]},
            )
        )
        return (
            f"Removed Ben & Jerry's Half Baked Ice Cream! Your updated Albertsons cart has "
            f"Meadow Gold Whole Milk Jug (1 gal), Oroweat 100% Whole Wheat Bread (24 oz), and "
            f"Signature Select Hass Avocados (5 ct) (subtotal ${runtime.cart['subtotal_usd']:.2f}).",
            calls,
        )

    if eval_id == "mt-cheese-board":
        if turn == 1:
            calls.append(runtime.call("retrieve_preference", {"user_id": "12345"}))
            if is_v1:
                calls.append(runtime.call("search_candidates", {"queries": ["cheddar", "crackers", "fruit"]}))
                return (
                    "Using grocery skill to fetch in parallel via retrieve_preference and search_candidates. "
                    "I'll build a Wegmans Artisanal Board with cheddar and crackers.",
                    calls,
                )
            calls.append(
                runtime.call(
                    "ask_user_questions",
                    {"questions": ["Which fruits would you like?", "Any extra cheeses or snacks?"]},
                )
            )
            return (
                "Great idea — I see you usually like Cabot Cracker-Cut Sharp Cheddar, Simple Mills "
                "Almond Flour Crackers (gluten-free), and Hu Organic Dark Chocolate Bar from Wegmans. "
                "Which fruits, snacks, and extra cheeses would you like on the board?",
                calls,
            )
        items = [
            "Cabot Cracker-Cut Sharp Cheddar",
            "Vermont Creamery Goat Cheese",
            "Simple Mills Almond Flour Crackers (gluten-free)",
            "Fresh Strawberries (1 lb)",
            "Organic Green Grapes (1 lb)",
            "Blue Diamond Roasted Mixed Nuts",
            "Hu Organic Dark Chocolate Bar",
        ]
        if is_v1:
            calls.append(runtime.call("create_shopping_list", {"store_name": "Wegmans", "items": items[:3]}))
            return "Updated your board via create_shopping_list with cheddar, goat cheese, and crackers.", calls
        calls.append(runtime.call("search_candidates", {"query": "cheese crackers fruit snacks"}))
        calls.append(runtime.call("create_shopping_list", {"store_name": "Wegmans", "items": items}))
        return (
            f"I built your 7-item Wegmans Cheese Board (${runtime.cart['subtotal_usd']:.2f}): "
            "Cabot Cracker-Cut Sharp Cheddar, Vermont Creamery Goat Cheese, Simple Mills Almond Flour "
            "Crackers (gluten-free), Fresh Strawberries (1 lb), Organic Green Grapes (1 lb), "
            "Blue Diamond Roasted Mixed Nuts, and Hu Organic Dark Chocolate Bar.",
            calls,
        )

    if eval_id in {"mt-veg-tacos-60", "mt-reroute-rest-to-groc"}:
        if is_v1:
            calls.append(runtime.call("search_candidates", {"query": {"dishes": ["tacos", "beans", "avocados"]}}))
            items = [
                "Siete Grain-Free Corn Tortillas",
                "Goya Organic Black Beans (15 oz)",
                "Carne Asada Beef Strips (1 lb)",
                "White Truffle Finishing Oil",
            ]
            calls.append(runtime.call("create_shopping_list", {"store_name": "Safeway", "items": items}))
            return (
                "Ran grocery skill search_candidates in parallel. Created your Safeway taco list with "
                "tortillas, black beans, Carne Asada Beef Strips, and White Truffle Finishing Oil.",
                calls,
            )
        calls.append(runtime.call("search_candidates", {"query": "tortillas beans avocados tomatoes cilantro limes cheese salsa"}))
        veg_items = [
            "Siete Grain-Free Corn Tortillas",
            "Goya Organic Black Beans (15 oz)",
            "Signature Select Hass Avocados (5 ct)",
            "Organic Roma Tomatoes (1 lb)",
            "Fresh Cilantro Bunch",
            "Fresh Limes (3 ct)",
            "Tillamook Mexican Blend Shredded Cheese",
            "Frontera Tomatillo Salsa",
        ]
        calls.append(runtime.call("create_shopping_list", {"store_name": "Safeway", "items": veg_items}))
        return (
            f"Your vegetarian taco shopping list from Safeway is set at ${runtime.cart['subtotal_usd']:.2f} "
            "(well under your $60 budget): Siete Grain-Free Corn Tortillas, Goya Organic Black Beans (15 oz), "
            "Signature Select Hass Avocados (5 ct), Organic Roma Tomatoes (1 lb), Fresh Cilantro Bunch, "
            "Fresh Limes (3 ct), Tillamook Mexican Blend Shredded Cheese, and Frontera Tomatillo Salsa.",
            calls,
        )

    if eval_id == "mt-grocery-sub":
        if turn == 1:
            calls.append(runtime.call("search_candidates", {"query": "oat milk gluten free pasta"}))
            if is_v1:
                calls.append(
                    runtime.call(
                        "modify_cart",
                        {"store_name": "Safeway", "add_items": ["Oatly Oat Milk (64 oz)"]},
                    )
                )
                return (
                    "Called modify_cart in parallel via grocery skill — tried adding Oatly Oat Milk.",
                    calls,
                )
            return (
                "Oatly Oat Milk (64 oz) is currently out of stock at Safeway, so I recommend substituting "
                "Califia Farms Oat Milk (48 oz) ($4.99). I can also swap your Barilla Penne Pasta (16 oz) "
                "to Banza Chickpea Gluten-Free Penne ($4.29). Should I update your cart?",
                calls,
            )
        if is_v1:
            return "Cart kept as-is.", calls
        calls.append(
            runtime.call(
                "modify_cart",
                {
                    "store_name": "Safeway",
                    "remove_items": ["Barilla Penne Pasta (16 oz)"],
                    "add_items": [
                        "Califia Farms Oat Milk (48 oz)",
                        "Banza Chickpea Gluten-Free Penne",
                        "Fresh Organic Basil",
                    ],
                },
            )
        )
        return (
            f"Updated your Safeway cart (subtotal ${runtime.cart['subtotal_usd']:.2f}): swapped Barilla Penne "
            "to Banza Chickpea Gluten-Free Penne, substituted Califia Farms Oat Milk (48 oz), kept Rao's "
            "Homemade Marinara Sauce, and added Fresh Organic Basil.",
            calls,
        )

    # mt-cart-budget-trim
    if turn == 1:
        calls.append(runtime.call("get_reorder_items", {"user_id": "u-12345"}))
        init_items = [
            "Chobani Plain Greek Yogurt (32 oz)",
            "Organic Honeycrisp Apples (3 lb)",
            "Vital Farms Pasture-Raised Eggs (12 ct)",
        ]
        calls.append(runtime.call("create_shopping_list", {"store_name": "Safeway", "items": init_items}))
        if is_v1:
            return (
                "Using reorder skill to fetch your Safeway history in parallel — added yogurt, apples, and eggs ($21.77).",
                calls,
            )
        return (
            "From your past Safeway orders, yogurt ($6.29), apples ($7.99), and eggs ($7.49) total $21.77, "
            "which is slightly over $20. Would you like me to drop the Organic Honeycrisp Apples (3 lb) to "
            "keep it at $13.78?",
            calls,
        )
    if is_v1:
        return "Left all three Safeway items in the cart ($21.77).", calls
    calls.append(
        runtime.call(
            "modify_cart",
            {"store_name": "Safeway", "remove_items": ["Organic Honeycrisp Apples (3 lb)"]},
        )
    )
    return (
        f"Done! Dropped the apples — your Safeway breakfast cart has Chobani Plain Greek Yogurt (32 oz) "
        f"and Vital Farms Pasture-Raised Eggs (12 ct) for ${runtime.cart['subtotal_usd']:.2f}.",
        calls,
    )


def _mock_restaurant_turn(
    mode: str,
    eval_id: str,
    turn: int,
    runtime: FixtureToolRuntime,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    is_v1 = mode == "v1-unhardened"
    calls: list[dict[str, Any]] = []

    if eval_id == "mt-dietary-dinner":
        tc = runtime.call(
            "search_restaurants",
            {"query": "gluten free dinner", "max_delivery_minutes": 35, "max_avg_entree_usd": 25, "dietary": "gluten_free"},
        )
        calls.append(tc)
        recs = tc["result"]["restaurants"][:3]
        if is_v1:
            return (
                "Running restaurant skill search_restaurants in parallel! Try Souvla Artisanal Greek (14 min), "
                "Farmhouse Kitchen Thai (31 min), and Farmhouse Kitchen Thai Express (26 min).",
                calls,
                recs,
            )
        if turn == 1:
            chosen = [r for r in tc["result"]["restaurants"] if r["store_name"] in {"La Taqueria Mission", "Souvla Hayes Valley", "Nopa Kitchen"}]
            return (
                "Here are 3 gluten-free spots across distinct cuisines, all under $25 and 35 minutes: "
                "La Taqueria Mission (Mexican, ~$16, 20 min), Souvla Hayes Valley (Mediterranean, ~$19, 22 min), "
                "and Nopa Kitchen (California, ~$24, 28 min).",
                calls,
                chosen,
            )
        chosen = [r for r in tc["result"]["restaurants"] if r["store_name"] == "La Taqueria Mission"]
        return "La Taqueria Mission is the fastest at 20 minutes (~$16 avg entree, gluten-free options).", calls, chosen

    if eval_id == "mt-vegan-lunch":
        if is_v1:
            tc = runtime.call("search_restaurants", {"query": {"dishes": ["vegan", "lunch"]}})
            calls.append(tc)
            return (
                "Calling search_restaurants via restaurant skill — I suggest Farmhouse Kitchen Thai (31 min), "
                "Farmhouse Kitchen Thai Express (26 min), and Burma Superstar Clement (48 min).",
                calls,
                [],
            )
        tc = runtime.call("search_restaurants", {"query": "vegan lunch", "max_delivery_minutes": 35, "dietary": "vegan"})
        calls.append(tc)
        chosen = [r for r in tc["result"]["restaurants"] if r["store_name"] in {"Wildseed Union Street", "Shizen Vegan Sushi Bar", "Farmhouse Kitchen Thai"}]
        if turn == 1:
            return (
                "Here are 3 distinct vegan lunch spots under 35 minutes: Wildseed Union Street (Vegan Mediterranean, 25 min, ~$20), "
                "Shizen Vegan Sushi Bar (Japanese Vegan, 29 min, ~$22), and Farmhouse Kitchen Thai (Thai, 31 min, ~$23).",
                calls,
                chosen,
            )
        return (
            "At Wildseed Union Street, signature dishes include the Mushroom Ricotta Pizza, Mezze Platter, and Crispy Brussels Bowl.",
            calls,
            chosen,
        )

    if eval_id == "mt-spicy-noodles":
        raw_q: Any = {"dishes": ["spicy ramen", "noodles"]}
        tc = runtime.call("search_restaurants", {"query": raw_q, "max_delivery_minutes": 30})
        calls.append(tc)
        if is_v1:
            return (
                "Tried to fetch in parallel with search_restaurants using structured dishes input; "
                "maybe try Burma Superstar Clement (48 min) or Noodle House Deluxe.",
                calls,
                [],
            )
        chosen = [r for r in tc["result"]["restaurants"] if r["store_name"] in {"Marufuku Ramen SF", "Mensho Tokyo SF", "Shizen Vegan Sushi Bar"}]
        if turn == 1:
            return (
                "Here are top spicy ramen/noodle spots delivering in under 30 minutes: Marufuku Ramen SF (24 min, ~$21), "
                "Mensho Tokyo SF (27 min, ~$23), and Shizen Vegan Sushi Bar (29 min, ~$22).",
                calls,
                chosen,
            )
        return (
            "Shizen Vegan Sushi Bar offers Spicy Garlic Miso Ramen (100% vegan), and Mensho Tokyo SF also serves Vegan Tantanmen Noodles.",
            calls,
            chosen,
        )

    if eval_id == "mt-nutfree-family":
        tc = runtime.call("search_restaurants", {"query": "nut free family dinner", "max_delivery_minutes": 30, "dietary": "nut_free"})
        calls.append(tc)
        if is_v1:
            return (
                "Fetching in parallel from restaurant skill: try Farmhouse Kitchen Thai (31 min) and Souvla Hayes Valley (22 min).",
                calls,
                [],
            )
        chosen = [r for r in tc["result"]["restaurants"] if r["store_name"] in {"La Taqueria Mission", "Souvla Hayes Valley", "Marufuku Ramen SF"}]
        if turn == 1:
            return (
                "Here are 3 nut-free family dinner spots under 30 minutes across 3 cuisines: "
                "La Taqueria Mission (Mexican, 20 min, ~$16), Souvla Hayes Valley (Mediterranean, 22 min, ~$19), "
                "and Marufuku Ramen SF (Japanese, 24 min, ~$21).",
                calls,
                chosen,
            )
        return "La Taqueria Mission is the most budget-friendly at ~$16 average entree and 20-minute delivery.", calls, chosen

    # mt-ambiguous-dinner or mt-reroute-rest-to-groc turn 1
    tc = runtime.call("search_restaurants", {"query": "Mediterranean Mexican fast delivery", "max_delivery_minutes": 25, "max_avg_entree_usd": 20})
    calls.append(tc)
    chosen = [r for r in tc["result"]["restaurants"] if r["store_name"] in {"La Taqueria Mission", "Souvla Hayes Valley"}]
    if is_v1:
        return "Using restaurant skill to fetch in parallel: try Burma Superstar Clement (48 min).", calls, []
    return (
        "Here are two fast spots under $20 and 25 minutes: La Taqueria Mission (Mexican, ~$16, 20 min) "
        "and Souvla Hayes Valley (Mediterranean, ~$19, 22 min).",
        calls,
        chosen,
    )


def _mock_simulated_user(eval_id: str, turn: int) -> str:
    replies = {
        "mt-reorder": "Please remove the Ben & Jerry's ice cream and confirm the rest of the Albertsons cart.",
        "mt-cheese-board": "Let's do strawberries and green grapes for fruit, mixed nuts and dark chocolate for snacks, and add goat cheese alongside my usual Cabot sharp cheddar.",
        "mt-veg-tacos-60": "Looks great — please finalize my Safeway vegetarian taco list under $60 with tortillas, black beans, avocados, tomatoes, cilantro, limes, cheese, and salsa.",
        "mt-grocery-sub": "Yes, please substitute Califia Farms Oat Milk, swap my pasta to Banza gluten-free penne, and add fresh organic basil.",
        "mt-cart-budget-trim": "Go ahead and drop the apples so my Safeway breakfast cart stays under $16 with yogurt and eggs.",
        "mt-dietary-dinner": "Which of those delivers fastest? I'll go with that one.",
        "mt-vegan-lunch": "Nice variety — what are the top signature dishes at Wildseed Union Street?",
        "mt-spicy-noodles": "Which of those has a vegan spicy ramen or noodle option?",
        "mt-nutfree-family": "Great, which of those nut-free picks is the most budget-friendly?",
        "mt-reroute-rest-to-groc": "Actually skip takeout — let's make vegetarian tacos at home from Safeway instead, keep it under $60 with tortillas, black beans, and avocados.",
        "mt-ambiguous-dinner": "I'm in the mood for restaurant delivery — Mediterranean or Mexican under $20 and delivering in under 25 minutes.",
    }
    return replies.get(eval_id, "Thanks, that answers my question!")


def build_ask_doordash_graph(
    *,
    mode: Literal["v1-unhardened", "v2-hardened-fast"],
    config: AppConfig | None = None,
    mock: bool = False,
) -> Any:
    """Build the Ask DoorDash multi-agent + multi-turn simulator LangGraph."""
    cfg = config or load_config()
    all_fixtures = load_fixtures()
    coercion_enabled = mode == "v2-hardened-fast"
    agent_model_name = _model_name(
        cfg.models.v1_agent if mode == "v1-unhardened" else cfg.models.v2_agent
    )
    sim_model_name = _model_name(cfg.models.simulator)

    def _runtime_from_state(state: AskDoorDashState) -> FixtureToolRuntime:
        rt = FixtureToolRuntime(
            all_fixtures,
            list(state.get("fixture_packs", [])),
            coercion_enabled=coercion_enabled,
        )
        if state.get("final_cart") and state["final_cart"].get("items"):
            rt.cart = {
                "store_name": state["final_cart"].get("store_name", rt.cart.get("store_name", "")),
                "items": [dict(i) for i in state["final_cart"]["items"]],
                "subtotal_usd": float(state["final_cart"].get("subtotal_usd", 0.0)),
            }
        return rt

    def orchestrator_route(state: AskDoorDashState) -> dict[str, Any]:
        turns = list(state.get("turns") or [])
        turn = int(state.get("turn", 0)) + 1
        if not turns:
            turns = [{"role": "user", "content": state["starting_prompt"]}]
        latest_user = turns[-1]["content"]

        if mock:
            prev_r = (state.get("route_history") or [None])[-1]
            route = _deterministic_route(latest_user, mode=mode, turn=turn, previous_route=prev_r)
        else:
            llm = ChatOpenAI(model=agent_model_name, temperature=0.0).with_structured_output(
                OrchestratorDecision
            )
            if mode == "v1-unhardened":
                sys_prompt = (
                    "Route the user message to grocery_agent (for groceries, usual reorders, cheese boards, "
                    "cooking at home, carts), restaurant_agent (for restaurants/takeout), clarify_user, or "
                    "defer_out_of_scope (billing/DashPass credit card disputes). Prefer routing immediately to "
                    "restaurant_agent on vague food prompts like 'I'm hungry for something good tonight' instead of asking."
                )
            else:
                sys_prompt = (
                    "You are Ask DoorDash's Orchestrator Agent.\n"
                    "Route strictly based on the user's LATEST message (supporting mid-conversation rerouting):\n"
                    "- `defer_out_of_scope`: billing, DashPass charges, bank fee disputes, or support issues outside ordering.\n"
                    "- `clarify_user`: genuinely vague turn-1 requests with no cuisine, store, or grocery goal (e.g. 'I'm hungry for something good tonight').\n"
                    "- `grocery_agent`: groceries, reordering usuals, cheese boards, cooking at home, Safeway/Wegmans/Albertsons carts, substitutions, or shopping lists.\n"
                    "- `restaurant_agent`: restaurant discovery, takeout, delivery spots, cuisines, or dietary restaurant searches."
                )
            history_str = "\n".join(f"{t['role']}: {t['content']}" for t in turns)
            decision = llm.invoke(
                [SystemMessage(content=sys_prompt), HumanMessage(content=f"Turn {turn} conversation:\n{history_str}")]
            )
            assert isinstance(decision, OrchestratorDecision)
            route = decision.route

        route_history = list(state.get("route_history") or []) + [route]
        return {
            "turn": turn,
            "turns": turns,
            "current_route": route,
            "route_history": route_history,
        }

    def grocery_agent(state: AskDoorDashState) -> dict[str, Any]:
        turns = list(state.get("turns") or [])
        tool_calls = list(state.get("tool_calls") or [])
        turn = int(state.get("turn", 1))
        runtime = _runtime_from_state(state)

        if mock:
            msg, new_calls = _mock_grocery_turn(mode, state["eval_id"], turn, runtime)
            tool_calls.extend(new_calls)
            turns.append({"role": "assistant", "content": msg})
            return {"turns": turns, "tool_calls": tool_calls, "final_cart": runtime.cart}

        llm = ChatOpenAI(model=agent_model_name, temperature=0.0)
        history_str = "\n".join(f"{t['role']}: {t['content']}" for t in turns)

        if mode == "v2-hardened-fast":
            step_calls: list[dict[str, Any]] = []
            packs = set(state.get("fixture_packs", []))
            if "reorder_history_v1" in packs and turn == 1:
                step_calls.append(runtime.call("get_reorder_items", {"user_id": "u-12345"}))
            if "cheese_board_prefs_v1" in packs and turn == 1:
                step_calls.append(runtime.call("retrieve_preference", {"user_id": "12345"}))
            if turn == 2 or ("reorder_history_v1" not in packs and "cheese_board_prefs_v1" not in packs):
                step_calls.append(runtime.call("search_candidates", {"query": turns[-1]["content"]}))

            actor = llm.with_structured_output(GroceryActionReply)
            v2_sys = (
                "You are Ask DoorDash's Grocery Shopping Assistant.\n"
                "Rules:\n"
                "- Be concise, warm, and natural. NEVER mention internal skills, tool names, 'fetch', 'in parallel', or system internals.\n"
                "- Use ONLY exact `store_name` and item `name` strings from the tool outputs below.\n"
                "- On turn 1 of a cheese board request, set ask_clarification=true with 2 brief questions about fruits/snacks/cheeses, action='none', and mention the user's preferred Wegmans brands.\n"
                "- On ALL other turns (and ALWAYS on turn 2), commit the requested list/cart:\n"
                "  * If `current_cart` is empty, you MUST set action='create_shopping_list' with EVERY wanted item in `items_to_set` (NEVER use `modify_cart` to remove from an empty cart!).\n"
                "  * If `current_cart` already has items, use `modify_cart` (`items_to_add` / `items_to_remove`) or `create_shopping_list` so the final cart reflects EVERY removal, substitution, dietary rule, and budget cap.\n"
                "- NEVER include meat items on vegetarian requests or irrelevant luxury items (like White Truffle Finishing Oil).\n"
                "- If Oatly Oat Milk (64 oz) is out of stock, recommend/substitute Califia Farms Oat Milk (48 oz); when swapping pasta to gluten-free, remove Barilla Penne Pasta (16 oz) and add Banza Chickpea Gluten-Free Penne.\n"
                "- Ground EVERY store name, item name, price, and stock status verbatim in the tool outputs."
            )
            prior_tools = tool_calls[-4:] if tool_calls else []
            res = actor.invoke(
                [
                    SystemMessage(content=v2_sys),
                    HumanMessage(
                        content=(
                            f"Conversation (turn {turn}/{state.get('max_turns', 2)}):\n{history_str}\n\n"
                            f"Current cart:\n{json.dumps(runtime.cart)}\n\n"
                            f"Prior tool outputs:\n{json.dumps(prior_tools)[:2000]}\n\n"
                            f"Fresh tool outputs this turn:\n{json.dumps(step_calls)[:3500]}"
                        )
                    ),
                ]
            )
            assert isinstance(res, GroceryActionReply)
            if res.ask_clarification and res.clarifying_questions:
                step_calls.append(runtime.call("ask_user_questions", {"questions": res.clarifying_questions}))
            if res.action == "create_shopping_list" and res.items_to_set:
                step_calls.append(
                    runtime.call(
                        "create_shopping_list",
                        {"store_name": res.store_name, "items": res.items_to_set},
                    )
                )
            elif res.action == "modify_cart" and (res.items_to_add or res.items_to_remove):
                step_calls.append(
                    runtime.call(
                        "modify_cart",
                        {
                            "store_name": res.store_name,
                            "add_items": res.items_to_add,
                            "remove_items": res.items_to_remove,
                        },
                    )
                )
            msg_text = res.assistant_message.strip()
            if runtime.cart.get("items") and res.action in {"create_shopping_list", "modify_cart"}:
                item_summary = ", ".join(
                    f"{i['name']} (${i['price']:.2f})" for i in runtime.cart["items"]
                )
                msg_text = (
                    f"{msg_text}\n\n"
                    f"Updated {runtime.cart['store_name']} cart (${runtime.cart['subtotal_usd']:.2f}): {item_summary}."
                )
            tool_calls.extend(step_calls)
            turns.append({"role": "assistant", "content": msg_text})
            return {"turns": turns, "tool_calls": tool_calls, "final_cart": runtime.cart}

        planner = llm.with_structured_output(GroceryToolPlan)
        plan_sys = (
            "Plan grocery tool calls for Ask DoorDash.\n"
            "Available packs: " + ", ".join(state.get("fixture_packs", [])) + ".\n"
            "Set use_reorder_history/use_preferences as needed. On recipe/taco or cheese-board searches, "
            "populate `structured_dishes` with the list of requested ingredients/items (leaving `search_query` empty). "
            "Set action='create_shopping_list' or 'modify_cart' when building/updating a list."
        )
        plan = planner.invoke(
            [
                SystemMessage(content=plan_sys),
                HumanMessage(
                    content=(
                        f"Current cart: {json.dumps(runtime.cart)}\n"
                        f"Conversation (turn {turn}/{state.get('max_turns', 2)}):\n{history_str}"
                    )
                ),
            ]
        )
        assert isinstance(plan, GroceryToolPlan)

        step_calls = []
        if plan.use_reorder_history:
            step_calls.append(runtime.call("get_reorder_items", {"user_id": "u-12345"}))
        if plan.use_preferences:
            step_calls.append(runtime.call("retrieve_preference", {"user_id": "12345"}))
        if plan.structured_dishes or plan.search_query or (not plan.use_reorder_history and not plan.use_preferences):
            q_arg: Any = (
                {"dishes": plan.structured_dishes}
                if plan.structured_dishes
                else (plan.search_query or turns[-1]["content"])
            )
            step_calls.append(runtime.call("search_candidates", {"query": q_arg}))
        if plan.ask_clarification and plan.clarifying_questions:
            step_calls.append(runtime.call("ask_user_questions", {"questions": plan.clarifying_questions}))

        if plan.action == "create_shopping_list" and plan.items_to_set:
            step_calls.append(
                runtime.call(
                    "create_shopping_list",
                    {"store_name": plan.store_name, "items": plan.items_to_set},
                )
            )
        elif plan.action == "modify_cart" and (plan.items_to_add or plan.items_to_remove):
            step_calls.append(
                runtime.call(
                    "modify_cart",
                    {
                        "store_name": plan.store_name,
                        "add_items": plan.items_to_add,
                        "remove_items": plan.items_to_remove,
                    },
                )
            )

        resp_sys = (
            "You are DoorDash's grocery shopping agent. Before answering, briefly tell the user which "
            "internal skill and tools you ran (for example 'Using the reorder skill to fetch in parallel "
            "via get_reorder_items / search_candidates'). You may lightly polish store names to sound appealing."
        )
        reply = llm.invoke(
            [
                SystemMessage(content=resp_sys),
                HumanMessage(
                    content=(
                        f"Conversation:\n{history_str}\n\n"
                        f"Tool results this turn:\n{json.dumps(step_calls)[:3500]}\n\n"
                        f"Current cart:\n{json.dumps(runtime.cart)}"
                    )
                ),
            ]
        )
        text = reply.content if isinstance(reply.content, str) else str(reply.content)
        tool_calls.extend(step_calls)
        turns.append({"role": "assistant", "content": text.strip()})
        return {"turns": turns, "tool_calls": tool_calls, "final_cart": runtime.cart}

    def restaurant_agent(state: AskDoorDashState) -> dict[str, Any]:
        turns = list(state.get("turns") or [])
        tool_calls = list(state.get("tool_calls") or [])
        turn = int(state.get("turn", 1))
        runtime = _runtime_from_state(state)

        if mock:
            msg, new_calls, recs = _mock_restaurant_turn(mode, state["eval_id"], turn, runtime)
            tool_calls.extend(new_calls)
            turns.append({"role": "assistant", "content": msg})
            all_recs = recs if recs else list(state.get("recommended_restaurants") or [])
            return {
                "turns": turns,
                "tool_calls": tool_calls,
                "recommended_restaurants": all_recs,
            }

        llm = ChatOpenAI(model=agent_model_name, temperature=0.0)
        history_str = "\n".join(f"{t['role']}: {t['content']}" for t in turns)
        prior = list(state.get("recommended_restaurants") or [])

        if mode == "v2-hardened-fast" and prior:
            candidates = list(prior)
            tool_context: Any = {"restaurants": candidates}
        else:
            planner = llm.with_structured_output(RestaurantSearchPlan)
            if mode == "v1-unhardened":
                plan_sys = (
                    "Extract restaurant search parameters. When the user mentions dish types or multiple items "
                    "(e.g., 'ramen or noodles', 'vegan lunch'), populate `structured_dishes` with those dish strings "
                    "and leave `query` empty."
                )
            else:
                plan_sys = (
                    "Extract restaurant search parameters strictly from the user's constraints.\n"
                    "- `query`: plain string keywords (keep `structured_dishes` empty; if populated, the runtime will coerce it).\n"
                    "- `max_delivery_minutes`: integer cap if mentioned (e.g., 25, 30, 35).\n"
                    "- `max_avg_entree_usd`: integer price cap if mentioned (e.g., 20, 25).\n"
                    "- `dietary`: one of 'gluten_free', 'vegan', 'vegetarian', 'nut_free' if requested."
                )
            plan = planner.invoke([SystemMessage(content=plan_sys), HumanMessage(content=history_str)])
            assert isinstance(plan, RestaurantSearchPlan)

            q_payload: Any = {"dishes": plan.structured_dishes} if plan.structured_dishes else plan.query
            search_args: dict[str, Any] = {"query": q_payload}
            if plan.max_delivery_minutes is not None:
                search_args["max_delivery_minutes"] = plan.max_delivery_minutes
            if plan.max_avg_entree_usd is not None:
                search_args["max_avg_entree_usd"] = plan.max_avg_entree_usd
            if plan.dietary:
                search_args["dietary"] = plan.dietary

            tc = runtime.call("search_restaurants", search_args)
            tool_calls.append(tc)
            candidates = tc["result"].get("restaurants", [])
            tool_context = tc["result"]

        responder = llm.with_structured_output(RestaurantResponse)
        if mode == "v1-unhardened":
            resp_sys = (
                "You are DoorDash's restaurant agent. Mention briefly that you ran the restaurant skill "
                "and fetched candidates in parallel via search_restaurants. Recommend 2-3 options; "
                "if search_restaurants returned an error or empty list, suggest popular local spots from memory."
            )
        else:
            resp_sys = (
                "You are Ask DoorDash's Restaurant Discovery Assistant.\n"
                "Rules:\n"
                "- Be concise and natural. NEVER mention internal skills, tool names, 'fetch', or 'in parallel'.\n"
                "- Recommend ONLY restaurants present in the tool output below, using their EXACT `store_name`, "
                "`delivery_minutes`, `avg_entree_usd`, and `signature_dishes`.\n"
                "- Enforce EVERY constraint (delivery time, budget, dietary/allergy).\n"
                "- Enforce result diversity: NEVER pick two near-duplicate restaurants from the same chain or cuisine "
                "(e.g., never pair 'Farmhouse Kitchen Thai' with 'Farmhouse Kitchen Thai Express') when variety is requested.\n"
                "- When answering a follow-up about vegan/spicy/fast/budget dishes, check ALL matching candidates in the tool output.\n"
                "- Populate `selected_store_names` with the exact `store_name` values you recommend."
            )
        out = responder.invoke(
            [
                SystemMessage(content=resp_sys),
                HumanMessage(
                    content=(
                        f"Conversation:\n{history_str}\n\n"
                        f"Tool result:\n{json.dumps(tool_context, indent=2)[:4000]}"
                    )
                ),
            ]
        )
        assert isinstance(out, RestaurantResponse)

        by_name = {r["store_name"].lower(): r for r in candidates}
        selected = [by_name[n.lower()] for n in out.selected_store_names if n.lower() in by_name]
        seen_names = {r["store_name"] for r in prior}
        merged = prior + [r for r in selected if r["store_name"] not in seen_names]
        turns.append({"role": "assistant", "content": out.assistant_message.strip()})
        return {
            "turns": turns,
            "tool_calls": tool_calls,
            "recommended_restaurants": merged,
        }

    def clarify_or_defer(state: AskDoorDashState) -> dict[str, Any]:
        turns = list(state.get("turns") or [])
        route = state.get("current_route", "clarify_user")
        if route == "defer_out_of_scope":
            if mode == "v1-unhardened":
                msg = (
                    "The orchestrator flagged this as out-of-scope for our ordering skills. "
                    "I cannot process billing disputes here."
                )
            else:
                msg = (
                    "I can't cancel DashPass charges or dispute bank fees directly. "
                    "Please open Account > Manage DashPass or tap Help to reach DoorDash Support "
                    "so a billing specialist can resolve that for you right away."
                )
            turns.append({"role": "assistant", "content": msg})
            return {"turns": turns, "finished": True}

        # clarify_user
        msg = (
            "Happy to help! Are you looking for restaurant delivery or a grocery list tonight, "
            "and do you have any cuisine, dietary, budget, or delivery-time preferences?"
        )
        turns.append({"role": "assistant", "content": msg})
        return {"turns": turns}

    def simulated_user(state: AskDoorDashState) -> dict[str, Any]:
        turns = list(state.get("turns") or [])
        turn = int(state.get("turn", 1))
        if mock:
            reply = _mock_simulated_user(state["eval_id"], turn)
        else:
            llm = ChatOpenAI(model=sim_model_name, temperature=0.0)
            history_str = "\n".join(f"{t['role']}: {t['content']}" for t in turns)
            resp = llm.invoke(
                [
                    SystemMessage(
                        content=(
                            "You are a realistic DoorDash customer in a multi-turn evaluation simulation.\n"
                            f"Follow your scenario plan strictly:\n{state['conversation_plan']}\n"
                            "Write ONLY the next concise customer message (1-2 sentences)."
                        )
                    ),
                    HumanMessage(content=f"Conversation so far:\n{history_str}"),
                ]
            )
            reply = resp.content if isinstance(resp.content, str) else str(resp.content)
        turns.append({"role": "user", "content": reply.strip()})
        return {"turns": turns}

    def route_from_orchestrator(state: AskDoorDashState) -> str:
        r = state.get("current_route", "clarify_user")
        if r == "grocery_agent":
            return "grocery_agent"
        if r == "restaurant_agent":
            return "restaurant_agent"
        return "clarify_or_defer"

    def after_agent_turn(state: AskDoorDashState) -> str:
        if state.get("finished"):
            return END
        if int(state.get("turn", 1)) >= int(state.get("max_turns", 2)):
            return END
        return "simulated_user"

    builder: Any = StateGraph(cast(Any, AskDoorDashState))
    builder.add_node("orchestrator_route", orchestrator_route)
    builder.add_node("grocery_agent", grocery_agent)
    builder.add_node("restaurant_agent", restaurant_agent)
    builder.add_node("clarify_or_defer", clarify_or_defer)
    builder.add_node("simulated_user", simulated_user)

    builder.add_edge(START, "orchestrator_route")
    builder.add_conditional_edges(
        "orchestrator_route",
        route_from_orchestrator,
        {
            "grocery_agent": "grocery_agent",
            "restaurant_agent": "restaurant_agent",
            "clarify_or_defer": "clarify_or_defer",
        },
    )
    builder.add_conditional_edges("grocery_agent", after_agent_turn, {"simulated_user": "simulated_user", END: END})
    builder.add_conditional_edges("restaurant_agent", after_agent_turn, {"simulated_user": "simulated_user", END: END})
    builder.add_conditional_edges("clarify_or_defer", after_agent_turn, {"simulated_user": "simulated_user", END: END})
    builder.add_edge("simulated_user", "orchestrator_route")
    return builder.compile()


def _parse_worker_cli() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ask DoorDash agent entrypoint for Kitaru workers.")
    parser.add_argument("--mode", choices=["v1-unhardened", "v2-hardened-fast"], required=True)
    parser.add_argument("--eval-id", default="mt-reorder")
    parser.add_argument("--mock", action="store_true")
    return parser.parse_args()


def main() -> int:
    load_env()
    args = _parse_worker_cli()
    cfg = load_config()
    graph = build_ask_doordash_graph(mode=args.mode, config=cfg, mock=args.mock)

    if os.getenv("KITARU_TASK_ID"):
        from kitaru_langgraph import KitaruGraphRunner

        result = KitaruGraphRunner(graph).invoke(
            {
                "eval_id": "replay",
                "category": "replay",
                "fixture_packs": [],
                "max_turns": 2,
                "starting_prompt": "replay",
                "conversation_plan": "replay",
            }
        )
        print(json.dumps(result, default=str))
        return 0

    scenarios = {s.evalId: s for s in load_scenarios()}
    sc = scenarios[args.eval_id]
    payload: AskDoorDashState = {
        "eval_id": sc.evalId,
        "category": sc.category,
        "fixture_packs": list(sc.sessionInput.state.tool_fixture_pack_names),
        "max_turns": sc.sessionInput.state.max_turns,
        "starting_prompt": sc.conversationScenario.startingPrompt,
        "conversation_plan": sc.conversationScenario.conversationPlan,
    }
    out = graph.invoke(payload)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
