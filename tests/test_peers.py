"""
Peer comparison against Screener's Dec 2026 layout (issues #22, #25):
inline peer table, "Broad Industry" breadcrumb, POST-only peers endpoint,
"Other similar companies" rows without KPI cells, and the
search_market_commentary call signature.
"""

import inspect
from pathlib import Path

from screener_mcp import server
from screener_mcp.core import company_page as cp
from screener_mcp.tools import company_tools as ct
from screener_mcp.tools import documents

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
    # columns keep the page's order: name, KPI columns, then the standard ones
    keys = list(tcs)
    assert keys[0] == "Name" and keys.index("BFSI Mix") < keys.index("P/E")


def test_broad_industry_breadcrumb_counts_as_sector():
    from screener_mcp.core.indices import sector_index_for
    from screener_mcp.parsers.company import parse_overview, sector_breadcrumb

    assert sector_breadcrumb(PEERS) == {"Broad Industry": "IT - Software",
                                        "Industry": "Computers - Software & Consulting"}
    sectors = parse_overview(PEERS)["sectors"]
    assert sectors == ["IT - Software", "Computers - Software & Consulting"]
    assert sector_index_for(sectors)[0] == "it"


OTHER_SIMILAR = """
<table><tbody>
<tr>
  <th><input type="checkbox"></th>
  <th>Paints &amp; coatings</th>
  <th data-column-group="key-insights">Capacity<span class="tooltip">Installed capacity</span></th>
  <th data-column-group="key-insights">Outlets</th>
  <th>CMP</th><th>Mar Cap</th><th>ROCE</th>
</tr>
<tr>
  <td><input type="checkbox"></td>
  <td>Asian Paints<span class="tooltip">Decorative paint leader, largest player</span></td>
  <td data-column-group="key-insights">2,000</td><td data-column-group="key-insights">1.6L</td>
  <td>2,400</td><td>2,30,000</td><td>28.1</td>
</tr>
<tr>
  <td><input type="checkbox"></td>
  <td>Shalimar Paints</td>
  <td colspan="2">Other similar companies</td>
  <td>130</td><td>1,100</td><td>-14</td>
</tr>
<tr>
  <td><input type="checkbox"></td>
  <td>Sirca Paints</td>
  <td>320</td><td>1,750</td><td>22.5</td>
</tr>
</tbody></table>
"""


def test_other_similar_rows_do_not_shift_columns():
    from screener_mcp.parsers.company import parse_peers_ajax

    rows = parse_peers_ajax(OTHER_SIMILAR)
    assert [r["Name"] for r in rows] == ["Asian Paints", "Shalimar Paints", "Sirca Paints"]
    assert rows[0] == {"Name": "Asian Paints", "Capacity": "2,000", "Outlets": "1.6L",
                       "CMP": "2,400", "Mar Cap": "2,30,000", "ROCE": "28.1"}
    for row, cmp_, mcap, roce in ((rows[1], "130", "1,100", "-14"), (rows[2], "320", "1,750", "22.5")):
        assert (row["CMP"], row["Mar Cap"], row["ROCE"]) == (cmp_, mcap, roce)
        assert "Capacity" not in row  # no KPI value invented for these rows
    assert "Other similar" not in " ".join(v for r in rows for v in r.values())


async def test_peers_data_prefers_inline_table_and_skips_ajax(monkeypatch):
    class NoNetwork:
        async def post_html(self, path):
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


async def test_peers_fallback_posts_to_endpoint(monkeypatch):
    calls = []

    class FakeClient:
        async def post_html(self, path):
            calls.append(path)
            return OTHER_SIMILAR

    async def fake_client():
        return FakeClient()

    monkeypatch.setattr(ct, "get_client", fake_client)
    html = '<div id="company-info" data-warehouse-id="6594812"></div>'
    page = cp.CompanyPage(requested_symbol="ASIANPAINT", symbol="ASIANPAINT",
                          financial_type="consolidated", html=html)
    data, missing, reason = await ct.peers_data(page)
    assert calls == ["/api/company/6594812/peers/"]
    assert missing == [] and len(data["rows"]) == 3


async def test_peers_endpoint_failure_is_reported_not_raised(monkeypatch):
    class Failing:
        async def post_html(self, path):
            raise RuntimeError("405")

    async def fake_client():
        return Failing()

    monkeypatch.setattr(ct, "get_client", fake_client)
    html = '<div id="company-info" data-warehouse-id="1"></div>'
    page = cp.CompanyPage(requested_symbol="X", symbol="X", financial_type="consolidated", html=html)
    data, missing, reason = await ct.peers_data(page)
    assert missing == ["peers"] and data["rows"] == []
    assert "RuntimeError" in reason


async def test_search_market_commentary_passes_matching_args(monkeypatch):
    seen = {}

    async def fake(question, symbols, top_k_per_symbol=3):
        seen.update(question=question, symbols=symbols, top_k=top_k_per_symbol)
        return "ok"

    # the wrapper must call the implementation with arguments it accepts
    inspect.signature(documents.search_market_commentary).bind("q", ["A"], 5)
    monkeypatch.setattr(server, "_search_market_commentary", fake)
    env = await server.search_market_commentary("raw material costs", ["ASIANPAINT"], 5)
    assert env["status"] != "error", env
    assert seen == {"question": "raw material costs", "symbols": ["ASIANPAINT"], "top_k": 5}
