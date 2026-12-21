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
        # Screener's breadcrumb titles were "Sector › Industry" and became
        # "Broad Industry › Industry" (Dec 2026); accept both.
        if a.get("title", "") in {"Sector", "Broad Sector", "Broad Industry", "Industry"}:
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
      GET /api/company/{warehouse_id}/peers/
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

    The fragment uses the same markup as the inline table (header row of <th>
    cells inside <tbody>), so it shares `_parse_peer_table`.
    """
    soup = BeautifulSoup(html, "lxml")
    rows, _ = _parse_peer_table(soup.find("table"))
    return rows


def parse_peers_inline(html: str) -> tuple[list[dict[str, str]], dict[str, str]]:
    """
    Parse the peer table Screener renders inside the company page (Dec 2026+).

    Returns (rows, insight_columns) where insight_columns maps each
    industry-specific KPI column to its tooltip description. Rows use "Name"
    for the company.
    """
    soup = BeautifulSoup(html, "lxml")
    section = soup.find(id="peers")
    return _parse_peer_table(section.find("table") if section else None)


def _is_insight(cell) -> bool:
    return cell.get("data-column-group") == "key-insights"


def _parse_peer_table(table) -> tuple[list[dict[str, str]], dict[str, str]]:
    """
    The header row sits in <tbody> as <th> cells: a select-all checkbox, the
    industry name over the company column, optional industry-specific
    "key insight" KPI columns (e.g. BFSI mix, attrition for IT services), then
    the standard columns (CMP, P/E, Mar Cap...). Headers and cells carry
    tooltip text and unit captions that must not leak into the values.

    Rows under "Other similar companies" don't have the KPI cells: the first
    replaces them with one colspan label cell, later ones omit them. So KPI
    cells and standard cells are mapped to their own header groups instead of
    by position, otherwise every value after the gap shifts left.
    """
    if table is None:
        return [], {}
    all_rows = [tr for tr in table.find_all("tr") if tr.find_parent("tfoot") is None]
    header_row = next((tr for tr in all_rows if tr.find("th")), None)
    if header_row is None:
        return [], {}

    order: list[str] = []
    std_headers: list[str] = []
    kpi_headers: list[str] = []
    insights: dict[str, str] = {}
    name_seen = False
    for th in header_row.find_all("th"):
        tip = th.select_one(".tooltip")
        description = _clean(tip.get_text()) if tip else ""
        if tip:
            tip.decompose()
        for el in th.find_all("input"):
            el.decompose()
        unit_el = th.select_one(".ink-600")
        unit = _clean(unit_el.get_text()) if unit_el else ""
        if unit_el:
            unit_el.decompose()
        label = _clean(th.get_text())
        if label and unit and unit.lower() not in label.lower():
            label = f"{label} {unit}"
        # The company column is headed by the industry name ("IT services
        # firms"), not a column title. It is the first labelled standard
        # column: Screener has shipped it both after a select-all checkbox
        # column and as column 0, so don't rely on its position.
        if label and not name_seen and not _is_insight(th) and label not in ("S.No.", "S.No"):
            label, name_seen = "Name", True
        order.append(label)
        if _is_insight(th):
            kpi_headers.append(label)
            if label:
                insights[label] = description
        else:
            std_headers.append(label)

    rows = []
    for tr in all_rows:
        if tr is header_row or not tr.find("td"):
            continue
        std_cells, kpi_cells = [], []
        for td in tr.find_all("td"):
            if int(td.get("colspan", 1) or 1) > 1:
                continue  # "Other similar companies" label standing in for the KPI cells
            (kpi_cells if _is_insight(td) else std_cells).append(td)
        row: dict[str, str] = {}
        for headers, cells in ((std_headers, std_cells), (kpi_headers, kpi_cells)):
            for h, td in zip(headers, cells):
                if not h:
                    continue
                for el in td.select(".tooltip"):
                    el.decompose()
                row[h] = _clean(td.get_text())
        if row.get("Name") and not row["Name"].startswith("Median"):  # summary row, not a peer
            rows.append({h: row[h] for h in order if h in row})
    return rows, insights


def sector_breadcrumb(html: str) -> dict[str, str]:
    """{"Broad Industry": "IT - Software", "Industry": "..."} from the peers section."""
    soup = BeautifulSoup(html, "lxml")
    section = soup.find(id="peers")
    out: dict[str, str] = {}
    for a in (section.select('a[href*="/market/"]') if section else []):
        title, text = a.get("title", ""), _clean(a.get_text())
        if title and text and title not in out:
            out[title] = text
    return out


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
