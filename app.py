"""
app.py  —  NPI Sourcing Readiness Cockpit (Streamlit UI).

Two clearly-separated layers:
  LAYER 1  EVIDENCE ENGINE   (100% real Kaggle PO data) -> benchmarks + risk.
  LAYER 2  NPI APPLICATION   (thin config the specialist owns) -> BOM + build
           plan, each line inheriting its lead time & risk from Layer 1.

Run:  streamlit run app.py
"""

from __future__ import annotations

import os
import sys
import warnings

# Keep the demo terminal clean. pandas Styler.applymap still emits a
# FutureWarning (kept for portability across the pinned pandas range); silence it.
warnings.filterwarnings("ignore", category=FutureWarning)

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

# Make src/ importable.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from load import load_raw, data_quality_summary            # noqa: E402
from benchmarks import build_benchmarks                    # noqa: E402
from risk import category_risk, supplier_risk, RISK_WEIGHTS  # noqa: E402
from scheduling import (                                    # noqa: E402
    load_bom, load_build_plan, schedule_bom, engineer_nudge_list,
    readiness_by_milestone, readiness_pct,
)
from watchlist import build_watchlist, DEFAULT_THRESHOLD_DAYS  # noqa: E402

TODAY = pd.Timestamp("2026-06-28")  # fixed "today" for a reproducible demo

st.set_page_config(page_title="NPI Sourcing Readiness Cockpit",
                   layout="wide", page_icon="🛠️")

# ---- colors ---------------------------------------------------------------
GREEN, AMBER, RED, GREY = "#1a9850", "#f0a202", "#d73027", "#888888"
STATUS_COLOR = {"On Track": GREEN, "At Risk": AMBER, "Late": RED}
TIER_COLOR = {"Low": GREEN, "Medium": "#fee08b", "High": AMBER, "Critical": RED,
              "Unknown": GREY}


# ---------------------------------------------------------------------------
# Cached data loading (Layer 1 evidence engine).
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def load_everything():
    df = load_raw(verbose=False)
    summary = data_quality_summary(df)
    cat, sup = build_benchmarks(df)
    cat_r = category_risk(cat)
    sup_r = supplier_risk(sup)
    return df, summary, cat_r, sup_r


try:
    df, summary, cat_risk, sup_risk = load_everything()
except FileNotFoundError as e:
    st.error("Could not load the real dataset.\n\n{}".format(e))
    st.info("Put the Kaggle 'Procurement KPI Analysis Dataset' CSV in `data/raw/` "
            "and reload. This tool intentionally does not fabricate PO data.")
    st.stop()

bom = load_bom()
build_plan = load_build_plan()


def style_status(val):
    return "color: white; background-color: {}".format(STATUS_COLOR.get(val, GREY))


def style_tier(val):
    return "color: black; background-color: {}".format(TIER_COLOR.get(val, GREY))


# ---------------------------------------------------------------------------
# Sidebar — the planning controls.
# ---------------------------------------------------------------------------
st.sidebar.title("🛠️ NPI Sourcing Cockpit")
st.sidebar.success(
    "REAL data loaded ✓\n\n**{rows} POs**  |  {dmin:%Y-%m-%d} → {dmax:%Y-%m-%d}\n\n"
    "{ns} suppliers · {nc} categories".format(
        rows=summary["rows"], dmin=summary["date_min"], dmax=summary["date_max"],
        ns=summary["n_suppliers"], nc=summary["n_categories"]))

milestone = st.sidebar.selectbox(
    "Build milestone", build_plan["milestone"].tolist(),
    index=len(build_plan) - 1)
percentile = st.sidebar.radio(
    "Lead-time percentile (planning number)", ["P50", "P80", "P90"],
    index=1, horizontal=True,
    help="P80 is the recommended planning number — you plan to the tail of real "
         "lead times, not the average.")
# Long-lead threshold is DATA-DRIVEN: bounds + default derived from the real
# category P80 distribution so the control is meaningful on any dataset. (The
# public Kaggle data runs ~1-3 weeks; real NDT PLM data would separate far more
# dramatically — the logic is scale-independent.)
cat_p80 = cat_risk["lead_time_p80"].dropna()
p80_max = int(np.ceil(cat_p80.max())) if not cat_p80.empty else 180
slider_max = max(p80_max + 5, 120)            # leave headroom above the data
# Default = just below the top category P80 so the longest-lead category(ies)
# always surface; fall back to the classic 90d if the data reaches that far.
data_default = int(np.floor(cat_p80.quantile(0.75))) if not cat_p80.empty else DEFAULT_THRESHOLD_DAYS
default_threshold = DEFAULT_THRESHOLD_DAYS if p80_max >= DEFAULT_THRESHOLD_DAYS else max(5, data_default)
threshold = st.sidebar.slider(
    "Long-lead threshold (days)", min_value=5, max_value=int(slider_max),
    value=int(default_threshold), step=1,
    help="Flag BOM lines whose REAL category P80 lead time is at/above this. "
         "Default adapts to the loaded data (top category P80 here ≈ {}d).".format(p80_max))
