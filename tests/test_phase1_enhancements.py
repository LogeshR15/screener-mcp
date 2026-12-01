"""
Offline tests for the Phase 1 roadmap items: configurable quarter windows,
news classification, corporate actions, and common-size / derived metrics.
(Estimates, revisions and surprises are tested in test_data_quality.py next
to the existing estimates test.)

Uses the trimmed ITC page in tests/fixtures (13 quarters, 12 shareholding
quarters, P&L with a TTM column, cash flow with Free Cash Flow).
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from screener_mcp import server
from screener_mcp.core import company_page as cp
from screener_mcp.core import derived
from screener_mcp.core.news_classify import EVENT_TYPES, classify_headline
from screener_mcp.tools import announcements as ann
from screener_mcp.tools import company_tools as ct
from screener_mcp.tools import market_tools as mt

ITC = (Path(__file__).parent / "fixtures" / "itc_company_page.html").read_text(encoding="utf-8")


@pytest.fixture
def itc(monkeypatch):
    async def fake_get_page(symbol, financial_type):
        return ITC

    async def no_freshness(company_id):
        return {}

    monkeypatch.setattr(cp, "_get_page", fake_get_page)
    monkeypatch.setattr(ct, "price_freshness", no_freshness)


# ─── P1.1 quarter windows ─────────────────────────────────────────────────────

async def test_quarterly_results_default_stays_eight(itc):
    env = await server.get_quarterly_results("ITC")
    assert env["status"] == "ok" and len(env["data"]["quarters"]) == 8
    assert "quarters_note" not in env["data"]


async def test_quarterly_results_can_return_every_quarter_on_the_page(itc):
    d = (await server.get_quarterly_results("ITC", quarters=13))["data"]
    assert len(d["quarters"]) == 13 and d["quarters"][0] == "Jun 2023"
    assert all(len(r["values"]) == 13 for r in d["rows"])


async def test_asking_for_more_quarters_than_the_page_has_says_so(itc):
    d = (await server.get_quarterly_results("ITC", quarters=20))["data"]
    assert len(d["quarters"]) == 13 and "13 quarter" in d["quarters_note"]


async def test_shareholding_quarters_window(itc):
    d = (await server.get_shareholding_pattern("ITC", quarters=12))["data"]
    assert len(d["quarters"]) == 12 and all(len(r["values"]) == 12 for r in d["rows"])
    assert (await server.get_shareholding_pattern("ITC"))["data"]["quarters"][-1] == d["quarters"][-1]


def test_quarters_are_clamped():
    assert ct.clamp_quarters(0) == 8 and ct.clamp_quarters(-3) == 1 and ct.clamp_quarters(99) == ct.MAX_QUARTERS


# ─── P1.3 news classification ─────────────────────────────────────────────────

@pytest.mark.parametrize("title,expected", [
    ("TCS Q2 results: Net profit rises 5% to ₹12,000 crore", ("results", "high")),
    ("SEBI slaps penalty on promoter of XYZ", ("regulatory_legal", "high")),
    ("Reliance to acquire stake in solar firm", ("m_and_a", "high")),
    ("Infosys CFO resigns", ("management_change", "high")),
    ("CRISIL upgrades Tata Motors rating to AA+", ("credit_rating", "high")),
    ("Motilal Oswal maintains Buy on HDFC Bank, target ₹2,100", ("broker_call", "medium")),
    ("BEL bags orders worth ₹572 crore", ("order_win", "medium")),
    ("Company launches QIP to raise ₹2,000 crore", ("fund_raise", "medium")),
    ("ITC declares interim dividend of ₹6", ("dividend_buyback", "medium")),
    ("Fine Organics announces capacity expansion at Patalganga", ("capex_expansion", "medium")),
    ("Adani Ports shares slip 2%", ("stock_move", "low")),
    ("Company launches new product in Kerala", ("other", "low")),
])
def test_classify_headline(title, expected):
    assert classify_headline(title) == expected


def test_fine_in_a_company_name_is_not_a_penalty():
    assert classify_headline("Fine Organics shares jump 8%")[0] == "stock_move"


async def test_recent_news_tags_and_filters(itc, monkeypatch):
    now = datetime.now().isoformat()

    async def fake_news(query, days):
        return [
            {"title": "ITC Q1 results: net profit rises 4%", "publisher": "X", "published": now, "link": "a"},
            {"title": "ITC shares slip 2% in a weak market", "publisher": "Y", "published": now, "link": "b"},
            {"title": "ITC declares interim dividend", "publisher": "Z", "published": now, "link": "c"},
        ]

    monkeypatch.setattr(mt, "fetch_news", fake_news)
    d = (await server.get_recent_news("ITC"))["data"]
    assert d["by_event_type"] == {"results": 1, "stock_move": 1, "dividend_buyback": 1}
    assert d["high_importance"] == 1 and all("event_type" in a for a in d["articles"])

    only = (await server.get_recent_news("ITC", event_type="results"))["data"]
    assert [a["link"] for a in only["articles"]] == ["a"] and only["by_event_type"] == d["by_event_type"]


async def test_recent_news_rejects_unknown_event_type(itc):
    env = await server.get_recent_news("ITC", event_type="gossip")
    assert env["status"] == "error" and env["error"]["type"] == "invalid_input"
    assert "results" in EVENT_TYPES


# ─── P1.4 corporate actions ───────────────────────────────────────────────────

@pytest.mark.parametrize("subject,expected", [
    ("Interim Dividend - Rs 8 Per Share Special Dividend - Rs 67 Per Share",
     {"type": "dividend", "dividend_per_share_inr": 75.0}),
    ("Int Div Rs 4 Per Sh", {"type": "dividend", "dividend_per_share_inr": 4.0}),
    ("Annual General Meeting/Dividend Rs 27/- Per Share", {"type": "dividend", "dividend_per_share_inr": 27.0}),
    ("Bonus 1:1 /Dividend- Rs 29 Per Share", {"type": "bonus", "ratio": "1:1", "dividend_per_share_inr": 29.0}),
    ("Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share",
     {"type": "split", "face_value_from": 10.0, "face_value_to": 2.0}),
    ("Rights 6:109 @ Premium Rs. 448/- Per Share", {"type": "rights", "ratio": "6:109", "premium_inr": 448.0}),
    ("Buy Back", {"type": "buyback"}),
    ("Demerger", {"type": "demerger"}),
    ("Annual General Meeting", {"type": "agm"}),
])
def test_parse_corporate_action(subject, expected):
    parsed = ann.parse_corporate_action(subject)
    assert {k: parsed.get(k) for k in expected} == expected


def test_special_dividend_component_is_kept_apart():
    parsed = ann.parse_corporate_action("Interim Dividend - Rs 8 Per Share Special Dividend - Rs 67 Per Share")
    assert parsed["dividend_components"] == [{"kind": "interim", "per_share_inr": 8.0},
                                             {"kind": "special", "per_share_inr": 67.0}]


def test_dividends_group_by_indian_fiscal_year():
    actions = [
        {"ex_date": "27-May-2026", **ann.parse_corporate_action("Dividend - Rs 8 Per Share")},
        {"ex_date": "04-Feb-2026", **ann.parse_corporate_action("Interim Dividend - Rs 6.50 Per Share")},
        {"ex_date": "28-May-2025", **ann.parse_corporate_action("Dividend - Rs 7.85 Per Share")},
        {"ex_date": "16-Jan-2023", **ann.parse_corporate_action(
            "Interim Dividend - Rs 8 Per Share Special Dividend - Rs 67 Per Share")},
        {"ex_date": "06-Jan-2025", **ann.parse_corporate_action("Demerger")},
    ]
    assert ann.dividends_by_fiscal_year(actions) == [
        {"fiscal_year": "FY2027", "total_dps_inr": 8.0, "special_dps_inr": None, "payments": 1},
        {"fiscal_year": "FY2026", "total_dps_inr": 14.35, "special_dps_inr": None, "payments": 2},
        {"fiscal_year": "FY2023", "total_dps_inr": 75.0, "special_dps_inr": 67.0, "payments": 1},
    ]


async def test_corporate_actions_category(monkeypatch):
    future = (datetime.now() + timedelta(days=10)).strftime("%d-%b-%Y")
    calls = {}

    async def fake_resolve(symbol):
        return "ITC", [], {}

    class FakeNSE:
        async def get_corporate_actions(self, symbol, from_date, to_date):
            calls["args"] = (symbol, from_date, to_date)
            return [
                {"subject": "Dividend - Rs 7.85 Per Share", "ex_date": "28-May-2025", "record_date": "28-May-2025"},
                {"subject": "Interim Dividend - Rs 6.50 Per Share", "ex_date": future, "record_date": "-"},
                {"subject": "Demerger", "ex_date": "06-Jan-2025", "record_date": ""},
            ]

    async def fake_client():
        return FakeNSE()

    monkeypatch.setattr(ann, "resolve_nse_symbol", fake_resolve)
    monkeypatch.setattr(ann, "get_nse_client", fake_client)
    env = await server.get_company_announcements("ITC", "corporate_actions")
    d = env["data"]
    assert env["status"] == "ok" and d["days"] == 1825 and calls["args"][0] == "ITC"
    assert d["by_type"] == {"dividend": 2, "demerger": 1}
    assert [a["ex_date"] for a in d["actions"]] == [future, "28-May-2025", "06-Jan-2025"]
    assert d["upcoming"][0]["ex_date"] == future and d["actions"][0]["record_date"] is None
    assert d["dividends_by_fiscal_year"][-1]["fiscal_year"] == "FY2026"


async def test_invalid_category_lists_corporate_actions():
    env = await server.get_company_announcements("ITC", "nonsense")
    assert env["status"] == "error" and "corporate_actions" in env["error"]["message"]


# ─── P1.5 common-size and derived metrics ─────────────────────────────────────

async def test_profit_loss_has_derived_margin_and_coverage(itc):
    d = (await server.get_financials("ITC", "profit_loss"))["data"]
    labels = [r["label"] for r in d["derived"]]
    assert labels == ["Net margin %", "Interest coverage (x)"]
    margin = d["derived"][0]["values"]
    assert len(margin) == len(d["years"]) and all(isinstance(v, float) and 0 < v < 100 for v in margin)


async def test_cash_flow_has_fcf_margin_and_cash_conversion(itc):
    d = (await server.get_financials("ITC", "cash_flow"))["data"]
    by_label = {r["label"]: r["values"] for r in d["derived"]}
    assert set(by_label) == {"FCF margin %", "Cash conversion (CFO ÷ net profit, x)"}
    assert all(len(v) == len(d["years"]) for v in by_label.values())
    assert all(v is None or 0 < v < 5 for v in by_label["Cash conversion (CFO ÷ net profit, x)"])


async def test_common_size_balance_sheet_sums_to_100(itc):
    env = await server.get_financials("ITC", "balance_sheet", view="common_size")
    d = env["data"]
    assert env["status"] == "ok" and d["view"] == "common_size" and d["units"] == "% of Total Assets"
    rows = {r["label"]: r["values"] for r in d["rows"]}
    assert rows["Total Assets % of Total Assets"] == [100.0] * len(d["years"])
    assets = [rows[f"{k} % of Total Assets"] for k in ("Fixed Assets", "CWIP", "Investments", "Other Assets")]
    assert all(abs(sum(col) - 100) < 0.5 for col in zip(*assets))


async def test_common_size_profit_loss_skips_ratio_rows(itc):
    d = (await server.get_financials("ITC", "profit_loss", view="common_size"))["data"]
    labels = [r["label"] for r in d["rows"]]
    assert labels[0] == "Sales % of Sales" and not any("OPM" in x or "EPS" in x or "Tax %" in x for x in labels)


async def test_common_size_rejected_for_cash_flow_and_bad_view(itc):
    for statement, view in (("cash_flow", "common_size"), ("profit_loss", "percent")):
        env = await server.get_financials("ITC", statement, view=view)
        assert env["status"] == "error" and env["error"]["type"] == "invalid_input"


def test_derived_never_invents_values():
    rows = [{"label": "Sales", "values": [100.0, None, 0]},
            {"label": "Net Profit", "values": [10.0, 5.0, 1.0]},
            {"label": "Profit before tax", "values": [12.0, 6.0, 1.0]},
            {"label": "Interest", "values": [0.0, 2.0, None]}]
    out = {r["label"]: r["values"] for r in derived.profit_loss_derived(rows)}
    assert out["Net margin %"] == [10.0, None, None]
    assert out["Interest coverage (x)"] == [None, 4.0, None]

    cf = [{"label": "Cash from Operating Activity", "values": [12.0, 3.0]}]
    pl = [{"label": "Net Profit", "values": [10.0, -2.0]}]
    conv = derived.cash_flow_derived(["Mar 2025", "Mar 2026"], cf, ["Mar 2025", "Mar 2026"], pl)
    assert conv[0]["values"] == [1.2, None]  # no ratio over a loss


# ─── Screener Dec 2026 layout: inline peer table, "Broad Industry" breadcrumb ─

PEERS = (Path(__file__).parent / "fixtures" / "tcs_peers_section.html").read_text(encoding="utf-8")


def test_inline_peer_table_parses_clean_values():
    from screener_mcp.parsers.company import parse_peers_inline

    rows, insights = parse_peers_inline(PEERS)
    assert [r["Name"] for r in rows] == ["TCS", "Infosys"]
    tcs = rows[0]
    assert tcs["P/E"] and tcs["CMP Rs."] and tcs["Mar Cap Rs.Cr."] and tcs["ROCE"]
    # tooltip text must not leak into names or values
    assert all(len(v) < 20 for v in tcs.values())
    assert "BFSI Mix" in insights and insights["BFSI Mix"] == "BFSI vertical revenue share"
    assert "50M+ Clients" in insights  # unit caption "clients" isn't appended twice


def test_broad_industry_breadcrumb_counts_as_sector():
    from screener_mcp.core.indices import sector_index_for
    from screener_mcp.parsers.company import parse_overview, sector_breadcrumb

    assert sector_breadcrumb(PEERS) == {"Broad Industry": "IT - Software",
                                        "Industry": "Computers - Software & Consulting"}
    sectors = parse_overview(PEERS)["sectors"]
    assert sectors == ["IT - Software", "Computers - Software & Consulting"]
    assert sector_index_for(sectors)[0] == "it"


async def test_peers_data_prefers_inline_table_and_skips_ajax(monkeypatch):
    class NoNetwork:
        async def get_html(self, path, params=None):
            raise AssertionError("the AJAX peers endpoint should not be called when the page has the table")

    async def fake_client():
        return NoNetwork()

    monkeypatch.setattr(ct, "get_client", fake_client)
    page = cp.CompanyPage(requested_symbol="TCS", symbol="TCS", financial_type="consolidated", html=PEERS)
    data, missing, reason = await ct.peers_data(page)
    assert missing == [] and reason is None
    assert data["columns"][0] == "Name" and len(data["rows"]) == 2
    assert isinstance(data["rows"][0]["P/E"], float)
    assert data["sector_context"]["Broad Industry"] == "IT - Software"
    assert "BFSI Mix" in data["industry_kpi_columns"]
