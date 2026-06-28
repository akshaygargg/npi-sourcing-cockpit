"""
scheduling.py  —  LAYER 2 / STEP 4 (Spine A): backward scheduling + readiness.

This is where Layer 1 (real evidence) meets Layer 2 (the NPI application).

Each BOM line is tagged to a REAL Item_Category. At runtime the line INHERITS:
  * its planning lead time  -> lead_time_pXX from the real category benchmark
  * its delay-risk score    -> from risk.py for that category
The only hand-maintained operational fields are the engineering-release status
and dates (these never exist in public PO data — in real life they come from PLM).

Backward scheduling, from the build need date:
  order_by_date       = build_need_date - (lead_time_days + buffer_wks*7)
  eng_release_by_date = order_by_date   - (rfq_cycle_wks*7)
  days_to_release_by  = (eng_release_by_date - today).days
  gap_days            = (eng_release_planned - eng_release_by_date).days
                        (negative = engineering's current plan is already too late)
"""

from __future__ import annotations

import os

import numpy as np
import pandas as pd

from benchmarks import PERCENTILE_COLUMN

BOM_PATH = os.path.join("data", "config", "npi_bom.csv")
BUILD_PLAN_PATH = os.path.join("data", "config", "build_plan.csv")


def load_bom(path: str = BOM_PATH) -> pd.DataFrame:
    bom = pd.read_csv(path)
    bom["eng_release_planned"] = pd.to_datetime(bom["eng_release_planned"], errors="coerce")
    for c in ["qty_per_build", "rfq_cycle_wks", "buffer_wks"]:
        bom[c] = pd.to_numeric(bom[c], errors="coerce")
    bom["item_category"] = bom["item_category"].astype(str).str.strip()
    bom["eng_release_status"] = bom["eng_release_status"].astype(str).str.strip()
    return bom


def load_build_plan(path: str = BUILD_PLAN_PATH) -> pd.DataFrame:
    bp = pd.read_csv(path)
    bp["build_need_date"] = pd.to_datetime(bp["build_need_date"], errors="coerce")
    return bp


def _status(row, today: pd.Timestamp) -> str:
    released = str(row["eng_release_status"]).strip().lower() == "released"
    order_by = row["order_by_date"]
    rel_by = row["eng_release_by_date"]
    if released:
        # Already released: on track if we still have time to place the order.
        return "On Track" if (pd.notna(order_by) and order_by >= today) else "At Risk"
    # Not released yet -> the release date is what matters.
    if pd.notna(rel_by) and rel_by < today:
        return "Late"
    if pd.notna(rel_by) and (rel_by - today).days <= 14:
        return "At Risk"
    return "On Track"


def schedule_bom(
    bom: pd.DataFrame,
    category_risk_table: pd.DataFrame,
    build_need_date: pd.Timestamp,
    percentile: str = "P80",
    today: pd.Timestamp = None,
    buffer_override_wks=None,
) -> pd.DataFrame:
    """
    Backward-schedule every BOM line against a single milestone build date.

    category_risk_table: output of risk.category_risk(...) — must contain
        Item_Category, lead_time_p50/p80/p90, delay_risk_score, risk_tier,
        is_single_source.
    percentile: 'P50' | 'P80' | 'P90' — which real lead time to plan to.
    """
    if today is None:
        today = pd.Timestamp.today().normalize()
    build_need_date = pd.Timestamp(build_need_date).normalize()
    lt_col = PERCENTILE_COLUMN[percentile]

    # Slim view of the real category evidence to join onto each BOM line.
    risk_cols = ["Item_Category", "lead_time_p50", "lead_time_p80",
                 "lead_time_p90", "lead_time_std", "order_reliability",
                 "delay_risk_score", "risk_tier", "is_single_source"]
    # Keep order, drop dups, keep only columns that exist (lt_col is already one
    # of the percentile columns above, so no duplicate is introduced).
    seen = set()
    risk_cols = [c for c in risk_cols
                 if c in category_risk_table.columns and not (c in seen or seen.add(c))]
    ev = category_risk_table[risk_cols].rename(columns={"Item_Category": "item_category"})

    out = bom.merge(ev, on="item_category", how="left")

    # Lead time inherited from the REAL benchmark (chosen percentile).
    out["lead_time_days"] = out[lt_col]
    # Flag categories with no real benchmark match (e.g. BOM tag typo).
    out["benchmark_found"] = out["lead_time_days"].notna()

    buf_wks = out["buffer_wks"] if buffer_override_wks is None else float(buffer_override_wks)
    out["buffer_days"] = buf_wks * 7
    out["rfq_days"] = out["rfq_cycle_wks"] * 7

    # Backward schedule.
    out["order_by_date"] = build_need_date - pd.to_timedelta(
        out["lead_time_days"].fillna(0) + out["buffer_days"], unit="D")
    out["eng_release_by_date"] = out["order_by_date"] - pd.to_timedelta(out["rfq_days"], unit="D")

    out["days_to_release_by"] = (out["eng_release_by_date"] - today).dt.days
    out["gap_days"] = (out["eng_release_planned"] - out["eng_release_by_date"]).dt.days

    out["build_need_date"] = build_need_date
    out["planning_percentile"] = percentile
    out["part_status"] = out.apply(lambda r: _status(r, today), axis=1)

    return out


