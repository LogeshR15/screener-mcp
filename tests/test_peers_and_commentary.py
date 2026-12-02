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


def test_search_market_commentary_call_matches_signature():
    # server.py once passed a stray 4th positional arg (`True`) that the
    # implementation does not accept, so every call raised TypeError.
    params = inspect.signature(documents.search_market_commentary).parameters
    assert list(params) == ["question", "symbols", "top_k_per_symbol"]
    src = inspect.getsource(server)
    assert "(question, symbols, True, top_k_per_symbol)" not in src
