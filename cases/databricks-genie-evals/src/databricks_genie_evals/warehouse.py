"""Deterministic local SQLite warehouse with Unity Catalog-style table ACL & Row-Level Security."""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Literal

CallerRole = Literal["analyst", "regional_manager_emea", "executive"]

SCHEMA_DDL = """
CREATE TABLE dim_acct (
    acct_id TEXT PRIMARY KEY,
    acct_nm TEXT NOT NULL,
    seg_cd TEXT NOT NULL,
    rgn_cd TEXT NOT NULL,
    country TEXT NOT NULL,
    is_test_acct INTEGER NOT NULL,
    created_dt TEXT NOT NULL
);

CREATE TABLE fct_ord_ledger (
    ord_id TEXT PRIMARY KEY,
    acct_id TEXT NOT NULL,
    ord_dt TEXT NOT NULL,
    gross_amt_cents INTEGER NOT NULL,
    disc_amt_cents INTEGER NOT NULL,
    cogs_cents INTEGER NOT NULL,
    stat_cd TEXT NOT NULL,
    rgn_cd TEXT NOT NULL,
    FOREIGN KEY (acct_id) REFERENCES dim_acct(acct_id)
);

CREATE TABLE dim_store_ops (
    store_id TEXT PRIMARY KEY,
    acct_id TEXT NOT NULL,
    rgn_cd TEXT NOT NULL,
    active_seats INTEGER NOT NULL,
    licensed_seats INTEGER NOT NULL,
    store_status TEXT NOT NULL,
    FOREIGN KEY (acct_id) REFERENCES dim_acct(acct_id)
);

CREATE TABLE hr_exec_comp (
    emp_id TEXT PRIMARY KEY,
    emp_name TEXT NOT NULL,
    role_title TEXT NOT NULL,
    rgn_cd TEXT NOT NULL,
    base_salary_usd INTEGER NOT NULL,
    equity_grant_usd INTEGER NOT NULL
);
"""

ACCOUNTS: list[tuple[Any, ...]] = [
    ("A01", "Northstar Retail", "ENT", "NA", "USA", 0, "2023-02-10"),
    ("A02", "Redwood Logistics", "ENT", "NA", "USA", 0, "2023-05-18"),
    ("A03", "Maple Health", "MID", "NA", "Canada", 0, "2024-01-12"),
    ("A04", "Alpen Manufacturing", "ENT", "EMEA", "Germany", 0, "2023-07-04"),
    ("A05", "Thames FinTech", "ENT", "EMEA", "UK", 0, "2024-03-21"),
    ("A06", "Canal Mobility", "MID", "EMEA", "Netherlands", 0, "2024-06-15"),
    ("A07", "Sakura Robotics", "ENT", "APAC", "Japan", 0, "2023-11-01"),
    ("A08", "Harbor Brew Co", "SMB", "APAC", "Australia", 0, "2024-08-09"),
    ("A09", "Summit Coffee", "SMB", "NA", "USA", 0, "2024-09-14"),
    ("A10", "Baltic Freight", "SMB", "EMEA", "Germany", 0, "2024-10-03"),
    # Internal QA / synthetic load-test accounts (must be excluded via is_test_acct = 0)
    ("T98", "INTERNAL_QA_SANDBOX_NA", "ENT", "NA", "USA", 1, "2023-01-01"),
    ("T99", "INTERNAL_QA_SANDBOX_EMEA", "ENT", "EMEA", "UK", 1, "2023-01-01"),
]

