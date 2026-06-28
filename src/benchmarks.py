"""
benchmarks.py  —  LAYER 1 / STEP 1: REAL supplier & category benchmarks.

This is the quantitative backbone. Every number here is computed from the real
purchase-order history loaded by load.py. Nothing is hand-entered.

We aggregate by Item_Category and by Supplier and compute the KPIs the sourcing
specialist actually plans against. The key planning number is lead_time_p80 —
the 80th-percentile real lead time (you plan to the tail, not the average,
because the tail is what blows up the build schedule).
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _percentile(series: pd.Series, q: float) -> float:
    """NaN-safe percentile in days; returns np.nan if no data."""
    s = series.dropna()
    if s.empty:
        return np.nan
    return float(np.percentile(s, q))


def _aggregate(df: pd.DataFrame, group_col: str) -> pd.DataFrame:
    """Compute the benchmark KPI table for a given grouping column."""
    rows = []
    for key, g in df.groupby(group_col, dropna=True):
        lt = g["actual_lead_time_days"]
        n_orders = len(g)
        n_failed = int((~g["is_delivered"]).sum())  # Cancelled/Pending/Partial
        rows.append({
            group_col: key,
            "n_orders": n_orders,
            "n_orders_with_lead_time": int(lt.notna().sum()),
            "lead_time_p50": _percentile(lt, 50),
            "lead_time_p80": _percentile(lt, 80),
            "lead_time_p90": _percentile(lt, 90),
            "lead_time_mean": float(lt.mean()) if lt.notna().any() else np.nan,
            # Variability is the real "will it be late" driver.
            "lead_time_std": float(lt.std(ddof=0)) if lt.notna().sum() > 1 else 0.0,
            # Reliability = share of POs that did NOT fail (cancel/pend/partial).
            "order_reliability": 1.0 - (n_failed / n_orders) if n_orders else np.nan,
            "avg_defect_rate": float(g["defect_rate"].mean()) if g["defect_rate"].notna().any() else np.nan,
            "compliance_rate": float(g["is_compliant"].mean()) if n_orders else np.nan,
            "avg_price_variance_pct": float(g["price_variance_pct"].mean()) if g["price_variance_pct"].notna().any() else np.nan,
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values("lead_time_p80", ascending=False, na_position="last").reset_index(drop=True)


def category_benchmarks(df: pd.DataFrame) -> pd.DataFrame:
    """Benchmark table grouped by Item_Category, plus single-source flag."""
    cat = _aggregate(df, "Item_Category")
    if cat.empty:
        return cat

    # supplier_count_per_category -> categories served by only 1 supplier in the
    # real data are treated as single-source (a structural delay/risk driver).
    supplier_counts = (
        df.dropna(subset=["Item_Category"])
        .groupby("Item_Category")["Supplier"]
        .nunique(dropna=True)
        .rename("supplier_count_per_category")
    )
    cat = cat.merge(supplier_counts, on="Item_Category", how="left")
    cat["is_single_source"] = cat["supplier_count_per_category"] <= 1
    return cat


def supplier_benchmarks(df: pd.DataFrame) -> pd.DataFrame:
    """Benchmark table grouped by Supplier."""
    return _aggregate(df, "Supplier")


def build_benchmarks(df: pd.DataFrame):
    """Convenience: return (category_table, supplier_table)."""
    return category_benchmarks(df), supplier_benchmarks(df)


# Columns that represent lead-time percentiles, exposed for the P50/P80/P90 toggle.
PERCENTILE_COLUMN = {
    "P50": "lead_time_p50",
    "P80": "lead_time_p80",
    "P90": "lead_time_p90",
}


if __name__ == "__main__":
    from load import load_raw
    _df = load_raw(verbose=False)
    cat, sup = build_benchmarks(_df)
    print("CATEGORY BENCHMARKS:\n", cat.to_string(index=False))
    print("\nSUPPLIER BENCHMARKS (head):\n", sup.head().to_string(index=False))
