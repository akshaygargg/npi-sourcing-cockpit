"""
load.py  —  STEP 0: Load & clean the REAL purchase-order data.

This module is the only place that touches the raw Kaggle "Procurement KPI
Analysis Dataset" (700 real anonymized purchase orders, 2022-2023). Everything
downstream consumes the tidy DataFrame this module returns.

Design goals (so it can be explained line-by-line in an interview):
  * Tolerant column mapping  -> if the CSV headers differ slightly from the
    canonical names, we map them and PRINT the mapping so it is transparent.
  * No synthetic data        -> we never fabricate purchase orders. If the file
    is missing we raise a clear error telling the user where to put it.
  * Honest lead-time math    -> rows with a missing Delivery_Date (Pending /
    Cancelled orders) are KEPT, but excluded from lead-time calculations.
"""

from __future__ import annotations

import glob
import os
import re

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Canonical schema we expect from the Kaggle Procurement KPI dataset.
# Each canonical name maps to a list of lowercase "aliases" we will accept.
# ---------------------------------------------------------------------------
CANONICAL_COLUMNS = {
    "PO_ID":            ["po_id", "po", "po_number", "purchase_order", "order_id", "id"],
    "Supplier":         ["supplier", "supplier_name", "vendor", "vendor_name"],
    "Order_Date":       ["order_date", "po_date", "created_date", "order date"],
    "Delivery_Date":    ["delivery_date", "received_date", "delivered_date", "delivery date"],
    "Item_Category":    ["item_category", "category", "item category", "commodity", "material_group"],
    "Order_Status":     ["order_status", "status", "po_status", "order status"],
    "Quantity":         ["quantity", "qty", "order_qty", "order_quantity"],
    "Unit_Price":       ["unit_price", "list_price", "price", "unit price"],
    "Negotiated_Price": ["negotiated_price", "net_price", "final_price", "negotiated price"],
    "Defective_Units":  ["defective_units", "defects", "defect_units", "rejected_units", "defective units"],
    "Compliance":       ["compliance", "is_compliant", "compliant", "compliance_status"],
}

# Values in Order_Status that mean the PO did not cleanly complete.
# Used for reliability (Step 1) and to exclude bad rows from lead-time math.
NON_DELIVERED_STATUSES = {
    "cancelled", "canceled", "pending", "partially delivered", "partial",
}

DATA_RAW_DIR = os.path.join("data", "raw")


def _normalize(name: str) -> str:
    """Lowercase + collapse separators so 'Order Date' == 'order_date'."""
    return re.sub(r"[\s\-]+", "_", str(name).strip().lower())


def find_raw_csv(raw_dir: str = DATA_RAW_DIR) -> str:
    """Return the path to the first CSV found in data/raw/, or raise."""
    matches = sorted(glob.glob(os.path.join(raw_dir, "*.csv")))
    if not matches:
        raise FileNotFoundError(
            "No CSV found in '{}'.\n".format(raw_dir)
            + "Place the REAL Kaggle 'Procurement KPI Analysis Dataset' CSV there.\n"
            + "This tool intentionally refuses to fabricate purchase-order data."
        )
    return matches[0]


def _build_column_map(actual_columns) -> dict:
    """Map actual CSV headers -> canonical names using the alias table."""
    norm_to_actual = {_normalize(c): c for c in actual_columns}
    mapping = {}
    for canonical, aliases in CANONICAL_COLUMNS.items():
        # exact canonical match first, then aliases
        candidates = [_normalize(canonical)] + aliases
        for cand in candidates:
            if cand in norm_to_actual:
                mapping[norm_to_actual[cand]] = canonical
                break
    return mapping