use_override = st.sidebar.checkbox("Override buffer (all lines)", value=False)
buffer_override = None
if use_override:
    buffer_override = st.sidebar.slider("Buffer override (weeks)", 0, 12, 2, 1)

st.sidebar.caption("Today (demo): {:%Y-%m-%d}".format(TODAY))

# ---- compute the selected milestone schedule ------------------------------
m_row = build_plan[build_plan["milestone"] == milestone].iloc[0]
build_need_date = m_row["build_need_date"]
sched = schedule_bom(bom, cat_risk, build_need_date, percentile, TODAY, buffer_override)
nudge = engineer_nudge_list(sched)
ready_all = readiness_by_milestone(bom, cat_risk, build_plan, percentile, TODAY, buffer_override)
watch = build_watchlist(sched, threshold)

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
st.title("NPI Sourcing Readiness Cockpit")
st.caption("Layer 1 = real PO evidence (benchmarks + delay risk) · "
           "Layer 2 = your NPI build plan + BOM inheriting that evidence. "
           "Problem framed on **timing & build prep**, not cost.")

tabs = st.tabs([
    "📊 Overview", "📣 Engineer Nudge List", "🏭 Supplier & Category Benchmarks",
    "⚠️ Delay-Risk", "⏱️ Long-Lead Watchlist", "🔎 Data Explorer",
])

# ===========================================================================
# TAB 1 — OVERVIEW
# ===========================================================================
with tabs[0]:
    st.subheader("Milestone: {}  (build need {:%Y-%m-%d}, plan @ {})".format(
        milestone, build_need_date, percentile))

    n_parts = len(sched)
    on_track = int((sched["part_status"] == "On Track").sum())
    n_at_risk = int((sched["part_status"] == "At Risk").sum())
    n_late = int((sched["part_status"] == "Late").sum())
    n_crit_cat = int((cat_risk["risk_tier"] == "Critical").sum())

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("BOM parts", n_parts)
    c2.metric("On Track %", "{:.0f}%".format(readiness_pct(sched)))
    c3.metric("At Risk", n_at_risk)
    c4.metric("Late", n_late, delta=None)
    c5.metric("Critical-risk categories", n_crit_cat)

    cc1, cc2 = st.columns([1.2, 1])
    with cc1:
        fig = px.bar(ready_all, x="milestone", y="readiness_pct",
                     text="readiness_pct", range_y=[0, 100],
                     title="Readiness % per milestone",
                     color="readiness_pct", color_continuous_scale=["#d73027", "#f0a202", "#1a9850"])
        fig.update_traces(texttemplate="%{text:.0f}%", textposition="outside")
        fig.update_layout(coloraxis_showscale=False, yaxis_title="On-Track %")
        st.plotly_chart(fig, use_container_width=True)
    with cc2:
        st.markdown("**Status mix (this milestone)**")
        mix = sched["part_status"].value_counts().reindex(
            ["On Track", "At Risk", "Late"]).fillna(0).reset_index()
        mix.columns = ["status", "count"]
        figp = px.pie(mix, names="status", values="count", hole=0.5,
                      color="status", color_discrete_map=STATUS_COLOR)
        st.plotly_chart(figp, use_container_width=True)

    # Plain-English top blocker.
    blockers = nudge[nudge["part_status"].isin(["Late", "At Risk"])]
    st.markdown("### 🔧 Top blocker")
    if blockers.empty:
        st.success("No engineering-release blockers for **{}** at {} planning. "
                   "All un-released parts still have runway.".format(milestone, percentile))
    else:
        b = blockers.iloc[0]
        st.error(
            "**{part} — {desc}** ({cat}) is **{status}**. Real {pctl} lead time "
            "**{lt:.0f} days**. Engineering must release by **{relby:%Y-%m-%d}** but is "
            "planned for **{planned:%Y-%m-%d}** (gap **{gap:+d} days**). "
            "Only **{dleft} days** left to release.".format(
                part=b["part_number"], desc=b["description"], cat=b["item_category"],
                status=b["part_status"], pctl=percentile, lt=b["lead_time_days"],
                relby=b["eng_release_by_date"], planned=b["eng_release_planned"],
                gap=int(b["gap_days"]) if pd.notna(b["gap_days"]) else 0,
                dleft=int(b["days_to_release_by"]) if pd.notna(b["days_to_release_by"]) else 0))

