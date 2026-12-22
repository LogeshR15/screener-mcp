"""
Metrics derived from the statements Screener already gives us: common-size
views and a few ratios Screener's tables don't carry (net margin, interest
coverage, FCF margin, cash conversion).

All functions take rows already converted to numbers ({"label", "values"})
and return None for any year they can't compute, never 0.
"""

from typing import Optional

# Rows that are already ratios or per-share figures, so dividing them by
# sales or assets means nothing.
_NOT_AMOUNTS = ("%", "eps", "cfo/op")


def find_row(rows: list[dict], *labels: str) -> Optional[list]:
    """Values of the first row whose label matches one of `labels`
    (case-insensitive, exact first, then prefix)."""
    wanted = [label.lower() for label in labels]
    for exact in (True, False):
        for r in rows:
            label = (r.get("label") or "").strip().lower()
            if any(label == w if exact else label.startswith(w) for w in wanted):
                return r.get("values") or []
    return None


def _num(v) -> Optional[float]:
    return v if isinstance(v, (int, float)) else None


def _ratio(a, b, scale: float = 1.0, digits: int = 1) -> Optional[float]:
    a, b = _num(a), _num(b)
    if a is None or not b:
        return None
    return round(a / b * scale, digits)


def is_amount_row(label: str) -> bool:
    label = (label or "").lower()
    return not any(k in label for k in _NOT_AMOUNTS)


def common_size(rows: list[dict], base_labels: tuple[str, ...]) -> tuple[list[dict], Optional[str]]:
    """Every amount row as % of the base row (sales or total assets).
    Returns (rows, base_label_used) — base None when the base row is missing."""
    base = find_row(rows, *base_labels)
    if base is None:
        return [], None
    base_label = next(r["label"] for r in rows if r.get("values") is base)
    out = []
    for r in rows:
        if not is_amount_row(r["label"]):
            continue
        out.append({"label": f"{r['label']} % of {base_label}",
                    "values": [_ratio(v, b, 100) for v, b in zip(r["values"], base)]})
    return out, base_label


def profit_loss_derived(rows: list[dict]) -> list[dict]:
    """Net margin and interest coverage per year."""
    out = []
    sales = find_row(rows, "Sales", "Revenue")
    profit = find_row(rows, "Net Profit")
    pbt = find_row(rows, "Profit before tax")
    interest = find_row(rows, "Interest")
    if sales is not None and profit is not None:
        out.append({"label": "Net margin %", "values": [_ratio(p, s, 100) for p, s in zip(profit, sales)]})
    if pbt is not None and interest is not None:
        # EBIT ÷ interest, where EBIT = PBT + interest. Skipped when interest is nil.
        cover = []
        for p, i in zip(pbt, interest):
            p, i = _num(p), _num(i)
            cover.append(round((p + i) / i, 1) if p is not None and i and i > 0 else None)
        out.append({"label": "Interest coverage (x)", "values": cover})
    return [r for r in out if any(v is not None for v in r["values"])]


def cash_flow_derived(years: list[str], cf_rows: list[dict],
                      pl_years: list[str], pl_rows: list[dict]) -> list[dict]:
    """FCF margin and cash conversion (CFO ÷ net profit), aligning the P&L
    to the cash-flow years by column label."""
    by_year = {}
    sales = find_row(pl_rows, "Sales", "Revenue")
    profit = find_row(pl_rows, "Net Profit")
    for i, y in enumerate(pl_years):
        by_year[y] = (
            sales[i] if sales is not None and i < len(sales) else None,
            profit[i] if profit is not None and i < len(profit) else None,
        )
    fcf = find_row(cf_rows, "Free Cash Flow")
    cfo = find_row(cf_rows, "Cash from Operating Activity")
    out = []
    if fcf is not None:
        out.append({"label": "FCF margin %",
                    "values": [_ratio(f, by_year.get(y, (None, None))[0], 100) for f, y in zip(fcf, years)]})
    if cfo is not None:
        conv = []
        for c, y in zip(cfo, years):
            p = _num(by_year.get(y, (None, None))[1])
            # A ratio over a loss reads as "negative conversion", which is meaningless.
            conv.append(_ratio(c, p, 1, 2) if p and p > 0 else None)
        out.append({"label": "Cash conversion (CFO ÷ net profit, x)", "values": conv})
    return [r for r in out if any(v is not None for v in r["values"])]
