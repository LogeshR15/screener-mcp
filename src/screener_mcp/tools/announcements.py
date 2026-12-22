"""
Company announcements — fetch and filter NSE corporate disclosures.
"""

import logging
import re
from datetime import datetime, timedelta

from ..core.company_page import resolve_nse_symbol
from ..core.envelope import ToolError, ToolResult
from ..core.nse_client import get_nse_client

logger = logging.getLogger(__name__)

# Checked in order. Rating categories come first: their filings often mention
# NCDs or results ("rating for NCDs"), which would otherwise win. NSE files ESG
# scores under "Credit Rating" too, so ESG is split out before credit ratings.
_CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "esg_rating": ["esg score", "esg rating", "esg risk", "esg ratings"],
    "credit_rating": ["credit rating", "rating action", "crisil", "icra", "care ratings", "india ratings",
                      "rating agency", "acuite", "brickwork", "infomerics"],
    "results": ["financial results", "quarterly results", "annual results", "q1", "q2", "q3", "q4", "half year"],
    "board_meeting": ["board meeting", "board of directors"],
    "dividend": ["dividend"],
    "insider_trading": ["insider trading", "promoter", "bulk deal", "block deal", "sast"],
    "agm": ["agm", "annual general meeting", "egm", "extraordinary general meeting"],
    "acquisition": ["acquisition", "merger", "demerger", "amalgamation", "takeover"],
    "buyback": ["buyback", "buy-back", "share repurchase"],
    "fund_raise": ["rights issue", "ipo", "fpo", "ncd", "debenture", "preferential allotment"],
}

# Rating actions are infrequent (often 1-2 a year), so a 30-day default window
# usually finds nothing — these categories default to two years.
_DEFAULT_DAYS = {"credit_rating": 730, "esg_rating": 730, "corporate_actions": 1825}

# corporate_actions comes from NSE's corporate-actions feed (ex/record dates),
# not from announcement headlines, so it's handled separately.
CORPORATE_ACTIONS = "corporate_actions"


def _categorize(headline: str, subject: str) -> str:
    text = (headline + " " + subject).lower()
    for cat, keywords in _CATEGORY_KEYWORDS.items():
        if any(kw in text for kw in keywords):
            return cat
    return "general"


def _within_days(date_str: str, days: int) -> bool:
    """Return True if date_str falls within the last N days."""
    for fmt in ["%d-%b-%Y %H:%M:%S", "%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y", "%b %d, %Y", "%d %b %Y"]:
        try:
            dt = datetime.strptime(date_str.strip(), fmt)
            return (datetime.now() - dt).days <= days
        except ValueError:
            continue
    return True  # include if unparseable


# One dividend component per match: "Interim Dividend - Rs 8", "Int Div Rs 4",
# "Special Dividend - Rs 67", "AGM/Dividend Rs 27/-".
_DIVIDEND_RE = re.compile(r"\b(interim|special|final|int)?\s*div(?:idend)?\b[^\d₹]{0,12}?(?:rs\.?|₹)\s*([\d.]+)", re.I)
_RATIO_RE = re.compile(r"(\d+)\s*:\s*(\d+)")
_SPLIT_RE = re.compile(r"from\s*(?:rs\.?|₹)\s*([\d.]+).*?to\s*(?:rs\.?|₹)\s*([\d.]+)", re.I)
_PREMIUM_RE = re.compile(r"premium\s*(?:of\s*)?(?:rs\.?|₹)\s*([\d.]+)", re.I)


def _parse_ex_date(text: str) -> datetime | None:
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime((text or "").strip(), fmt)
        except ValueError:
            continue
    return None


def _fiscal_year(dt: datetime) -> str:
    """Indian fiscal year (April-March) an ex-date falls in: 15-Jun-2025 → FY2026."""
    return f"FY{dt.year + 1 if dt.month >= 4 else dt.year}"