# ===========================================================================
# TAB 2 — ENGINEER NUDGE LIST  (the hero output)
# ===========================================================================
with tabs[1]:
    st.subheader("📣 Engineer Nudge List — {} ({} planning)".format(milestone, percentile))
    st.caption("Un-released BOM lines, most urgent first. Lead times are REAL "
               "category benchmarks. This is the weekly list you take to engineering.")

    if nudge.empty:
        st.success("Every BOM line is already Released. Nothing to nudge for this milestone.")
    else:
        view = nudge.copy()
        # Prominent 'days remaining' framing.
        view.insert(0, "days_to_release", view["days_to_release_by"])
        view["eng_release_planned"] = pd.to_datetime(view["eng_release_planned"]).dt.strftime("%Y-%m-%d")
        view["eng_release_by_date"] = pd.to_datetime(view["eng_release_by_date"]).dt.strftime("%Y-%m-%d")
        view["lead_time_days"] = view["lead_time_days"].round(0)

        styled = (view.style
                  .applymap(style_status, subset=["part_status"])
                  .applymap(style_tier, subset=["risk_tier"])
                  .format({"gap_days": "{:+.0f}", "days_to_release": "{:+.0f}",
                           "days_to_release_by": "{:+.0f}", "lead_time_days": "{:.0f}"}))
        st.dataframe(styled, width='stretch', height=430)

        st.download_button(
            "⬇️ Download Engineer Nudge List (CSV)",
            data=nudge.to_csv(index=False).encode("utf-8"),
            file_name="engineer_nudge_list_{}_{}.csv".format(milestone, percentile),
            mime="text/csv")

        late = nudge[nudge["part_status"] == "Late"]
        if not late.empty:
            st.error("🔴 {} part(s) already past the required engineering-release date: {}".format(
                len(late), ", ".join(late["part_number"].tolist())))

# ===========================================================================
# TAB 3 — SUPPLIER & CATEGORY BENCHMARKS  (real data)
# ===========================================================================
with tabs[2]:
    st.subheader("🏭 Real benchmarks from {} purchase orders".format(summary["rows"]))

    show = cat_risk.copy()
    nice = show.rename(columns={
        "Item_Category": "Category", "lead_time_p50": "LT P50",
        "lead_time_p80": "LT P80", "lead_time_p90": "LT P90",
        "lead_time_std": "LT std", "order_reliability": "Reliability",
        "avg_defect_rate": "Defect rate", "compliance_rate": "Compliance",
        "avg_price_variance_pct": "Price var%",
        "supplier_count_per_category": "# Suppliers", "is_single_source": "Single-source"})
    cols = ["Category", "LT P50", "LT P80", "LT P90", "LT std", "Reliability",
            "Defect rate", "Compliance", "Price var%", "# Suppliers", "Single-source"]
    cols = [c for c in cols if c in nice.columns]
    st.dataframe(
        nice[cols].style.format({
            "LT P50": "{:.0f}", "LT P80": "{:.0f}", "LT P90": "{:.0f}", "LT std": "{:.1f}",
            "Reliability": "{:.0%}", "Defect rate": "{:.1%}", "Compliance": "{:.0%}",
            "Price var%": "{:.1%}"}),
        width='stretch')

    st.markdown("#### Actual lead-time distribution per category")
    lt = df.dropna(subset=["actual_lead_time_days", "Item_Category"])
    if not lt.empty:
        figbox = px.box(lt, x="Item_Category", y="actual_lead_time_days",
                        points="outliers", color="Item_Category",
                        labels={"actual_lead_time_days": "Lead time (days)",
                                "Item_Category": "Category"})
        figbox.update_layout(showlegend=False)
        st.plotly_chart(figbox, use_container_width=True)

    with st.expander("Supplier-level benchmarks (real)"):
        sup_show = sup_risk.rename(columns={"Supplier": "Supplier"})
        sup_cols = ["Supplier", "n_orders", "lead_time_p80", "lead_time_std",
                    "order_reliability", "avg_defect_rate", "compliance_rate",
                    "avg_price_variance_pct"]
        sup_cols = [c for c in sup_cols if c in sup_show.columns]
        st.dataframe(sup_show[sup_cols].style.format({
            "lead_time_p80": "{:.0f}", "lead_time_std": "{:.1f}",
            "order_reliability": "{:.0%}", "avg_defect_rate": "{:.1%}",
            "compliance_rate": "{:.0%}", "avg_price_variance_pct": "{:.1%}"}),
            width='stretch')

