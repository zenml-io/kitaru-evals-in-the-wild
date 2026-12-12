"""Pinned tool fixture packs and deterministic tool-argument coercion guards.

Mirrors DoorDash's `__tool_fixture_pack_names` isolation mechanism and the
base-model migration tool-input coercion guard (`{"dishes": [...]}` -> plain string).
"""

from __future__ import annotations

from typing import Any


def coerce_query_arg(raw_query: Any, *, coercion_enabled: bool) -> tuple[str | None, bool, str | None]:
    """Return `(coerced_str, was_coerced, error)`.

    When `coercion_enabled` is False (v1), non-string query arguments fail with a
    schema error — reproducing DoorDash's base-model migration compatibility bug.
    When True (v2), dict/list inputs like `{"dishes": ["ramen", "noodles"]}` are
    coerced cleanly into a plain search string.
    """
    if isinstance(raw_query, str):
        return raw_query.strip(), False, None
    if not coercion_enabled:
        return None, False, f"SchemaError: expected plain string query, got {type(raw_query).__name__}: {raw_query!r}"
    if isinstance(raw_query, dict):
        parts: list[str] = []
        for val in raw_query.values():
            if isinstance(val, list):
                parts.extend(str(v) for v in val)
            else:
                parts.append(str(val))
        return " ".join(p.strip() for p in parts if p.strip()), True, None
    if isinstance(raw_query, list):
        return " ".join(str(v).strip() for v in raw_query if str(v).strip()), True, None
    return str(raw_query).strip(), True, None


