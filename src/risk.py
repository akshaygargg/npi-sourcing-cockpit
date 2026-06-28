"""
risk.py  —  LAYER 1 / STEP 2 (Feature D): data-driven DELAY-RISK score.

We turn the real benchmark KPIs into a single 0-100 delay_risk_score per
category (and per supplier). This is NOT a cost score — the hiring manager said
cost is not the problem; timing is. So every factor measures "will this part be
late / cause a build slip."

FORMULA (explainable line-by-line in an interview):
  For each factor, min-max normalize across the rows to 0..1, then weight:
      0.30 * norm(lead_time_p80)           longer planning lead time  = riskier
      0.25 * norm(lead_time_std)           more variable delivery     = riskier
      0.20 * norm(1 - order_reliability)   more failed/late orders    = riskier
      0.15 * norm(avg_defect_rate)         more defects (rework)      = riskier
      0.10 * norm(1 - compliance_rate)     less compliant             = riskier
  delay_risk_score = 100 * weighted_sum

  Min-max normalization: (x - min) / (max - min), computed per factor across the
  rows in the table so the worst real category maps to 1.0 and the best to 0.0.
  If a factor has no spread (max == min) it contributes 0 (it cannot discriminate).

TIERS:  0-25 Low | 26-50 Medium | 51-75 High | 76-100 Critical
"""

from __future__ import annotations

import numpy as np
import pandas as pd

RISK_WEIGHTS = {
    "lead_time_p80": 0.30,
    "lead_time_std": 0.25,
    "unreliability": 0.20,   # 1 - order_reliability
    "avg_defect_rate": 0.15,
    "noncompliance": 0.10,   # 1 - compliance_rate
}


def _minmax(s: pd.Series) -> pd.Series:
    """Min-max normalize to 0..1; if no spread, return all zeros."""
    s = s.astype(float)
    lo, hi = s.min(skipna=True), s.max(skipna=True)
    if not np.isfinite(lo) or not np.isfinite(hi) or hi == lo:
        return pd.Series(np.zeros(len(s)), index=s.index)
    return (s - lo) / (hi - lo)


def tier_for_score(score: float) -> str:
    if pd.isna(score):
        return "Unknown"
    if score <= 25:
        return "Low"
    if score <= 50:
        return "Medium"
    if score <= 75:
        return "High"
    return "Critical"


def add_delay_risk(bench: pd.DataFrame) -> pd.DataFrame:
    """
    Given a benchmark table (category or supplier) with the required KPI columns,
    append delay_risk_score (0-100) and risk_tier.
    """
    if bench is None or bench.empty:
        return bench

    out = bench.copy()
    # Build the two derived "bad is high" factors.
    out["unreliability"] = 1.0 - out["order_reliability"].fillna(0.0)
    out["noncompliance"] = 1.0 - out["compliance_rate"].fillna(1.0)

    # Fill defect NaNs with 0 (no observed defects = not a defect-driven risk).
    defect = out["avg_defect_rate"].fillna(0.0)

    norm = pd.DataFrame(index=out.index)
    norm["lead_time_p80"] = _minmax(out["lead_time_p80"])
    norm["lead_time_std"] = _minmax(out["lead_time_std"])
    norm["unreliability"] = _minmax(out["unreliability"])
    norm["avg_defect_rate"] = _minmax(defect)
    norm["noncompliance"] = _minmax(out["noncompliance"])

    weighted = sum(norm[f] * w for f, w in RISK_WEIGHTS.items())
    out["delay_risk_score"] = (100.0 * weighted).round(1)
    out["risk_tier"] = out["delay_risk_score"].apply(tier_for_score)

    # Keep the normalized contributions around for an explainable breakdown.
    for f in RISK_WEIGHTS:
        out["contrib_" + f] = (100.0 * norm[f] * RISK_WEIGHTS[f]).round(1)

    return out.sort_values("delay_risk_score", ascending=False).reset_index(drop=True)


def category_risk(category_bench: pd.DataFrame) -> pd.DataFrame:
    return add_delay_risk(category_bench)


def supplier_risk(supplier_bench: pd.DataFrame) -> pd.DataFrame:
    return add_delay_risk(supplier_bench)


if __name__ == "__main__":
    from load import load_raw
    from benchmarks import build_benchmarks
    _df = load_raw(verbose=False)
    cat, sup = build_benchmarks(_df)
    cat_r = category_risk(cat)
    cols = ["Item_Category", "lead_time_p80", "lead_time_std",
            "order_reliability", "delay_risk_score", "risk_tier"]
    print(cat_r[cols].to_string(index=False))