# ===========================================================================
# TAB 4 — DELAY-RISK  (real data-driven)
# ===========================================================================
with tabs[3]:
    st.subheader("⚠️ Data-driven delay-risk (0–100) by category")
    st.caption("Weighted from real metrics: 0.30 LT P80 · 0.25 LT variability · "
               "0.20 unreliability · 0.15 defect rate · 0.10 non-compliance.")

    r = cat_risk.copy()
    rcols = ["Item_Category", "lead_time_p80", "lead_time_std", "order_reliability",
             "avg_defect_rate", "compliance_rate", "delay_risk_score", "risk_tier"]
    rcols = [c for c in rcols if c in r.columns]
    st.dataframe(
        r[rcols].style
        .applymap(style_tier, subset=["risk_tier"])
        .format({"lead_time_p80": "{:.0f}", "lead_time_std": "{:.1f}",
                 "order_reliability": "{:.0%}", "avg_defect_rate": "{:.1%}",
                 "compliance_rate": "{:.0%}", "delay_risk_score": "{:.0f}"}),
        width='stretch')

    c1, c2 = st.columns(2)
    with c1:
        figbar = px.bar(r.sort_values("delay_risk_score"), x="delay_risk_score",
                        y="Item_Category", orientation="h", color="risk_tier",
                        color_discrete_map=TIER_COLOR, text="delay_risk_score",
                        title="Delay-risk score by category")
        figbar.update_traces(texttemplate="%{text:.0f}", textposition="outside")
        st.plotly_chart(figbar, use_container_width=True)
    with c2:
        figsc = px.scatter(r, x="lead_time_p80", y="lead_time_std",
                           color="risk_tier", size="delay_risk_score",
                           text="Item_Category", color_discrete_map=TIER_COLOR,
                           labels={"lead_time_p80": "LT P80 (days)",
                                   "lead_time_std": "LT variability (std days)"},
                           title="Long AND variable = worst for build timing")
        figsc.update_traces(textposition="top center")
        st.plotly_chart(figsc, use_container_width=True)

    with st.expander("Supplier-level delay-risk (real)"):
        sr = sup_risk[["Supplier", "delay_risk_score", "risk_tier",
                       "lead_time_p80", "lead_time_std"]].copy()
        st.dataframe(sr.style.applymap(style_tier, subset=["risk_tier"]).format(
            {"delay_risk_score": "{:.0f}", "lead_time_p80": "{:.0f}",
             "lead_time_std": "{:.1f}"}), width='stretch')

# ===========================================================================
# TAB 5 — LONG-LEAD WATCHLIST
# ===========================================================================
with tabs[4]:
    st.subheader("⏱️ Long-lead early-warning watchlist (P80 ≥ {} days)".format(threshold))
    st.caption("Parts to pre-engage BEFORE design freeze. Red = flagged AND not yet released. "
               "Note: this public dataset's lead times run ~1–3 weeks, so 'long-lead' is "
               "relative here (threshold auto-set from the data); on real NDT PLM lead "
               "times the same logic separates parts by months.")

    if watch.empty:
        st.info("No BOM line has a real P80 lead time at or above {} days.".format(threshold))
    else:
        w = watch.copy()
        w["lead_time_p80"] = w["lead_time_p80"].round(0)
        if "lead_time_p90" in w.columns:
            w["lead_time_p90"] = w["lead_time_p90"].round(0)

        def highlight_row(row):
            red = bool(row.get("not_released", False))
            return ["background-color: #fde0df" if red else "" for _ in row]

        st.dataframe(
            w.style.apply(highlight_row, axis=1)
            .applymap(style_tier, subset=[c for c in ["risk_tier"] if c in w.columns])
            .format({"lead_time_p80": "{:.0f}", "lead_time_p90": "{:.0f}"}),
            width='stretch', height=380)

        st.download_button(
            "⬇️ Download Watchlist (CSV)",
            data=watch.to_csv(index=False).encode("utf-8"),
            file_name="long_lead_watchlist_{}d.csv".format(threshold),
            mime="text/csv")

# ===========================================================================
# TAB 6 — DATA EXPLORER  (raw real data)
# ===========================================================================
with tabs[5]:
    st.subheader("🔎 Raw real dataset ({} purchase orders)".format(summary["rows"]))
    f1, f2, f3 = st.columns(3)
    sup_sel = f1.multiselect("Supplier", summary["suppliers"])
    cat_sel = f2.multiselect("Category", summary["categories"])
    stat_sel = f3.multiselect("Order status", summary["statuses"])

    view = df.copy()
    if sup_sel:
        view = view[view["Supplier"].isin(sup_sel)]
    if cat_sel:
        view = view[view["Item_Category"].isin(cat_sel)]
    if stat_sel:
        view = view[view["Order_Status"].isin(stat_sel)]

    show_cols = ["PO_ID", "Supplier", "Item_Category", "Order_Status",
                 "Order_Date", "Delivery_Date", "actual_lead_time_days",
                 "Quantity", "Unit_Price", "Negotiated_Price", "price_variance_pct",
                 "Defective_Units", "defect_rate", "Compliance"]
    show_cols = [c for c in show_cols if c in view.columns]
    st.caption("Showing {} of {} rows".format(len(view), len(df)))
    st.dataframe(view[show_cols], width='stretch', height=460)