def readiness_pct(scheduled: pd.DataFrame) -> float:
    """Share of BOM lines that are On Track for this milestone."""
    if scheduled.empty:
        return 0.0
    return 100.0 * (scheduled["part_status"] == "On Track").mean()


def readiness_by_milestone(
    bom: pd.DataFrame,
    category_risk_table: pd.DataFrame,
    build_plan: pd.DataFrame,
    percentile: str = "P80",
    today: pd.Timestamp = None,
    buffer_override_wks=None,
) -> pd.DataFrame:
    """Readiness % for every milestone in the build plan (for the Overview bar)."""
    rows = []
    for _, m in build_plan.iterrows():
        sched = schedule_bom(bom, category_risk_table, m["build_need_date"],
                             percentile, today, buffer_override_wks)
        rows.append({
            "milestone": m["milestone"],
            "build_need_date": m["build_need_date"],
            "readiness_pct": round(readiness_pct(sched), 1),
            "n_late": int((sched["part_status"] == "Late").sum()),
            "n_at_risk": int((sched["part_status"] == "At Risk").sum()),
            "n_on_track": int((sched["part_status"] == "On Track").sum()),
        })
    return pd.DataFrame(rows)


# Columns shown on the HERO output (the Engineer Nudge List).
NUDGE_COLUMNS = [
    "part_number", "description", "item_category", "lead_time_days",
    "planning_percentile", "eng_release_planned", "eng_release_by_date",
    "days_to_release_by", "gap_days", "eng_release_status",
    "risk_tier", "is_single_source", "part_status",
]


def engineer_nudge_list(scheduled: pd.DataFrame) -> pd.DataFrame:
    """
    THE HERO OUTPUT. Lines whose engineering is NOT yet released, sorted by
    days_to_release_by ascending (most urgent first). This is the weekly list
    the sourcing specialist takes to engineering.
    """
    nudge = scheduled[scheduled["eng_release_status"].str.lower() != "released"].copy()
    nudge = nudge.sort_values("days_to_release_by", ascending=True, na_position="last")
    cols = [c for c in NUDGE_COLUMNS if c in nudge.columns]
    return nudge[cols].reset_index(drop=True)


if __name__ == "__main__":
    from load import load_raw
    from benchmarks import build_benchmarks
    from risk import category_risk
    _df = load_raw(verbose=False)
    cat, _ = build_benchmarks(_df)
    cat_r = category_risk(cat)
    bom = load_bom()
    bp = load_build_plan()
    today = pd.Timestamp("2026-06-28")
    print(readiness_by_milestone(bom, cat_r, bp, "P80", today).to_string(index=False))
    sched = schedule_bom(bom, cat_r, bp.iloc[-1]["build_need_date"], "P80", today)
    print("\nENGINEER NUDGE LIST (Production):")
    print(engineer_nudge_list(sched).to_string(index=False))
