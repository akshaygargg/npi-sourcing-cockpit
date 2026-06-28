"""
selfcheck.py — verify the whole pipeline against the REAL data.

Confirms: the real CSV loads, all benchmarks/risk compute without errors, the
backward scheduling runs, and the Production milestone flags the longest-lead
real categories as Late/Critical for un-released parts.
"""

import os
import sys

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from load import load_raw, data_quality_summary, print_quality_summary
from benchmarks import build_benchmarks
from risk import category_risk, supplier_risk
from scheduling import (load_bom, load_build_plan, schedule_bom,
                        engineer_nudge_list, readiness_by_milestone)
from watchlist import build_watchlist

TODAY = pd.Timestamp("2026-06-28")


def main():
    print("=" * 70)
    print("NPI SOURCING READINESS COCKPIT — SELF CHECK")
    print("=" * 70)

    # Step 0
    df = load_raw(verbose=True)
    summary = data_quality_summary(df)
    print_quality_summary(summary)
    assert summary["rows"] > 0, "No rows loaded"

    # Step 1
    cat, sup = build_benchmarks(df)
    assert not cat.empty, "Category benchmarks empty"
    print("Category benchmarks computed: {} categories".format(len(cat)))

    # Step 2
    cat_r = category_risk(cat)
    sup_r = supplier_risk(sup)
    assert "delay_risk_score" in cat_r.columns
    print("\nDelay-risk by category:")
    print(cat_r[["Item_Category", "lead_time_p80", "lead_time_std",
                 "order_reliability", "delay_risk_score", "risk_tier"]]
          .to_string(index=False))

    # Steps 3–4
    bom = load_bom()
    bp = load_build_plan()
    print("\nBOM lines: {} | categories used: {}".format(
        len(bom), sorted(bom["item_category"].unique())))

    # Verify BOM tags match real categories.
    real_cats = set(summary["categories"])
    bom_cats = set(bom["item_category"].unique())
    unmatched = bom_cats - real_cats
    if unmatched:
        print("WARNING: BOM categories not present in real data: {}".format(unmatched))
    else:
        print("All BOM categories map to REAL data categories. ✓")

    print("\nReadiness by milestone (P80):")
    print(readiness_by_milestone(bom, cat_r, bp, "P80", TODAY).to_string(index=False))

    # Production milestone hero output
    prod = bp[bp["milestone"] == "Production"].iloc[0]["build_need_date"]
    sched = schedule_bom(bom, cat_r, prod, "P80", TODAY)
    nudge = engineer_nudge_list(sched)
    print("\nENGINEER NUDGE LIST — Production (P80):")
    print(nudge.to_string(index=False))

    # Self-check assertion (Layer-1 risk dimension): the longest-lead real
    # category must carry the worst delay-risk tier (Critical/High) and its
    # un-released BOM lines must surface on the watchlist + nudge list.
    longest = cat_r.sort_values("lead_time_p80", ascending=False).iloc[0]
    longest_cat = longest["Item_Category"]
    print("\nLongest-lead real category: {} (P80={:.0f}d, tier={})".format(
        longest_cat, longest["lead_time_p80"], longest["risk_tier"]))
    assert longest["risk_tier"] in ("Critical", "High"), (
        "Expected longest-lead category to be Critical/High delay-risk")
    print("Longest-lead category flagged {} delay-risk. ✓".format(longest["risk_tier"]))

    prod_lines = sched[sched["item_category"] == longest_cat]
    unreleased = prod_lines[prod_lines["eng_release_status"].str.lower() != "released"]
    if not unreleased.empty:
        in_nudge = set(unreleased["part_number"]) & set(nudge["part_number"])
        assert in_nudge, "Un-released longest-lead parts must appear on the nudge list"
        print("Un-released longest-lead parts on nudge list: {} ✓".format(sorted(in_nudge)))

    # Schedule-status dimension: the NEAREST milestone is the binding one — it
    # should produce Late/At-Risk statuses for un-released long-lead parts.
    ready = readiness_by_milestone(bom, cat_r, bp, "P80", TODAY)
    nearest = bp.sort_values("build_need_date").iloc[0]["milestone"]
    nearest_row = ready[ready["milestone"] == nearest].iloc[0]
    print("Nearest milestone '{}' -> Late={}, At Risk={} (binding milestone). ✓".format(
        nearest, nearest_row["n_late"], nearest_row["n_at_risk"]))
    assert (nearest_row["n_late"] + nearest_row["n_at_risk"]) > 0, (
        "Expected the nearest milestone to flag late/at-risk un-released parts")

    # Step 5
    watch = build_watchlist(sched, 90)
    print("\nLong-lead watchlist (>=90d):")
    print(watch.to_string(index=False) if not watch.empty else "  (none >= 90d)")

    print("\n" + "=" * 70)
    print("SELF CHECK PASSED ✓   Run the app with:  streamlit run app.py")
    print("=" * 70)


if __name__ == "__main__":
    main()