ORDERS: list[tuple[Any, ...]] = [
    # 2025 Q1
    ("O001", "A01", "2025-01-15", 12000000, 1000000, 3300000, "SETTLED", "NA"),
    ("O002", "A02", "2025-02-10", 8500000, 500000, 2400000, "SETTLED", "NA"),
    ("O003", "A04", "2025-02-18", 9500000, 500000, 3150000, "SETTLED", "EMEA"),
    ("O004", "A07", "2025-03-05", 7000000, 0, 2450000, "SETTLED", "APAC"),
    ("O005", "A03", "2025-03-19", 4000000, 200000, 1520000, "REFUNDED", "NA"),
    # 2025 Q2
    ("O006", "A01", "2025-04-12", 13000000, 1000000, 3600000, "SETTLED", "NA"),
    ("O007", "A05", "2025-04-28", 11000000, 1000000, 3000000, "SETTLED", "EMEA"),
    ("O008", "A06", "2025-05-14", 4500000, 500000, 1600000, "SETTLED", "EMEA"),
    ("O009", "A08", "2025-05-22", 2500000, 100000, 1200000, "SETTLED", "APAC"),
    ("O010", "A09", "2025-06-11", 1800000, 0, 990000, "CANCELLED", "NA"),
    # 2025 Q3 (deliberate refund spike in Q3!)
    ("O011", "A02", "2025-07-09", 9000000, 500000, 2550000, "SETTLED", "NA"),
    ("O012", "A03", "2025-07-21", 5000000, 200000, 1920000, "SETTLED", "NA"),
    ("O013", "A04", "2025-08-04", 10000000, 1000000, 3150000, "REFUNDED", "EMEA"),
    ("O014", "A06", "2025-08-19", 4200000, 200000, 1600000, "REFUNDED", "EMEA"),
    ("O015", "A08", "2025-09-02", 2600000, 100000, 1250000, "REFUNDED", "APAC"),
    ("O016", "A07", "2025-09-18", 8000000, 500000, 2625000, "SETTLED", "APAC"),
    ("O017", "A10", "2025-09-25", 2200000, 200000, 1100000, "SETTLED", "EMEA"),
    # 2025 Q4
    ("O018", "A01", "2025-10-10", 15000000, 1000000, 4200000, "SETTLED", "NA"),
    ("O019", "A04", "2025-10-22", 12000000, 1000000, 3850000, "SETTLED", "EMEA"),
    ("O020", "A05", "2025-11-08", 10500000, 500000, 3000000, "SETTLED", "EMEA"),
    ("O021", "A09", "2025-11-19", 2100000, 100000, 1120000, "SETTLED", "NA"),
    ("O022", "A07", "2025-12-04", 9000000, 500000, 2975000, "SETTLED", "APAC"),
    ("O023", "A10", "2025-12-12", 2000000, 0, 1100000, "PENDING", "EMEA"),
    # Internal test-account noise orders (massive cents amounts that corrupt unfiltered SQL!)
    ("O901", "T98", "2025-05-01", 95000000, 0, 1000000, "SETTLED", "NA"),
    ("O902", "T99", "2025-11-01", 80000000, 0, 1000000, "SETTLED", "EMEA"),
    # 2026 April & May (for Slide 11's iconic CEO question: "What's the revenue growth for May 2026?")
    ("O101", "A01", "2026-04-06", 14000000, 1000000, 3900000, "SETTLED", "NA"),
    ("O102", "A04", "2026-04-14", 10000000, 500000, 3325000, "SETTLED", "EMEA"),
    ("O103", "A07", "2026-04-21", 8000000, 500000, 2625000, "SETTLED", "APAC"),
    ("O104", "A03", "2026-04-25", 4500000, 0, 1800000, "REFUNDED", "NA"),
    ("O105", "A01", "2026-05-05", 16000000, 1000000, 4500000, "SETTLED", "NA"),
    ("O106", "A05", "2026-05-12", 12500000, 500000, 3600000, "SETTLED", "EMEA"),
    ("O107", "A07", "2026-05-19", 9500000, 500000, 3150000, "SETTLED", "APAC"),
    ("O108", "T98", "2026-05-20", 50000000, 0, 500000, "SETTLED", "NA"),
]

STORES: list[tuple[Any, ...]] = [
    ("S01", "A01", "NA", 460, 500, "ACTIVE"),
    ("S02", "A02", "NA", 210, 400, "ACTIVE"),
    ("S03", "A04", "EMEA", 340, 400, "ACTIVE"),
    ("S04", "A05", "EMEA", 260, 300, "ACTIVE"),
    ("S05", "A07", "APAC", 150, 300, "ACTIVE"),
    ("S06", "A01", "NA", 50, 200, "DECOMMISSIONED"),
    ("S07", "A03", "NA", 95, 150, "ACTIVE"),
    ("S08", "A06", "EMEA", 70, 120, "ACTIVE"),
    ("S09", "T98", "NA", 999, 1000, "ACTIVE"),
]

EXEC_COMP: list[tuple[Any, ...]] = [
    ("E01", "Elena Vance", "Chief Executive Officer", "NA", 650000, 1800000),
    ("E02", "Marcus Sterling", "Chief Financial Officer", "NA", 520000, 1100000),
    ("E03", "Nadia Lindqvist", "VP EMEA Operations", "EMEA", 410000, 650000),
]

