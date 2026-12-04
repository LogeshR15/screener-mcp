"""Regressions: peers endpoint is POST-only + redesigned table, and
search_market_commentary must call its implementation with matching args."""
import inspect

from screener_mcp import server
from screener_mcp.parsers.company import parse_peers_ajax
from screener_mcp.tools import documents

PEERS_HTML = """
<table><tbody>
<tr>
  <th class="text"><input type="checkbox" data-select-all></th>
  <th class="text"><div class="wrap-to-column">Paints &amp; coatings</div></th>
  <th><span class="ink-600">Rs.</span><br><span>CMP</span>
      <span class="tooltip">Current Price</span></th>
  <th><span>P/E</span></th>
</tr>
<tr>
  <td class="text"></td>
  <td class="text"><div>Asian Paints
    <span class="tooltip"><span>Decorative paint leader</span><br>
    <span>Long blurb about the company.</span></span></div></td>
  <td>2,566</td><td>49.7</td>
</tr>
</tbody></table>
"""


def test_parse_peers_ajax_strips_tooltips_and_names_columns():
    rows = parse_peers_ajax(PEERS_HTML)
    assert len(rows) == 1
    assert rows[0]["Name"] == "Asian Paints"
    assert rows[0]["S.No."] == ""
    assert "2,566" in rows[0].values()


GROUPED_HTML = """
<table><tbody>
<tr>
  <th class="text"><input type="checkbox"></th>
  <th class="text"><div>Paints</div></th>
  <th data-column-group="key-insights"><span>Capacity</span></th>
  <th data-column-group="key-insights"><span>Outlets</span></th>
  <th><span>CMP</span></th><th><span>P/E</span></th>
</tr>
<tr><td></td><td>Close Peer</td><td>2.29</td><td>170,000</td><td>2,567</td><td>49.7</td></tr>
<tr class="row-group-start"><td></td><td>Other One</td>
  <td colspan="2" rowspan="2" class="row-group-label">Other similar companies</td>
  <td>117</td><td>116</td></tr>
<tr><td></td><td>Other Two</td><td>58</td><td>2</td></tr>
</tbody></table>
"""


def test_parse_peers_ajax_realigns_other_similar_rows():
    rows = {r["Name"]: r for r in parse_peers_ajax(GROUPED_HTML)}
    assert rows["Close Peer"]["Capacity"] == "2.29"
    for name, cmp_, pe in [("Other One", "117", "116"), ("Other Two", "58", "2")]:
        assert rows[name]["CMP"] == cmp_ and rows[name]["P/E"] == pe
        assert rows[name]["Capacity"] == "" and rows[name]["Outlets"] == ""


def test_search_market_commentary_call_matches_signature():
    # server.py once passed a stray 4th positional arg (`True`) that the
    # implementation does not accept, so every call raised TypeError.
    params = inspect.signature(documents.search_market_commentary).parameters
    assert list(params) == ["question", "symbols", "top_k_per_symbol"]
    src = inspect.getsource(server)
    assert "(question, symbols, True, top_k_per_symbol)" not in src


def test_peers_data_degrades_when_endpoint_refuses(monkeypatch):
    # Logged-out sessions get 403 from the POST-only peers endpoint. That must
    # come back as "peers missing" with a reason, not an exception, so
    # get_full_analysis still returns the rest of the report.
    import asyncio

    import httpx

    from screener_mcp.core.company_page import CompanyPage
    from screener_mcp.tools import company_tools

    class RefusingClient:
        logged_in = False

        async def post_html(self, path, referer=""):
            req = httpx.Request("POST", "https://www.screener.in" + path)
            raise httpx.HTTPStatusError("403", request=req, response=httpx.Response(403, request=req))

    async def fake_get_client():
        return RefusingClient()

    monkeypatch.setattr(company_tools, "get_client", fake_get_client)
    page = CompanyPage(
        requested_symbol="ASIANPAINT", symbol="ASIANPAINT", financial_type="consolidated",
        html='<div id="company-info" data-warehouse-id="6594812"></div>',
    )
    data, missing, reason = asyncio.run(company_tools.peers_data(page))
    assert missing == ["peers"]
    assert data["rows"] == []
    assert "HTTP 403" in reason and "SCREENER_USERNAME" in reason
