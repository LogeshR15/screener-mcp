# screener-mcp feature roadmap

Goal: close the gaps an Indian-market investor would otherwise pay
Fiscal.ai (Pro/Max, Terminal) for, while keeping what makes screener-mcp
different: India-specific signals, free public data, and answers rather than
tables.

Starting point: 30 tools (v0.5.0+). Local `main` is 3 commits behind
`origin/main` (MCP SDK v2 upgrade, AGENTS.md, standalone fallback). Pull
before starting any item below.

Every item follows `AGENTS.md`: thin wrappers in `server.py`, `ToolResult`
envelope, `None` + `missing_fields` instead of fake values, tool count synced
in tests/README/docs, a canary check for any new page or endpoint parsed, and
offline fixture tests. No new core dependencies unless noted.

---

## Gap map (Fiscal feature → plan item)

| Fiscal feature | Today | Plan item |
|---|---|---|
| Quarterly financials (20–40 periods) | 8 quarters | P1.1, P2.1 |
| Segments & KPIs | Document Q&A only | P2.2 |
| As-reported financials, click-through to filing | Page-level citations only | P2.1 |
| Analyst estimate revisions, estimates vs actuals | None | P1.2 |
| Quarterly analyst estimates | None | P1.2 |
| News classified by event type and importance | Raw headlines | P1.3 |
| Dividends | Yield + announcements | P1.4 |
| Common size financials, custom metrics | Claude computes | P1.5 |
| Earnings calendar (market-wide) | Per company | P2.3 |
| Investor relations slides | Transcripts only | P2.4 |
| Investor holdings (by investor) | Bulk deals by name | P2.5 |
| Quotes and charts | Current price only | P3.1 |
| DCF modeling | Claude computes | P3.2 |
| Portfolio statistics, connected brokerages | Manual ledger, P&L | P3.3 |
| Notifications | None | P3.4 |
| Export & download | None | P3.5 |
| Funds (ETFs, mutual funds) | None | Out of scope here (see "Not doing") |

---

## Phase 1: quick wins (extend existing tools, no new tools)

Small changes on data sources already wired in. Target: one release.

### P1.1 More quarters from the Screener page
- **What:** `get_quarterly_results` returns every quarter Screener shows
  (usually 12–13), not a hard 8. Add a `quarters` parameter (default 8, max
  whatever the page has). Do the same for shareholding.
- **Where:** `QUARTERS` / `SHAREHOLDING_QUARTERS` in `tools/company_tools.py`.
- **Effort:** S. Update docstrings and `get_full_analysis` so windows still
  agree across tools.

### P1.2 Estimate revisions, earnings surprises, quarterly estimates
- **What:** extend `get_analyst_targets` (or `get_forward_outlook`) with:
  - EPS and revenue estimates for the current and next **quarter**
    (Yahoo `earningsTrend` periods `0q`, `+1q`), alongside the current and
    next fiscal year.
  - **Revisions:** estimate 7/30/60/90 days ago and the count of upward or
    downward revisions (`earningsTrend.epsTrend`, `epsRevisions`).
  - **Estimates vs actuals:** last 4 quarters of estimate, actual and
    surprise % (`earningsHistory`).
- **Where:** `core/yahoo.py` (add modules), `tools/research_tools.py`.
- **Effort:** S–M. Yahoo coverage of small caps (`.NS`) is thin. Return
  `partial=true` with a reason, never zeros.

### P1.3 Classify news by event type and importance
- **What:** `get_recent_news` tags each headline with `event_type` (results,
  order win, rating or target change, management change, regulatory or legal,
  M&A, fund raise, dividend or buyback, other) and `importance`
  (high / medium / low). Add an optional `event_type` filter.
- **How:** rule-based keyword and regex classifier in a new
  `core/news_classify.py`. No ML dependency. Unit-test it on a fixture of real
  headlines.
- **Effort:** S.

### P1.4 Dividends and corporate actions
- **What:** a `corporate_actions` category on `get_company_announcements`
  that returns dividends (amount, ex-date, record date), splits, bonuses and
  rights from NSE's corporate-actions API, plus a dividend-per-share and
  payout history built from Screener's P&L rows.
- **Where:** `core/nse_client.py` (new method), `tools/announcements.py`.
- **Effort:** M. Verify the endpoint and its fields, and add a canary check.