def load_raw(raw_dir: str = DATA_RAW_DIR, verbose: bool = True) -> pd.DataFrame:
    """
    Load + clean the real data and return a tidy DataFrame with derived fields.

    Derived REAL fields:
      actual_lead_time_days = Delivery_Date - Order_Date   (only where both exist)
      defect_rate           = Defective_Units / Quantity
      price_variance_pct    = (Unit_Price - Negotiated_Price) / Unit_Price
      is_compliant          = Compliance in {Yes, Compliant, True, ...}
    """
    path = find_raw_csv(raw_dir)
    df = pd.read_csv(path)

    # ---- tolerant column mapping (printed for transparency) ----------------
    colmap = _build_column_map(df.columns)
    renamed = {a: c for a, c in colmap.items() if a != c}
    df = df.rename(columns=colmap)

    if verbose:
        print("Loaded REAL data file: {}".format(path))
        if renamed:
            print("Column mapping applied (actual -> canonical):")
            for actual, canonical in renamed.items():
                print("    {!r:25s} -> {}".format(actual, canonical))
        else:
            print("Column names matched the canonical schema exactly.")
        missing = [c for c in CANONICAL_COLUMNS if c not in df.columns]
        if missing:
            print("WARNING: expected columns not found and left empty: {}".format(missing))

    # Ensure every canonical column exists (so downstream code is safe).
    for c in CANONICAL_COLUMNS:
        if c not in df.columns:
            df[c] = np.nan

    # ---- parse dates -------------------------------------------------------
    df["Order_Date"] = pd.to_datetime(df["Order_Date"], errors="coerce")
    df["Delivery_Date"] = pd.to_datetime(df["Delivery_Date"], errors="coerce")

    # ---- coerce numerics ---------------------------------------------------
    for c in ["Quantity", "Unit_Price", "Negotiated_Price", "Defective_Units"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    # ---- normalize text categoricals --------------------------------------
    for c in ["Supplier", "Item_Category", "Order_Status"]:
        df[c] = df[c].astype("string").str.strip()
    df["status_norm"] = df["Order_Status"].str.lower()

    # ---- derived REAL fields ----------------------------------------------
    # Lead time only where BOTH dates exist (Pending/Cancelled have no delivery).
    both_dates = df["Order_Date"].notna() & df["Delivery_Date"].notna()
    df["actual_lead_time_days"] = np.where(
        both_dates,
        (df["Delivery_Date"] - df["Order_Date"]).dt.days,
        np.nan,
    )
    # Guard against bad rows where delivery precedes order.
    df.loc[df["actual_lead_time_days"] < 0, "actual_lead_time_days"] = np.nan

    # Defect rate; avoid divide-by-zero.
    df["defect_rate"] = np.where(
        df["Quantity"].fillna(0) > 0,
        df["Defective_Units"] / df["Quantity"],
        np.nan,
    )

    # Price variance % (positive = savings vs list price).
    df["price_variance_pct"] = np.where(
        df["Unit_Price"].fillna(0) > 0,
        (df["Unit_Price"] - df["Negotiated_Price"]) / df["Unit_Price"],
        np.nan,
    )

    # Compliance flag (tolerant of Yes/Compliant/True/1).
    compliance_norm = df["Compliance"].astype("string").str.strip().str.lower()
    df["is_compliant"] = compliance_norm.isin(["yes", "compliant", "true", "1", "y"])

    # A clean flag for "did this PO complete successfully" (for reliability).
    df["is_delivered"] = ~df["status_norm"].isin(NON_DELIVERED_STATUSES)

    return df


def data_quality_summary(df: pd.DataFrame) -> dict:
    """Return a small dict of sanity-check facts about the loaded file."""
    valid_dates = df["Order_Date"].dropna()
    summary = {
        "rows": int(len(df)),
        "date_min": valid_dates.min() if not valid_dates.empty else None,
        "date_max": valid_dates.max() if not valid_dates.empty else None,
        "missing_delivery_dates": int(df["Delivery_Date"].isna().sum()),
        "n_suppliers": int(df["Supplier"].nunique(dropna=True)),
        "n_categories": int(df["Item_Category"].nunique(dropna=True)),
        "categories": sorted([c for c in df["Item_Category"].dropna().unique()]),
        "suppliers": sorted([s for s in df["Supplier"].dropna().unique()]),
        "statuses": sorted([s for s in df["Order_Status"].dropna().unique()]),
        "rows_with_lead_time": int(df["actual_lead_time_days"].notna().sum()),
    }
    return summary


def print_quality_summary(summary: dict) -> None:
    print("\n--- DATA QUALITY SUMMARY (real file) ---")
    print("Rows:                  {}".format(summary["rows"]))
    print("Order_Date range:      {}  ->  {}".format(summary["date_min"], summary["date_max"]))
    print("Missing delivery dates:{}".format(summary["missing_delivery_dates"]))
    print("Rows with lead time:   {}".format(summary["rows_with_lead_time"]))
    print("Suppliers ({}):         {}".format(summary["n_suppliers"], summary["suppliers"]))
    print("Categories ({}):        {}".format(summary["n_categories"], summary["categories"]))
    print("Order statuses:        {}".format(summary["statuses"]))
    print("----------------------------------------\n")


if __name__ == "__main__":
    _df = load_raw()
    print_quality_summary(data_quality_summary(_df))
