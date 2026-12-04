"""
Parse a Screener.in company page.

URL format:
  Standalone:    https://www.screener.in/company/{SYMBOL}/
  Consolidated:  https://www.screener.in/company/{SYMBOL}/consolidated/

The HTML contains named <section> blocks. We extract:
  - Company name, description, about text
  - Top ratios (PE, PB, ROCE, ROE, dividend yield, market cap, etc.)
  - Profit & Loss table
  - Balance Sheet table
  - Cash Flow table
  - Quarterly results table
  - Key ratios history table
  - Shareholding pattern table
  - Peer comparison table
"""

import re
from typing import Any
from bs4 import BeautifulSoup, Tag


# ─── helpers ──────────────────────────────────────────────────────────────────

def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _clean_label(text: str) -> str:
    """Row label without the " +" expand-button suffix Screener renders on
    rows that open a breakdown ("Sales +", "Borrowings +", "FIIs +")."""
    return re.sub(r"\s*\+$", "", _clean(text))


# Rows that are links or controls rather than data (the quarterly table's
# "Raw PDF" row links each quarter's filing and has no values).
_NON_DATA_ROWS = {"raw pdf"}

TTM_LABEL = "TTM"


def split_ttm(table: dict[str, Any]) -> tuple[list[str], list[dict], dict[str, str] | None]:
    """(fiscal years, rows with fiscal-year values only, {label: TTM value} or None).

    Screener appends a trailing-twelve-months column to the P&L. It isn't a
    fiscal year, so a "last 3 years" request must not count it as one.
    """
    years = list(table.get("years", []))
    rows = table.get("rows", [])
    if not years or years[-1].upper() != TTM_LABEL:
        return years, rows, None
    n = len(years) - 1
    ttm = {r["label"]: (r["values"][n] if len(r["values"]) > n else "") for r in rows}
    return years[:n], [{**r, "values": r["values"][:n]} for r in rows], ttm


def _table_to_list(table: Tag) -> list[dict[str, str]]:
    """Convert an HTML table to a list of row dicts keyed by header."""
    if not table:
        return []
    headers = [_clean(th.get_text()) for th in table.select("thead th")]
    rows = []
    for tr in table.select("tbody tr"):
        cells = [_clean(td.get_text()) for td in tr.select("td")]
        if cells:
            row = {}
            for i, h in enumerate(headers):
                row[h] = cells[i] if i < len(cells) else ""
            rows.append(row)
    return rows


def _yearly_table(soup: BeautifulSoup, section_id: str) -> dict[str, Any]:
    """
    Parse a financial table that has years as columns.
    Returns:
      {
        "years": ["Mar 2019", ...],
        "rows": [{"label": "Sales", "values": ["1000", "1200", ...]}, ...]
      }
    """
    section = soup.find(id=section_id)
    if not section:
        return {"years": [], "rows": []}

    table = section.find("table")
    if not table:
        return {"years": [], "rows": []}

    header_row = table.find("thead")
    years = []
    if header_row:
        years = [_clean(th.get_text()) for th in header_row.find_all("th")]
        years = years[1:]  # first col is the label col

    rows = []
    for tr in table.select("tbody tr"):
        cells = [_clean(td.get_text()) for td in tr.find_all("td")]
        if not cells:
            continue
        label = _clean_label(cells[0])
        values = cells[1:]
        if label.lower() in _NON_DATA_ROWS or not any(values):
            continue
        rows.append({"label": label, "values": values})

    return {"years": years, "rows": rows}


# ─── top-level parsers ─────────────────────────────────────────────────────────