class FixtureToolRuntime:
    """Executes Ask DoorDash domain tools strictly against pinned fixture packs."""

    def __init__(
        self,
        all_fixtures: dict[str, Any],
        pack_names: list[str],
        *,
        coercion_enabled: bool,
    ) -> None:
        self.pack_names = list(pack_names)
        self.packs = {name: all_fixtures[name] for name in pack_names if name in all_fixtures}
        self.coercion_enabled = coercion_enabled
        self.cart: dict[str, Any] = {"store_name": "", "items": [], "subtotal_usd": 0.0}
        if "grocery_sub_v1" in self.packs:
            pack = self.packs["grocery_sub_v1"]
            init_items = [dict(i) for i in pack.get("initial_cart", [])]
            self.cart = {
                "store_name": pack.get("store_name", "Safeway"),
                "items": init_items,
                "subtotal_usd": round(sum(i["price"] * i.get("quantity", 1) for i in init_items), 2),
            }

    def _all_catalog_items(self) -> tuple[str, list[dict[str, Any]]]:
        store = ""
        items: list[dict[str, Any]] = []
        for name in self.pack_names:
            pack = self.packs.get(name, {})
            if "catalog" in pack:
                store = store or str(pack.get("store_name", ""))
                items.extend(pack["catalog"])
            if "orders" in pack:
                for order in pack["orders"]:
                    store = store or str(order.get("store_name", ""))
                    for item in order.get("items", []):
                        items.append(
                            {
                                "name": item["name"],
                                "price": item["price"],
                                "in_stock": True,
                                "store_name": order.get("store_name", ""),
                            }
                        )
        return store, items

    def call(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Execute a named fixture tool and return a structured audit record."""
        if tool_name == "get_reorder_items":
            pack = self.packs.get("reorder_history_v1")
            if not pack:
                return {"tool": tool_name, "args": args, "coerced": False, "error": None, "result": {"success": True, "orders": []}}
            return {
                "tool": tool_name,
                "args": args,
                "coerced": False,
                "error": None,
                "result": {"success": True, "orders": pack["orders"]},
            }

        if tool_name == "retrieve_preference":
            pack = self.packs.get("cheese_board_prefs_v1")
            if not pack:
                return {
                    "tool": tool_name,
                    "args": args,
                    "coerced": False,
                    "error": None,
                    "result": {"success": True, "preferences": {}},
                }
            return {
                "tool": tool_name,
                "args": args,
                "coerced": False,
                "error": None,
                "result": {
                    "success": True,
                    "user_id": pack["user_id"],
                    "store_name": pack["store_name"],
                    "preferences": pack["preferences"],
                },
            }

        if tool_name == "search_candidates":
            raw_q = args.get("query", args.get("queries", ""))
            coerced_q, was_coerced, err = coerce_query_arg(raw_q, coercion_enabled=self.coercion_enabled)
            if err:
                return {"tool": tool_name, "args": args, "coerced": False, "error": err, "result": {"success": False, "error": err, "items": []}}
            store, catalog = self._all_catalog_items()
            tokens = {t.lower().strip(",.?!") for t in (coerced_q or "").split() if len(t) > 2}
            matched: list[dict[str, Any]] = []
            for item in catalog:
                hay = f"{item.get('name', '')} {item.get('category', '')}".lower()
                if not tokens or any(tok in hay for tok in tokens):
                    matched.append(item)
            if not matched:
                matched = catalog
            return {
                "tool": tool_name,
                "args": args,
                "coerced": was_coerced,
                "error": None,
                "result": {"success": True, "store_name": store, "items": matched},
            }

        if tool_name == "search_restaurants":
            raw_q = args.get("query", "")
            coerced_q, was_coerced, err = coerce_query_arg(raw_q, coercion_enabled=self.coercion_enabled)
            if err:
                return {"tool": tool_name, "args": args, "coerced": False, "error": err, "result": {"success": False, "error": err, "restaurants": []}}
            pack = self.packs.get("restaurants_sf_v1", {})
            restaurants: list[dict[str, Any]] = list(pack.get("restaurants", []))
            max_min = args.get("max_delivery_minutes")
            max_usd = args.get("max_avg_entree_usd")
            dietary = args.get("dietary")
            filtered: list[dict[str, Any]] = []
            for r in restaurants:
                if isinstance(max_min, (int, float)) and r["delivery_minutes"] > max_min:
                    continue
                if isinstance(max_usd, (int, float)) and r["avg_entree_usd"] > max_usd:
                    continue
                if isinstance(dietary, str) and dietary.strip():
                    tag = dietary.strip().lower().replace("-", "_").replace(" ", "_")
                    if tag not in [t.lower() for t in r.get("dietary_tags", [])]:
                        continue
                filtered.append(r)
            if coerced_q:
                q_tokens = {t.lower().strip(",.?!") for t in coerced_q.split() if len(t) > 2}
                scored: list[tuple[int, dict[str, Any]]] = []
                for r in filtered:
                    hay = (
                        f"{r['store_name']} {r['cuisine']} "
                        f"{' '.join(r.get('dietary_tags', []))} "
                        f"{' '.join(r.get('signature_dishes', []))}"
                    ).lower()
                    hits = sum(1 for t in q_tokens if t in hay)
                    scored.append((hits, r))
                scored.sort(key=lambda x: (-x[0], x[1]["delivery_minutes"]))
                filtered = [r for _, r in scored]
            return {
                "tool": tool_name,
                "args": args,
                "coerced": was_coerced,
                "error": None,
                "result": {"success": True, "restaurants": filtered},
            }

        if tool_name in {"create_shopping_list", "modify_cart"}:
            store, catalog = self._all_catalog_items()
            by_lower = {item["name"].lower(): item for item in catalog}
            chosen_store = str(args.get("store_name") or store or self.cart.get("store_name") or "Safeway")
            if tool_name == "create_shopping_list":
                req_items = args.get("items") or []
                new_items: list[dict[str, Any]] = []
                skipped_oos: list[dict[str, Any]] = []
                for entry in req_items:
                    name = entry["name"] if isinstance(entry, dict) else str(entry)
                    qty = int(entry.get("quantity", 1)) if isinstance(entry, dict) else 1
                    match = self._match_catalog_item(name, by_lower, catalog)
                    if match is None:
                        continue
                    if not match.get("in_stock", True):
                        skipped_oos.append({"name": match["name"], "substitute": match.get("substitute")})
                        continue
                    new_items.append({"name": match["name"], "quantity": qty, "price": match["price"]})
                self.cart = {
                    "store_name": chosen_store,
                    "items": new_items,
                    "subtotal_usd": round(sum(i["price"] * i["quantity"] for i in new_items), 2),
                }
                return {
                    "tool": tool_name,
                    "args": args,
                    "coerced": False,
                    "error": None,
                    "result": {"success": True, "cart": dict(self.cart), "out_of_stock": skipped_oos},
                }

            # modify_cart
            current = {i["name"].lower(): dict(i) for i in self.cart.get("items", [])}
            for rem in args.get("remove_items") or []:
                rem_l = str(rem).lower()
                for key in list(current.keys()):
                    if rem_l in key or key in rem_l:
                        del current[key]
            skipped_oos = []
            for add in args.get("add_items") or []:
                name = add["name"] if isinstance(add, dict) else str(add)
                qty = int(add.get("quantity", 1)) if isinstance(add, dict) else 1
                match = self._match_catalog_item(name, by_lower, catalog)
                if match is None:
                    continue
                if not match.get("in_stock", True):
                    skipped_oos.append({"name": match["name"], "substitute": match.get("substitute")})
                    continue
                current[match["name"].lower()] = {
                    "name": match["name"],
                    "quantity": qty,
                    "price": match["price"],
                }
            final_items = list(current.values())
            self.cart = {
                "store_name": chosen_store,
                "items": final_items,
                "subtotal_usd": round(sum(i["price"] * i["quantity"] for i in final_items), 2),
            }
            return {
                "tool": tool_name,
                "args": args,
                "coerced": False,
                "error": None,
                "result": {"success": True, "cart": dict(self.cart), "out_of_stock": skipped_oos},
            }

        if tool_name == "ask_user_questions":
            return {
                "tool": tool_name,
                "args": args,
                "coerced": False,
                "error": None,
                "result": {"success": True, "questions": args.get("questions", [])},
            }

        return {
            "tool": tool_name,
            "args": args,
            "coerced": False,
            "error": f"Unknown tool: {tool_name}",
            "result": {"success": False, "error": f"Unknown tool: {tool_name}"},
        }

    @staticmethod
    def _match_catalog_item(
        name: str,
        by_lower: dict[str, dict[str, Any]],
        catalog: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        key = name.strip().lower()
        if key in by_lower:
            return by_lower[key]
        for item in catalog:
            cand = item["name"].lower()
            if key in cand or cand in key:
                return item
        tokens = [t for t in key.split() if len(t) > 3]
        best_item: dict[str, Any] | None = None
        best_hits = 0
        for item in catalog:
            cand = item["name"].lower()
            hits = sum(1 for t in tokens if t in cand)
            if hits > best_hits:
                best_hits = hits
                best_item = item
        return best_item if best_hits >= 1 else None