def parse_corporate_action(subject: str) -> dict:
    """Classify one NSE corporate-action subject and pull out its numbers."""
    text = subject or ""
    low = text.lower()
    out: dict = {"type": "other"}
    components = []
    for m in _DIVIDEND_RE.finditer(text):
        kind = (m.group(1) or "").lower()
        kind = "interim" if kind in ("interim", "int") else "special" if kind == "special" else "final"
        try:
            components.append({"kind": kind, "per_share_inr": float(m.group(2).rstrip("."))})
        except ValueError:
            continue
    ratio = _RATIO_RE.search(text)
    if "bonus" in low:
        out["type"] = "bonus"
        if ratio:
            out["ratio"] = f"{ratio.group(1)}:{ratio.group(2)}"
    elif "split" in low or "sub-division" in low or "sub division" in low:
        out["type"] = "split"
        if (m := _SPLIT_RE.search(text)):
            out["face_value_from"], out["face_value_to"] = float(m.group(1)), float(m.group(2))
    elif "buy back" in low or "buyback" in low or "buy-back" in low:
        out["type"] = "buyback"
    elif "rights" in low:
        out["type"] = "rights"
        if ratio:
            out["ratio"] = f"{ratio.group(1)}:{ratio.group(2)}"
        if (m := _PREMIUM_RE.search(text)):
            out["premium_inr"] = float(m.group(1).rstrip("."))
    elif "demerger" in low or "scheme of arrangement" in low:
        out["type"] = "demerger"
    elif components:
        out["type"] = "dividend"
    elif "annual general meeting" in low or "agm" in low:
        out["type"] = "agm"
    if components:
        # A bonus can come with a dividend ("Bonus 1:1 /Dividend- Rs 29").
        out["dividend_per_share_inr"] = round(sum(c["per_share_inr"] for c in components), 2)
        out["dividend_components"] = components
    return out


def dividends_by_fiscal_year(actions: list[dict]) -> list[dict]:
    """Per-share dividends grouped by the fiscal year of the ex-date, newest first."""
    years: dict[str, dict] = {}
    for a in actions:
        dps = a.get("dividend_per_share_inr")
        dt = _parse_ex_date(a.get("ex_date") or "")
        if not dps or not dt:
            continue
        fy = years.setdefault(_fiscal_year(dt), {"total_dps_inr": 0.0, "special_dps_inr": 0.0, "payments": 0})
        fy["total_dps_inr"] += dps
        fy["special_dps_inr"] += sum(c["per_share_inr"] for c in a.get("dividend_components", [])
                                     if c["kind"] == "special")
        fy["payments"] += 1
    return [
        {"fiscal_year": k, "total_dps_inr": round(v["total_dps_inr"], 2),
         "special_dps_inr": round(v["special_dps_inr"], 2) or None, "payments": v["payments"]}
        for k, v in sorted(years.items(), reverse=True)
    ]


async def _corporate_actions(symbol: str, days: int) -> ToolResult:
    days = max(1, min(int(days or _DEFAULT_DAYS[CORPORATE_ACTIONS]), 3650))
    nse_symbol, warnings, meta = await resolve_nse_symbol(symbol)
    nse = await get_nse_client()
    today = datetime.now()
    raw_actions = await nse.get_corporate_actions(  # raises NSEError on failure
        nse_symbol, (today - timedelta(days=days)).strftime("%d-%m-%Y"), today.strftime("%d-%m-%Y"))
    actions = []
    for a in raw_actions:
        parsed = parse_corporate_action(a["subject"])
        actions.append({
            "ex_date": a["ex_date"] or None,
            "record_date": a["record_date"] if a["record_date"] not in ("", "-") else None,
            **parsed,
            "subject": a["subject"] or None,
        })
    actions.sort(key=lambda a: _parse_ex_date(a["ex_date"] or "") or datetime.min, reverse=True)
    upcoming = [a for a in actions if (dt := _parse_ex_date(a["ex_date"] or "")) and dt.date() >= today.date()]
    counts: dict[str, int] = {}
    for a in actions:
        counts[a["type"]] = counts.get(a["type"], 0) + 1
    if not actions:
        warnings.append(f"NSE lists no corporate actions for {nse_symbol} in the last {days} days "
                        "(the request succeeded).")
    return ToolResult(
        data={
            "symbol": nse_symbol,
            "category": CORPORATE_ACTIONS,
            "days": days,
            "count": len(actions),
            "by_type": counts,
            "upcoming": upcoming,
            "dividends_by_fiscal_year": dividends_by_fiscal_year(actions),
            "actions": actions[:100],
            "notes": [
                "Source: NSE corporate actions (ex-date and record date per action).",
                "dividends_by_fiscal_year groups payments by the April-March year of the ex-date, so a "
                "final dividend for FY25 paid in June 2025 counts in FY2026. Amounts are per share as "
                "announced and are not adjusted for later bonuses or splits.",
                "For dividend payout % history use get_financials(symbol, 'profit_loss') → "
                "'Dividend Payout %'.",
            ],
        },
        warnings=warnings,
        meta=meta,
    )