### P1.5 Common-size and derived metrics
- **What:** `get_financials(..., view="common_size")` gives the P&L as % of
  sales and the balance sheet as % of total assets. Also add a few derived
  rows Fiscal shows: FCF (CFO − capex), FCF margin, cash conversion
  (CFO / PAT), interest coverage.
- **Where:** a new `core/derived.py`, called from `tools/company_tools.py`.
- **Effort:** S. Pure arithmetic over data already parsed. Mark any row
  that couldn't be computed in `missing_fields`.

---

## Phase 2: new data (the real Fiscal gaps)

### P2.1 As-reported quarterly results with source links (new tool)
- **Tool:** `get_reported_results(symbol, quarters=20, financial_type)`
- **What:** quarterly results as filed with the exchange under SEBI
  Regulation 33, parsed from NSE's financial-results XBRL. Every row carries
  the filing date, the XBRL/PDF URL and the period, which gives
  **click-through to filing** for every figure and a **20–40 quarter**
  history that Screener's page doesn't have.
- **Where:** `core/nse_client.py` (results listing + XBRL fetch), a new
  `parsers/xbrl_results.py` (generalise the existing `_xbrl_tag` regex into a
  small tag→value map, so no XML dependency is needed), and a new
  `tools/reported_results.py`.
- **Watch out for:** banks, NBFCs and insurers use different XBRL schemas,
  so build a mapping table per format. Restated periods: keep the latest
  filing and flag the restatement. Cache the XBRL files on disk under
  `~/.screener-mcp/cache/xbrl/`.
- **Effort:** L. The single highest-value item on this list.

### P2.2 Segments (new tool)
- **Tool:** `get_segments(symbol, quarters=12)`
- **What:** segment revenue, segment results (EBIT) and segment assets by
  business line, and geography where reported, over time, with growth and
  mix share.
- **Primary source:** the segment-reporting section of the same Reg 33 XBRL
  as P2.1 (Ind AS 108). Reuse P2.1's fetch and cache.
- **Fallback:** if a company's XBRL has no segment data, say so
  (`missing_fields: ["segments"]`) and point to
  `ask_company_research(..., "segment revenue")`. Never guess.
- **KPIs** (store count, AUM, volumes and so on) are company-specific and
  not in XBRL. Leave them to document Q&A for now.
- **Effort:** M once P2.1 exists.

### P2.3 Market-wide earnings calendar (new tool)
- **Tool:** `get_earnings_calendar(days=14, symbols=None, portfolio_only=False)`
- **What:** upcoming board meetings for results, from NSE's event calendar,
  across the market or filtered to a watchlist or the portfolio. Also past
  dates and a "results declared today" view.
- **Where:** `core/nse_client.py`, a new `tools/calendar.py`.
- **Effort:** S–M.

### P2.4 Investor presentations in document search
- **What:** index the "PPT" links Screener already lists next to each
  concall (`tools/documents.py` sees them today but skips them). Add
  `doc_type="presentation"` to `ask_company_research`, and list
  presentations in `get_document_list`.
- **Where:** `tools/documents.py`, `core/rag.py`. Bump `INDEX_VERSION`.
- **Effort:** S–M. Slides are image-heavy, so text extraction will be thin
  for some companies. Report pages that produced no text.

### P2.5 Investor holdings by name
- **What:** `get_bulk_deals(name=...)` only catches single big trades.
  Add holdings: "what does <investor> hold, and how has it changed?" built
  from the >1% public-shareholder names in quarterly shareholding filings
  (NSE shareholding-pattern XBRL).
- **Approach:** start with an opt-in index of a universe (for example
  Nifty 500 + a user list), refreshed quarterly and cached locally. Querying
  every listed company live is too slow and will get the IP blocked.
- **Tool:** fold into `get_bulk_deals` as `include_holdings=True`, or a new
  `get_investor_holdings(name)`. Decide once the data shape is known.
- **Effort:** L. Research spike first (one week, timeboxed).

---

## Phase 3: platform features

### P3.1 Price history and charts (new tool)
- **Tool:** `get_price_history(symbol, period="1y", compare_to=None)`
- **What:** daily OHLCV (already fetched for the technical screens in
  `core/technicals.py`), returns over standard windows, and an MCP App line
  chart against Nifty or the sector index, reusing the `ui/` app setup.
- **Effort:** M.

