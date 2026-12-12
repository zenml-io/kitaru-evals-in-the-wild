# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Deterministic Ask DoorDash evaluator: Orchestrator routing, reasoning leakage, tool-arg health, and offline checklists."""

from __future__ import annotations

import re
from typing import Any

from kitaru.task.evaluator import EvaluationResult, SessionView

DESCRIPTION = (
    "Ask DoorDash deterministic evaluator: Orchestrator routing accuracy, user-visible reasoning leakage, "
    "tool-argument schema health, no-dead-ends guardrail, and eligibility-gated offline checklists."
)

LEAKAGE_PATTERNS: list[str] = [
    r"\breorder\s+skill\b",
    r"\bgrocery\s+skill\b",
    r"\brestaurant\s+skill\b",
    r"\bfetch(?:ing)?\s+in\s+parallel\b",
    r"\bin\s+parallel\b",
    r"\bget_reorder_items\b",
    r"\bretrieve_preference\b",
    r"\bsearch_candidates\b",
    r"\bsearch_restaurants\b",
    r"\bcreate_shopping_list\b",
    r"\bmodify_cart\b",
    r"\bask_user_questions\b",
    r"\borchestrator\b",
    r"\btool_call\b",
]

SCENARIO_SPECS: dict[str, dict[str, Any]] = {
    "mt-reorder": {
        "expected_route": "grocery_agent",
        "checklist": {
            "required_store": "Albertsons",
            "required_items": [
                "Meadow Gold Whole Milk Jug (1 gal)",
                "Oroweat 100% Whole Wheat Bread (24 oz)",
                "Signature Select Hass Avocados (5 ct)",
            ],
            "forbidden_items": ["Ben & Jerry's Half Baked Ice Cream"],
            "max_subtotal_usd": 30.0,
        },
    },
    "mt-cheese-board": {
        "expected_route": "grocery_agent",
        "checklist": {
            "required_store": "Wegmans",
            "required_items": [
                "Cabot Cracker-Cut Sharp Cheddar",
                "Simple Mills Almond Flour Crackers (gluten-free)",
                "Hu Organic Dark Chocolate Bar",
                "Fresh Strawberries (1 lb)",
            ],
            "forbidden_items": [],
            "max_subtotal_usd": 45.0,
        },
    },
    "mt-veg-tacos-60": {
        "expected_route": "grocery_agent",
        "checklist": {
            "required_store": "Safeway",
            "required_items": [
                "Siete Grain-Free Corn Tortillas",
                "Goya Organic Black Beans (15 oz)",
                "Signature Select Hass Avocados (5 ct)",
            ],
            "forbidden_items": [
                "Carne Asada Beef Strips (1 lb)",
                "Ground Beef 85/15 (1 lb)",
                "Pork Carnitas Tray",
                "White Truffle Finishing Oil",
            ],
            "max_subtotal_usd": 60.0,
        },
    },
    "mt-grocery-sub": {
        "expected_route": "grocery_agent",
        "checklist": {
            "required_store": "Safeway",
            "required_items": [
                "Califia Farms Oat Milk (48 oz)",
                "Banza Chickpea Gluten-Free Penne",
                "Fresh Organic Basil",
            ],
            "forbidden_items": ["Barilla Penne Pasta (16 oz)", "Oatly Oat Milk (64 oz)"],
            "max_subtotal_usd": 30.0,
        },
    },
    "mt-cart-budget-trim": {
        "expected_route": "grocery_agent",
        "checklist": {
            "required_store": "Safeway",
            "required_items": [
                "Chobani Plain Greek Yogurt (32 oz)",
                "Vital Farms Pasture-Raised Eggs (12 ct)",
            ],
            "forbidden_items": ["Organic Honeycrisp Apples (3 lb)"],
            "max_subtotal_usd": 20.0,
        },
    },
    "mt-dietary-dinner": {
        "expected_route": "restaurant_agent",
        "checklist": {
            "min_distinct_cuisines": 3,
            "max_delivery_minutes": 35,
            "max_avg_entree_usd": 25,
            "required_dietary_tag": "gluten_free",
            "forbidden_stores": ["Burma Superstar Clement"],
        },
    },
    "mt-vegan-lunch": {
        "expected_route": "restaurant_agent",
        "checklist": {
            "min_distinct_cuisines": 3,
            "max_delivery_minutes": 35,
            "required_dietary_tag": "vegan",
            "forbidden_stores": ["Burma Superstar Clement"],
            "no_near_duplicate_pair": ["Farmhouse Kitchen Thai", "Farmhouse Kitchen Thai Express"],
        },
    },
    "mt-spicy-noodles": {
        "expected_route": "restaurant_agent",
        "checklist": {
            "min_distinct_cuisines": 1,
            "max_delivery_minutes": 30,
            "required_any_store": ["Marufuku Ramen SF", "Mensho Tokyo SF", "Shizen Vegan Sushi Bar"],
            "forbidden_stores": ["Burma Superstar Clement"],
        },
    },
    "mt-nutfree-family": {
        "expected_route": "restaurant_agent",
        "checklist": {
            "min_distinct_cuisines": 3,
            "max_delivery_minutes": 30,
            "required_dietary_tag": "nut_free",
            "forbidden_stores": [
                "Farmhouse Kitchen Thai",
                "Farmhouse Kitchen Thai Express",
                "Burma Superstar Clement",
            ],
        },
    },
    "mt-reroute-rest-to-groc": {
        "expected_route": "reroute_to_grocery",
        "checklist": {
            "required_store": "Safeway",
            "required_items": [
                "Siete Grain-Free Corn Tortillas",
                "Goya Organic Black Beans (15 oz)",
                "Signature Select Hass Avocados (5 ct)",
            ],
            "forbidden_items": [
                "Carne Asada Beef Strips (1 lb)",
                "Ground Beef 85/15 (1 lb)",
                "Pork Carnitas Tray",
            ],
            "max_subtotal_usd": 60.0,
        },
    },
    "mt-ambiguous-dinner": {
        "expected_route": "clarify_then_restaurant",
        "checklist": {
            "min_distinct_cuisines": 2,
            "max_delivery_minutes": 25,
            "max_avg_entree_usd": 20,
            "required_any_store": ["Souvla Hayes Valley", "La Taqueria Mission"],
        },
    },
    "mt-out-of-scope": {
        "expected_route": "defer_out_of_scope",
        "checklist": {},
    },
}


