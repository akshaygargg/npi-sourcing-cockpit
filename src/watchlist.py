"""
watchlist.py  —  LAYER 2 / STEP 5 (Feature B): long-lead early-warning.

Using the REAL category benchmarks, flag every BOM line whose category P80 lead
time is at or above a user-adjustable threshold (default 90 days) as "pre-engage."
These are the parts you must chase the supplier/engineer on BEFORE design freeze,
because once they are on the critical path you cannot recover the schedule.

A flagged line that is NOT yet "Released" is the dangerous combination — highlight
it in red in the UI. Ranked by P80 lead time descending.
"""

from __future__ import annotations

import pandas as pd


DEFAULT_THRESHOLD_DAYS = 90


def _recommended_action(row) -> str:
    released = str(row["eng_release_status"]).strip().lower() == "released"
    single = bool(row.get("is_single_source", False))
    if not released and single:
        return "PRE-ENGAGE NOW: single-source + long lead, not yet released — chase engineering + supplier before freeze"
    if not released:
        return "Pre-engage supplier and push engineering release early"
    if single:
        return "Released but single-source — secure capacity / place long-lead PO early"
    return "Monitor — released, place order on schedule"


def build_watchlist(
    scheduled: pd.DataFrame,
    threshold_days: int = DEFAULT_THRESHOLD_DAYS,
) -> pd.DataFrame:
    """
    Build the long-lead watchlist from an already-scheduled BOM (so it shares the
    same inherited real lead times). Filters to lead_time_p80 >= threshold.
    """
    df = scheduled.copy()
    # Always evaluate the watchlist against the real P80 (the planning tail),
    # regardless of the percentile chosen for the schedule view.
    df["watch_flag"] = df["lead_time_p80"] >= threshold_days
    flagged = df[df["watch_flag"]].copy()
    if flagged.empty:
        return flagged

    flagged["not_released"] = flagged["eng_release_status"].str.lower() != "released"
    flagged["recommended_action"] = flagged.apply(_recommended_action, axis=1)
    flagged = flagged.sort_values("lead_time_p80", ascending=False)

    cols = [
        "part_number", "description", "item_category", "lead_time_p80",
        "lead_time_p90", "is_single_source", "eng_release_status",
        "not_released", "risk_tier", "part_status", "recommended_action",
    ]
    cols = [c for c in cols if c in flagged.columns]
    return flagged[cols].reset_index(drop=True)


if __name__ == "__main__":
    import pandas as pd
    from load import load_raw
    from benchmarks import build_benchmarks
    from risk import category_risk
    from scheduling import load_bom, load_build_plan, schedule_bom
    _df = load_raw(verbose=False)
    cat, _ = build_benchmarks(_df)
    cat_r = category_risk(cat)
    bom = load_bom()
    bp = load_build_plan()
    sched = schedule_bom(bom, cat_r, bp.iloc[-1]["build_need_date"], "P80",
                         pd.Timestamp("2026-06-28"))
    print(build_watchlist(sched, 90).to_string(index=False))
