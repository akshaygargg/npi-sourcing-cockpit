# NPI Sourcing Readiness Cockpit

A working prototype for a **Sourcing Specialist at an NDT (non-destructive
testing) equipment manufacturer** (Waygate Technologies / Baker Hughes style:
radiography, CT, remote visual inspection, ultrasound, eddy current — low-volume,
high-mix, heavily engineered electromechanical hardware).

**The problem this tool solves is not cost — it's timing & build preparation.**
Long-lead, single-source parts get stuck waiting on engineering release and
threaten the build schedule. This cockpit pushes engineering to release the right
items at the right time and aligns that with the build plan.

---

## Architecture — two clearly separated layers

### Layer 1 — Evidence Engine (100% REAL data)
Computes supplier and category benchmarks from real purchase-order history
(Kaggle **Procurement KPI Analysis Dataset** — 700 anonymized POs, 2022–2023).
This is the quantitative backbone. No numbers are hand-entered here.

- `src/load.py` — load + clean the real CSV (tolerant column mapping, derived
  fields: actual lead time, defect rate, price variance, compliance).
- `src/benchmarks.py` — lead-time P50/P80/P90, variability, order reliability,
  defect rate, compliance, price variance, single-source inference — by
  **Item_Category** and by **Supplier**.
- `src/risk.py` — a 0–100 **delay-risk score** from real metrics (see formula
  below).

### Layer 2 — NPI Application (thin config the sourcing specialist owns)
A small build plan + a bill of materials. Each BOM line is **tagged to a real
Item_Category** and **inherits** its lead-time benchmark and risk score from
Layer 1 at runtime. The only manually maintained operational fields are the
**engineering-release status & dates** (these never exist in public PO data — in
real life they come from PLM).

- `data/config/build_plan.csv` — three milestones (Prototype / Pilot / Production).
- `data/config/npi_bom.csv` — ~10-line BOM for a new industrial video borescope.
- `src/scheduling.py` — backward scheduling + readiness, and the **Engineer
  Nudge List** (the hero output).
- `src/watchlist.py` — long-lead early-warning watchlist.
- `app.py` — Streamlit UI (6 tabs).

---

## Run steps

```bash
pip install -r requirements.txt
streamlit run app.py
```

> **The real data is already in `data/raw/`**
> (`Procurement_KPI_Analysis_Dataset.csv`, 777 purchase orders, 2022–2024,
> from Kaggle's *Procurement KPI Analysis Dataset* by `shahriarkabir`). The app
> loads the first `*.csv` it finds there. To swap in a refreshed copy, just drop
> it in `data/raw/`. The tool **intentionally refuses to fabricate
> purchase-order data** — if `data/raw/` is empty it shows an error telling you
> where to put the file. Columns: `PO_ID, Supplier, Order_Date, Delivery_Date,
> Item_Category, Order_Status, Quantity, Unit_Price, Negotiated_Price,
> Defective_Units, Compliance` (slightly different names are auto-mapped and the
> mapping is printed).

### A note on the public dataset's scale (read before the demo)
This public dataset's **absolute lead times are short (~1–3 weeks; category P80s
all ~16–17 days)** and reliability/defects/compliance vary more than lead time.
So in this data the **delay-risk ranking is driven mostly by reliability and
defects** (Raw Materials tops it), and the long-lead watchlist threshold is
**auto-set from the data** (≈16 days here) rather than a fixed 90 days — otherwise
the watchlist would be empty. The cockpit's logic is **scale-independent**: on
real NDT PLM lead times (months for engineered single-source parts) the same
backward-scheduling and watchlist would separate parts dramatically. This is a
good interview talking point — the tool reads whatever the evidence actually says
instead of assuming the long-lead story.

Optional sanity check from the command line:

```bash
python selfcheck.py        # loads real CSV, computes everything, prints summary
python src/load.py         # data-quality summary only
python src/scheduling.py   # readiness + Engineer Nudge List for Production
```

---

## Delay-risk formula (explainable in an interview)

Per category (and per supplier), each factor is min-max normalized to 0–1 across
the rows, then weighted:

| Factor | Meaning | Weight |
|---|---|---|
| `lead_time_p80` | longer planning lead time = riskier | 0.30 |
| `lead_time_std` | more variable delivery = riskier | 0.25 |
| `1 - order_reliability` | more cancelled/pending/partial POs = riskier | 0.20 |
| `avg_defect_rate` | more defects / rework = riskier | 0.15 |
| `1 - compliance_rate` | less compliant = riskier | 0.10 |

`delay_risk_score = 100 × weighted_sum` → **0–25 Low · 26–50 Medium · 51–75 High
· 76–100 Critical**. Every input is a real, measured PO metric — nothing is
assumed.

---

## Backward scheduling (per BOM line, per milestone)

```
lead_time_days      = real benchmark lead time for the line's category (P50/P80/P90 toggle)
order_by_date       = build_need_date - (lead_time_days + buffer_wks*7)
eng_release_by_date = order_by_date   - (rfq_cycle_wks*7)
days_to_release_by  = eng_release_by_date - today
gap_days            = eng_release_planned - eng_release_by_date   (negative = already too late)
```

`part_status`: **On Track** (released & still time to order) · **At Risk**
(release-by within 14 days, not released) · **Late** (release-by already past, not
released). **Readiness %** = share of On-Track lines per milestone.

---

## The six tabs

1. **Overview** — KPI cards, readiness per milestone, plain-English top blocker.
2. **Engineer Nudge List** — the hero table: un-released lines sorted by urgency,
   color-coded, CSV download.
3. **Supplier & Category Benchmarks** — real KPIs + lead-time box plots.
4. **Delay-Risk** — real risk scores, bar by tier, scatter of P80 vs variability.
5. **Long-Lead Watchlist** — pre-engage list (red = flagged & not released).
6. **Data Explorer** — the raw real dataset with filters.

Colors: green = On Track · amber = At Risk · red = Late / Critical.

`today` is fixed at **2026-06-28** for a reproducible live demo.