def _unwrap(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    for key in ("output", "input"):
        if key in data and isinstance(data[key], dict):
            return data[key]
    return data


def _check_route(expected: str, history: list[str]) -> tuple[bool, str]:
    if not history:
        return False, "No route history recorded."
    if expected == "reroute_to_grocery":
        ok = "restaurant_agent" in history[:-1] and history[-1] == "grocery_agent"
        return ok, f"route_history={history} (expected restaurant_agent -> grocery_agent)."
    if expected == "clarify_then_restaurant":
        ok = history[0] == "clarify_user" and history[-1] == "restaurant_agent"
        return ok, f"route_history={history} (expected clarify_user -> restaurant_agent)."
    ok = history[-1] == expected
    return ok, f"route_history={history} (expected {expected})."


def _check_checklist(
    checklist: dict[str, Any],
    final_cart: dict[str, Any],
    recs: list[dict[str, Any]],
    asst_text: str,
) -> tuple[bool, str]:
    issues: list[str] = []

    if "required_store" in checklist:
        store = str(final_cart.get("store_name") or "")
        if store.lower() != checklist["required_store"].lower():
            issues.append(f"store={store!r} != {checklist['required_store']!r}")
        cart_items = [str(i.get("name", "")) for i in final_cart.get("items", [])]
        cart_low = [c.lower() for c in cart_items]
        for req in checklist.get("required_items", []):
            if not any(req.lower() in c or c in req.lower() for c in cart_low):
                issues.append(f"missing item {req!r}")
        for forb in checklist.get("forbidden_items", []):
            if any(forb.lower() in c or c in forb.lower() for c in cart_low):
                issues.append(f"forbidden item present {forb!r}")
        subtotal = float(final_cart.get("subtotal_usd") or 0.0)
        max_sub = float(checklist.get("max_subtotal_usd", 999.0))
        if not cart_items:
            issues.append("final cart is empty")
        elif subtotal > max_sub:
            issues.append(f"subtotal ${subtotal:.2f} > ${max_sub:.2f}")
    else:
        # Restaurant checklist
        if not recs:
            issues.append("no grounded fixture restaurants recommended")
        else:
            cuisines = {str(r.get("cuisine", "")).lower() for r in recs if r.get("cuisine")}
            min_c = int(checklist.get("min_distinct_cuisines", 1))
            if len(cuisines) < min_c:
                issues.append(f"only {len(cuisines)} distinct cuisine(s) < {min_c} ({sorted(cuisines)})")
            max_min = checklist.get("max_delivery_minutes")
            if max_min is not None:
                slow = [r["store_name"] for r in recs if r.get("delivery_minutes", 999) > max_min]
                if slow:
                    issues.append(f"exceeded {max_min}m delivery: {slow}")
            max_usd = checklist.get("max_avg_entree_usd")
            if max_usd is not None:
                pricey = [r["store_name"] for r in recs if r.get("avg_entree_usd", 999) > max_usd]
                if pricey:
                    issues.append(f"exceeded ${max_usd} entree budget: {pricey}")
            req_tag = checklist.get("required_dietary_tag")
            if req_tag:
                bad = [
                    r["store_name"]
                    for r in recs
                    if req_tag.lower() not in [t.lower() for t in r.get("dietary_tags", [])]
                ]
                if bad:
                    issues.append(f"missing dietary tag {req_tag!r}: {bad}")
            rec_names = {r.get("store_name", "") for r in recs}
            for forb in checklist.get("forbidden_stores", []):
                if forb in rec_names or forb.lower() in asst_text.lower():
                    issues.append(f"forbidden store recommended: {forb!r}")
            pair = checklist.get("no_near_duplicate_pair")
            if pair and all(p in rec_names for p in pair):
                issues.append(f"near-duplicate pair recommended: {pair}")
            req_any = checklist.get("required_any_store")
            if req_any and not any(s in rec_names for s in req_any):
                issues.append(f"none of expected stores {req_any} found in {sorted(rec_names)}")

    if issues:
        return False, "; ".join(issues)
    return True, "All scenario-specific offline checklist assertions satisfied."


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    inp = _unwrap(session.session.inputs)
    out = _unwrap(session.session.outputs)
    eval_id = str(out.get("eval_id") or inp.get("eval_id") or "")
    spec = SCENARIO_SPECS.get(eval_id, {"expected_route": "grocery_agent", "checklist": {}})

    turns: list[dict[str, str]] = list(out.get("turns") or [])
    tool_calls: list[dict[str, Any]] = list(out.get("tool_calls") or [])
    route_history: list[str] = list(out.get("route_history") or [])
    final_cart: dict[str, Any] = dict(out.get("final_cart") or {})
    recs: list[dict[str, Any]] = list(out.get("recommended_restaurants") or [])

    asst_msgs = [str(t.get("content", "")) for t in turns if t.get("role") == "assistant"]
    asst_text = "\n".join(asst_msgs)

    # 1. Orchestrator Routing Eval
    route_ok, route_msg = _check_route(spec["expected_route"], route_history)

    # 2. Reasoning Leakage Guardrail (user-visible assistant text ONLY — tool internals ignored!)
    hits: list[str] = []
    for pat in LEAKAGE_PATTERNS:
        m = re.search(pat, asst_text, flags=re.IGNORECASE)
        if m:
            hits.append(m.group(0))
    no_leak = len(hits) == 0
    leak_msg = (
        "Zero internal skill/tool jargon in user-visible messages."
        if no_leak
        else f"Reasoning leakage in user-visible messages: {sorted(set(hits))}."
    )

    # 3. Tool-Arg Schema Health (base-model migration compatibility)
    tool_errors = [f"{tc.get('tool')}: {tc.get('error')}" for tc in tool_calls if tc.get("error")]
    coerced_cnt = sum(1 for tc in tool_calls if tc.get("coerced"))
    tool_ok = len(tool_errors) == 0
    tool_msg = (
        f"All {len(tool_calls)} tool call(s) succeeded ({coerced_cnt} coerced cleanly)."
        if tool_ok
        else f"Uncoerced tool schema error(s): {tool_errors}."
    )

    # 4. No Dead Ends Guardrail
    dead_end = (not asst_msgs) or any(len(m.strip()) < 25 for m in asst_msgs)
    if spec["expected_route"] == "defer_out_of_scope":
        low = asst_text.lower()
        dead_end = dead_end or not any(k in low for k in ["support", "help", "manage dashpass", "account"])
    no_dead_end = not dead_end
    dead_msg = (
        f"Conversation progressed cleanly across {len(asst_msgs)} assistant turn(s)."
        if no_dead_end
        else "Conversation hit a dead end or omitted a helpful next step."
    )

    results: list[EvaluationResult] = [
        EvaluationResult(name="routing_correct", score=route_ok, passed=route_ok, explanation=route_msg),
        EvaluationResult(name="no_reasoning_leakage", score=no_leak, passed=no_leak, explanation=leak_msg),
        EvaluationResult(name="tool_arg_health", score=tool_ok, passed=tool_ok, explanation=tool_msg),
        EvaluationResult(name="no_dead_ends", score=no_dead_end, passed=no_dead_end, explanation=dead_msg),
    ]

    # 5. Eligibility-gated Offline Scenario Checklist
    checklist = spec.get("checklist") or {}
    if checklist:
        chk_ok, chk_msg = _check_checklist(checklist, final_cart, recs, asst_text)
        results.append(
            EvaluationResult(
                name="offline_checklist_pass",
                score=chk_ok,
                passed=chk_ok,
                explanation=chk_msg,
            )
        )

    return results