### P3.2 DCF and reverse DCF (new tool)
- **Tool:** `get_valuation_model(symbol, mode="reverse_dcf", ...)`
- **What:** a reverse DCF (the growth the current price implies, popular
  with Indian investors) and a simple two-stage DCF with stated inputs
  (FCF base, growth, discount rate, terminal growth) and a sensitivity grid.
  Defaults come from history; every assumption is returned so the user can
  change it.
- **Where:** `core/valuation.py`. Pure maths over `get_financials` data.
- **Effort:** M. Banks and NBFCs need a different model (P/B against ROE).
  Return `not_applicable` with a reason.

### P3.3 Portfolio analytics and broker import
- **What:**
  - `get_portfolio` adds sector allocation, concentration (top 5 weight,
    HHI), portfolio beta against Nifty, weighted P/E and ROCE, dividend yield
    and red flags across holdings.
  - **XIRR** needs dated transactions: extend the ledger to store buy dates
    (keep the format backwards compatible).
  - **Broker import:** `import_portfolio(path)` reads holdings CSV exports
    from Zerodha, Groww, Upstox and ICICI Direct. That gets most of the
    "connected brokerage" value with no API keys. A live Kite Connect
    integration can come later as an optional extra.
- **Effort:** M.

### P3.4 Watchlist and alerts
- **What:** a local watchlist (`~/.screener-mcp/watchlist.json`) with rules
  ("price below 1200", "new insider buy", "results announced", "credit
  rating action", "pledge rises"). A `check_alerts()` tool evaluates them and
  returns what fired since the last check.
- **Why no push:** MCP servers can't send notifications on their own. Pair
  `check_alerts` with Claude's scheduled tasks or a cron job, and document
  how.
- **Tool count:** fold into one `watchlist` tool with an `action` parameter
  (like `notebook_ai`).
- **Effort:** M.

### P3.5 Export
- **What:** `export_data(kind, symbols, path=None)` writes financials,
  screens or comparisons as CSV under `~/.screener-mcp/exports/` and returns
  the path. CSV only, since XLSX would add a core dependency. Claude can
  build Excel from the CSV.
- **Effort:** S.

---

## Not doing (and why)

| Fiscal feature | Reason |
|---|---|
| Global stocks | Out of scope. India focus is the product's edge. |
| ETFs and mutual funds | Better as a separate MCP (an Indian MF MCP already exists locally). Link to it from the README rather than duplicating it. |
| Adjusted / non-GAAP metrics | Indian companies rarely report them in a structured way. Revisit after P2.1. |
| Morningstar research, fund letters, curated news | Licensed or editorial content, with no free source. |
| SOC 2, human-verified data | Not achievable for a scraping-based open-source tool. Instead, be explicit about sources and freshness in every response (already the envelope's job). |
| Logos, brand kit, politician trades | Low value for this audience, or US-only. |

---

## Tool count

Phase 1 adds no tools. Phases 2–3 add up to 7 (`get_reported_results`,
`get_segments`, `get_earnings_calendar`, `get_price_history`,
`get_valuation_model`, `watchlist`, `export_data`), taking the surface from
30 to 37. That's back near the 38 that v0.5.0 consolidated down from, so
before shipping Phase 3, check whether `get_segments` can be a `view` on
`get_reported_results` and `export_data` can be a parameter on the data
tools.

## Suggested order

1. **P1.1 → P1.5** (one release, mostly small)
2. **P2.1** (biggest single gap: long quarterly history + click-through)
3. **P2.2** (segments, reusing P2.1)
4. **P2.3, P2.4** (calendar, slides)
5. **P3.2, P3.3** (valuation, portfolio: most visible to retail users)
6. **P3.1, P3.4, P3.5**
7. **P2.5** after its research spike

## Risks across the plan

- **NSE blocking:** NSE rate-limits and 403s server and cloud IPs. Every new
  NSE call goes through `NSEClient`, raises `NSEError` (never returns an
  empty list) and uses disk caching. Hosted or Docker users will hit this
  most.
- **Endpoint drift:** NSE and Yahoo endpoints are undocumented. Each new one
  gets a `scripts/canary.py` check from day one.
- **XBRL format variety:** P2.1 and P2.2 will need per-industry mappings.
  Start with non-financial companies, then banks, then NBFCs and insurers.
- **Endpoint names are unverified:** the NSE endpoints named here
  (corporate actions, event calendar, financial-results XBRL,
  shareholding-pattern XBRL) and the Yahoo modules (`earningsTrend`,
  `earningsHistory`) still need to be confirmed against live responses
  before building.