def parse_overview(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")

    # Company name
    name_tag = soup.find("h1", class_=lambda c: c and "h2" in c)
    if not name_tag:
        name_tag = soup.find("h1")
    name = _clean(name_tag.get_text()) if name_tag else "Unknown"

    # BSE / NSE codes — Screener no longer wraps these in a stable
    # "company-links" container, so match the exchange links anywhere on the
    # page by href instead of relying on a CSS class that has since changed.
    # Skip the NSE "derivatives" (F&O) link, which has no code in its text.
    bse, nse = "", ""
    for a in soup.find_all("a", href=True):
        href = a["href"]
        text = _clean(a.get_text())
        if not bse and "bseindia.com" in href:
            code = re.sub(r"(?i)^BSE\s*:?\s*", "", text).strip()
            if code:
                bse = code
        elif not nse and "nseindia.com/get-quotes/equity" in href:
            code = re.sub(r"(?i)^NSE\s*:?\s*", "", text).strip()
            if code:
                nse = code

    # About text — Screener renders it in a `div.about` box (older layouts
    # used an #about id); strip the footnote-link superscripts.
    about_tag = soup.find(id="about") or soup.find("div", class_="about")
    about = ""
    if about_tag:
        p = about_tag.find("p")
        if p:
            for sup in p.find_all("sup"):
                sup.decompose()
            about = _clean(p.get_text())

    # Sector / industry from market breadcrumb links (Screener renders these in
    # the peer-comparison section as <a href="/market/…" title="Sector|Industry">)
    sectors = []
    for a in soup.select('a[href*="/market/"]'):
        if a.get("title", "") in {"Sector", "Industry"}:
            text = _clean(a.get_text())
            if text and text not in sectors:
                sectors.append(text)

    # Top ratios — special-case "High / Low" which has two separate number spans
    ratios: dict[str, str] = {}
    high_52, low_52 = "", ""
    top_ratios = soup.find(id="top-ratios")
    if top_ratios:
        for li in top_ratios.find_all("li"):
            name_span = li.find("span", class_="name")
            if not name_span:
                continue
            key = _clean(name_span.get_text())
            if key == "High / Low":
                numbers = li.find_all("span", class_="number")
                if len(numbers) >= 2:
                    high_52 = _clean(numbers[0].get_text())
                    low_52 = _clean(numbers[1].get_text())
                elif numbers:
                    high_52 = _clean(numbers[0].get_text())
            else:
                val_span = li.find("span", class_="number")
                if not val_span:
                    val_span = li.find("span", class_=lambda c: c and "value" in str(c).lower())
                ratios[key] = _clean(val_span.get_text()) if val_span else ""

    # Current price is rendered inside top-ratios, not a separate element
    price = ratios.pop("Current Price", "")

    return {
        "name": name,
        "bse_code": bse,
        "nse_code": nse,
        "about": about,
        "sectors": sectors,
        "current_price": price,
        "52_week_high": high_52,
        "52_week_low": low_52,
        "key_ratios": ratios,
    }


def parse_profit_loss(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")
    return _yearly_table(soup, "profit-loss")


def parse_balance_sheet(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")
    return _yearly_table(soup, "balance-sheet")


def parse_cash_flow(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")
    return _yearly_table(soup, "cash-flow")


def debt_to_equity(html: str) -> float | None:
    """Borrowings ÷ (Equity Capital + Reserves) from the latest balance-sheet column.

    Screener's top ratios don't include debt-to-equity, so it's derived here.
    None when the balance sheet lacks the rows (or equity is non-positive).
    """
    latest: dict[str, str] = {}
    for row in parse_balance_sheet(html).get("rows", []):
        label = _clean_label(row.get("label", "")).lower()
        if label in ("equity capital", "reserves", "borrowings") and row.get("values"):
            latest[label] = row["values"][-1]

    def num(v):
        try:
            return float(re.sub(r"[^0-9.\-]", "", v or ""))
        except ValueError:
            return None

    equity = (num(latest.get("equity capital")) or 0) + (num(latest.get("reserves")) or 0)
    borrowings = num(latest.get("borrowings"))
    if borrowings is None or equity <= 0:
        return None
    return round(borrowings / equity, 2)


def parse_ratios(html: str) -> dict[str, Any]:
    """Historical key ratios table (PE, ROCE, ROE, etc. year by year)."""
    soup = BeautifulSoup(html, "lxml")
    return _yearly_table(soup, "ratios")


def parse_quarterly_results(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")
    return _yearly_table(soup, "quarters")


def parse_shareholding(html: str) -> dict[str, Any]:
    """
    Returns shareholding by category across quarters.
    """
    soup = BeautifulSoup(html, "lxml")
    section = soup.find(id="shareholding")
    if not section:
        return {"quarters": [], "rows": []}

    table = section.find("table")
    if not table:
        return {"quarters": [], "rows": []}

    header = table.find("thead")
    quarters = []
    if header:
        ths = header.find_all("th")
        quarters = [_clean(th.get_text()) for th in ths[1:]]

    rows = []
    for tr in table.select("tbody tr"):
        cells = [_clean(td.get_text()) for td in tr.find_all("td")]
        if cells:
            rows.append({"category": _clean_label(cells[0]), "values": cells[1:]})

    return {"quarters": quarters, "rows": rows}


def parse_pros_cons(html: str) -> dict[str, list[str]]:
    """Screener's machine-generated pros / cons list (#analysis)."""
    soup = BeautifulSoup(html, "lxml")
    box = soup.find(id="analysis")
    out = {"pros": [], "cons": []}
    if box:
        for key in out:
            section = box.find(class_=key)
            if section:
                out[key] = [_clean(li.get_text()) for li in section.find_all("li") if _clean(li.get_text())]
    return out


_PLEDGE_RE = re.compile(r"promoters? ha(?:ve|s) pledged ([\d.]+)\s*% of their holding", re.I)


def pledged_pct(html: str) -> float | None:
    """% of promoter holding pledged, from Screener's cons list.

    The shareholding table never carries a pledge row — even for a company
    with 89% of promoter shares pledged — so the cons list ("Promoters have
    pledged 89.4% of their holding.") is where the page states it. None when
    the page doesn't flag a pledge.
    """
    for con in parse_pros_cons(html)["cons"]:
        m = _PLEDGE_RE.search(con)
        if m:
            return float(m.group(1))
    return None


def parse_warehouse_id(html: str) -> str | None:
    """
    Extract the `data-warehouse-id` from the company page's #company-info div.

    This id (distinct from the company's numeric id) is required to call
    Screener.in's AJAX peer-comparison endpoint:
      POST /api/company/{warehouse_id}/peers/  (GET returns 405)
    """
    soup = BeautifulSoup(html, "lxml")
    info = soup.find(id="company-info")
    if not info:
        return None
    return info.get("data-warehouse-id")


def parse_peers_ajax(html: str) -> list[dict[str, str]]:
    """
    Parse the peer comparison table returned by Screener.in's AJAX endpoint
    `/api/company/{warehouse_id}/peers/` (an HTML fragment, not a full page).

    Unlike the tables on a full company page, this fragment has no <thead> —
    the header row is the first <tr> inside <tbody> and is made of <th> cells,
    so it needs its own parsing instead of the standard `_table_to_list`.
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table")
    if not table:
        return []

    all_rows = table.select("tbody tr") or table.select("tr")
    if not all_rows:
        return []

    # The redesigned table wraps hover descriptions in `.tooltip` spans; drop
    # them so a cell reads "Asian Paints", not name + a paragraph of blurb.
    for tip in table.select(".tooltip"):
        tip.decompose()

    header_cells = all_rows[0].find_all("th")
    headers = [_clean(th.get_text()) for th in header_cells]
    if not headers:
        return []
    # Industry-specific "key insights" columns are only filled for close peers.
    key_idx = [i for i, th in enumerate(header_cells)
               if th.get("data-column-group") == "key-insights"]
    # Column 0 is a row checkbox; column 1 is the company name, but its header
    # is the industry label (e.g. "Paints & coatings"), so give it a stable key.
    if len(headers) > 1 and not headers[0]:
        headers[0] = "S.No."
        headers[1] = "Name"

    rows = []
    for tr in all_rows[1:]:
        # "Other similar companies" rows replace the key-insight cells with one
        # colspan label (and the following row omits them), so those cells are
        # absent; drop the label and realign by padding the missing columns.
        for label in tr.select(".row-group-label"):
            label.decompose()
        cells = [_clean(td.get_text()) for td in tr.find_all("td")]
        if not cells:
            continue
        if key_idx and len(cells) == len(headers) - len(key_idx):
            for i in key_idx:
                cells.insert(i, "")
        row = {h: (cells[i] if i < len(cells) else "") for i, h in enumerate(headers)}
        rows.append(row)
    return rows


def parse_peers(html: str) -> list[dict[str, str]]:
    """
    Parse the peer comparison table from a full company page.

    Screener.in loads the peer table via AJAX after page load, so the initial
    HTML contains only the sector breadcrumb context, not the actual rows.
    Prefer `parse_peers_ajax` (against the AJAX endpoint) for real peer data —
    this function only returns sector breadcrumb context as a fallback.
    """
    soup = BeautifulSoup(html, "lxml")
    section = soup.find(id="peers")
    if not section:
        return []

    table = section.find("table")
    if table:
        return _table_to_list(table)

    # Table not present (AJAX-loaded) — extract sector breadcrumb as context
    breadcrumb = []
    for a in section.select('a[href*="/market/"]'):
        title = a.get("title", "")
        text = _clean(a.get_text())
        if title and text:
            breadcrumb.append({"label": title, "value": text})

    if breadcrumb:
        return [{"_note": "Peer table loads via AJAX. Sector context below:"}] + [
            {"Sector Level": b["label"], "Name": b["value"]} for b in breadcrumb
        ]
    return []