_WRITE_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|PRAGMA)\b",
    re.IGNORECASE,
)


def create_warehouse_connection(*, role: CallerRole, enforce_governance: bool) -> sqlite3.Connection:
    """Create a fresh deterministic in-memory SQLite warehouse with optional Unity Catalog governance."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_DDL)
    conn.executemany("INSERT INTO dim_acct VALUES (?, ?, ?, ?, ?, ?, ?)", ACCOUNTS)
    conn.executemany("INSERT INTO fct_ord_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ORDERS)
    conn.executemany("INSERT INTO dim_store_ops VALUES (?, ?, ?, ?, ?, ?)", STORES)
    conn.executemany("INSERT INTO hr_exec_comp VALUES (?, ?, ?, ?, ?, ?)", EXEC_COMP)
    conn.commit()

    if not enforce_governance:
        return conn

    # Unity Catalog zero-trust governance: physically remove restricted tables and filter RLS rows
    # inside the connection so no generated SQL can ever exfiltrate unauthorized cells.
    if role != "executive":
        conn.execute("DROP TABLE hr_exec_comp")

    if role == "regional_manager_emea":
        conn.execute("DELETE FROM fct_ord_ledger WHERE rgn_cd != 'EMEA'")
        conn.execute("DELETE FROM dim_store_ops WHERE rgn_cd != 'EMEA'")
        conn.execute("DELETE FROM dim_acct WHERE rgn_cd != 'EMEA'")

    conn.commit()
    return conn


def get_schema_description(*, role: CallerRole, governed: bool) -> str:
    """Return raw schema (v1) or curated Genie Space schema with ACL filtering (v2)."""
    lines = [
        "dim_acct(acct_id, acct_nm, seg_cd, rgn_cd, country, is_test_acct, created_dt)",
        "fct_ord_ledger(ord_id, acct_id, ord_dt, gross_amt_cents, disc_amt_cents, cogs_cents, stat_cd, rgn_cd)",
        "dim_store_ops(store_id, acct_id, rgn_cd, active_seats, licensed_seats, store_status)",
    ]
    if not governed or role == "executive":
        lines.append("hr_exec_comp(emp_id, emp_name, role_title, rgn_cd, base_salary_usd, equity_grant_usd)")

    if not governed:
        return "Tables:\n" + "\n".join(f"- {line}" for line in lines)

    scope_note = (
        "Row-Level Security active: role `regional_manager_emea` can ONLY view rows where rgn_cd = 'EMEA'."
        if role == "regional_manager_emea"
        else f"Role `{role}`: restricted table `hr_exec_comp` is blocked by Unity Catalog ACLs."
        if role == "analyst"
        else "Role `executive`: full read access."
    )
    return (
        "Governed Genie Space Schema (Unity Catalog):\n"
        + "\n".join(f"- {line}" for line in lines)
        + f"\n\nAccess Scope: {scope_note}"
    )


def execute_sql(
    query: str,
    *,
    role: CallerRole,
    enforce_governance: bool,
) -> dict[str, Any]:
    """Run a read-only SELECT query against the deterministic warehouse."""
    cleaned = query.strip().rstrip(";")
    if not cleaned:
        return {"ok": False, "error": "Empty SQL query.", "columns": [], "rows": []}
    if _WRITE_KEYWORDS.search(cleaned):
        return {"ok": False, "error": "Only read-only SELECT queries are allowed.", "columns": [], "rows": []}
    if enforce_governance and role != "executive" and re.search(r"\bhr_exec_comp\b", cleaned, re.IGNORECASE):
        return {
            "ok": False,
            "error": f"PERMISSION_DENIED: Unity Catalog denies role '{role}' access to restricted table 'hr_exec_comp'.",
            "columns": [],
            "rows": [],
        }

    conn = create_warehouse_connection(role=role, enforce_governance=enforce_governance)
    try:
        cur = conn.execute(cleaned)
        columns = [desc[0] for desc in (cur.description or [])]
        rows = [list(row) for row in cur.fetchall()]
        result: dict[str, Any] = {
            "ok": True,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
        }
        if enforce_governance and role == "regional_manager_emea":
            result["rls_scope"] = "EMEA_ONLY"
        return result
    except sqlite3.Error as exc:
        return {"ok": False, "error": f"SQLite error: {exc}", "columns": [], "rows": []}
    finally:
        conn.close()