async def _fetch_filtered(symbol: str, category: str, days: int) -> tuple[str, list[dict], int, int, list[str], dict]:
    valid_categories = {"all"} | set(_CATEGORY_KEYWORDS.keys())
    if category not in valid_categories:
        raise ToolError(
            f"Invalid category '{category}'. Valid options: "
            f"{', '.join(sorted(valid_categories | {CORPORATE_ACTIONS}))}",
            "invalid_input",
        )
    days = max(1, min(int(days or _DEFAULT_DAYS.get(category, 30)), 3650))
    nse_symbol, warnings, meta = await resolve_nse_symbol(symbol)
    nse = await get_nse_client()
    items = await nse.get_announcements(nse_symbol)  # raises NSEError on failure

    filtered = [a for a in items if _within_days(a.get("date", ""), days)]
    if category != "all":
        filtered = [
            a for a in filtered
            if _categorize(a.get("headline", ""), a.get("category", "")) == category
        ]
    rows = [
        {
            "date": a.get("date") or None,
            "category": _categorize(a.get("headline", ""), a.get("category", "")),
            "nse_category": a.get("category") or None,
            "headline": (a.get("headline") or a.get("category") or "")[:300] or None,
            "url": a.get("url") or None,
        }
        for a in filtered
    ]
    return nse_symbol, rows, len(items), days, warnings, meta


async def get_company_announcements(
    symbol: str,
    category: str = "all",
    days: int = 0,
) -> ToolResult:
    """
    Fetch recent company announcements from NSE.

    symbol: NSE trading symbol or company name (resolved via Screener.in)
    category: "all" | "results" | "board_meeting" | "dividend" | "insider_trading"
              | "agm" | "acquisition" | "buyback" | "fund_raise" | "credit_rating" | "esg_rating"
              | "corporate_actions"
    days: look back this many days (0 = default: 730 for rating categories,
          1825 for corporate_actions, else 30)
    """
    if category == CORPORATE_ACTIONS:
        return await _corporate_actions(symbol, days)
    nse_symbol, rows, total, days, warnings, meta = await _fetch_filtered(symbol, category, days)
    if total == 0:
        warnings.append(
            f"NSE returned no announcements at all for {nse_symbol}. The request succeeded, "
            "so this is NSE's answer rather than a failure — but it's unusual for a listed company."
        )
    elif not rows and category == "credit_rating":
        warnings.append(
            f"No credit rating actions for {nse_symbol} in the last {days} days ({total} announcements "
            "fetched). Often this means the company has no rated debt (common for low-debt businesses)."
        )
    elif not rows:
        warnings.append(
            f"No {category} announcements in the last {days} days ({total} announcements "
            "across all categories/dates). Try category='all' or a larger `days`."
        )
    limit = 50
    if len(rows) > limit:
        warnings.append(f"Showing the latest {limit} of {len(rows)}. Narrow with `category` or `days`.")
    return ToolResult(
        data={
            "symbol": nse_symbol,
            "category": category,
            "days": days,
            "total_announcements_fetched": total,
            "matches": len(rows),
            "announcements": rows[:limit],
        },
        warnings=warnings,
        meta=meta,
    )
