"""
Offline tests for local state safety (portfolio.json, notebook notes).

Regression: an unreadable portfolio.json used to load as an empty portfolio, so
the next add/update/remove saved over every holding.
"""

import json

import pytest

from screener_mcp import server
from screener_mcp.core import local_store
from screener_mcp.tools import notebook as nb
from screener_mcp.tools import portfolio as pf


@pytest.fixture
def portfolio_path(tmp_path, monkeypatch):
    path = tmp_path / "portfolio.json"
    monkeypatch.setattr(pf, "_PORTFOLIO_PATH", path)
    return path


@pytest.fixture
def notes_dir(tmp_path, monkeypatch):
    base = tmp_path / "notebooks"
    monkeypatch.setattr(nb, "_BASE_DIR", base)
    return base


# ─── portfolio ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("content", [
    '{"holdings": {"TCS": {"quantity": 10, "avg_price"',   # truncated write
    "not json at all",
    '["a", "list"]',
    '{"holdings": ["TCS"]}',
])
async def test_corrupt_portfolio_errors_and_is_left_untouched(portfolio_path, content):
    portfolio_path.write_text(content, encoding="utf-8")

    env = await server.add_portfolio_stock("INFY", 5, 1500)

    assert env["status"] == "error"
    assert env["error"]["type"] == "local_data_unreadable"
    assert env["error"]["path"] == str(portfolio_path)
    assert portfolio_path.read_text(encoding="utf-8") == content
    assert not local_store.backup_path(portfolio_path).exists()


async def test_corrupt_portfolio_blocks_every_tool(portfolio_path):
    portfolio_path.write_bytes(b"\xff\xfe garbage")
    for env in (
        await server.get_portfolio(),
        await server.update_portfolio_stock("TCS", quantity=1),
        await server.remove_portfolio_stock("TCS"),
    ):
        assert env["error"]["type"] == "local_data_unreadable"
    assert portfolio_path.read_bytes() == b"\xff\xfe garbage"


async def test_missing_portfolio_is_empty_and_first_save_creates_it(portfolio_path):
    env = await server.get_portfolio()
    assert env["status"] == "ok" and "empty" in env["data"]["report"]

    env = await server.add_portfolio_stock("TCS", 10, 3000)
    assert env["status"] == "ok"
    assert json.loads(portfolio_path.read_text(encoding="utf-8"))["holdings"]["TCS"]["quantity"] == 10
    assert not local_store.backup_path(portfolio_path).exists()   # nothing to back up yet


async def test_portfolio_save_keeps_previous_version_as_bak(portfolio_path):
    await server.add_portfolio_stock("TCS", 10, 3000)
    await server.add_portfolio_stock("INFY", 5, 1500)

    bak = json.loads(local_store.backup_path(portfolio_path).read_text(encoding="utf-8"))
    cur = json.loads(portfolio_path.read_text(encoding="utf-8"))
    assert set(bak["holdings"]) == {"TCS"}
    assert set(cur["holdings"]) == {"TCS", "INFY"}
    assert sorted(p.name for p in portfolio_path.parent.iterdir()) == ["portfolio.json", "portfolio.json.bak"]


async def test_corrupt_portfolio_error_points_at_backup(portfolio_path):
    await server.add_portfolio_stock("TCS", 10, 3000)
    await server.add_portfolio_stock("INFY", 5, 1500)
    portfolio_path.write_text("{", encoding="utf-8")

    env = await server.get_portfolio()
    assert str(local_store.backup_path(portfolio_path)) in env["error"]["message"]


def test_failed_write_leaves_original_and_no_temp_file(tmp_path, monkeypatch):
    path = tmp_path / "data.json"
    local_store.write_json_atomic(path, {"v": 1})

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(local_store.os, "replace", boom)
    with pytest.raises(OSError):
        local_store.write_json_atomic(path, {"v": 2})

    assert json.loads(path.read_text(encoding="utf-8")) == {"v": 1}
    assert not list(tmp_path.glob("*.tmp"))


def test_write_is_utf8(tmp_path):
    path = tmp_path / "data.json"
    local_store.write_json_atomic(path, {"note": "₹ price"})
    assert "₹" in path.read_text(encoding="utf-8")


# ─── notebook ─────────────────────────────────────────────────────────────────

def _write_note(base, symbol, nid, text):
    d = base / symbol
    d.mkdir(parents=True, exist_ok=True)
    note = {"note_id": nid, "symbol": symbol, "created_at": "2026-12-01T10:00:00",
            "updated_at": "2026-12-01T10:00:00", "entries": [{"timestamp": "2026-12-01T10:00:00", "text": text}]}
    (d / f"{nid}.json").write_text(json.dumps(note), encoding="utf-8")


async def test_append_to_corrupt_note_errors_and_leaves_it(notes_dir):
    (notes_dir / "TCS").mkdir(parents=True)
    bad = notes_dir / "TCS" / "deadbeef.json"
    bad.write_text('{"entries": [', encoding="utf-8")

    env = await server.notebook_ai("append", note_id="deadbeef", content="more")
    assert env["error"]["type"] == "local_data_unreadable"
    assert bad.read_text(encoding="utf-8") == '{"entries": ['

    env = await server.notebook_ai("read", note_id="deadbeef")
    assert env["error"]["type"] == "local_data_unreadable"


async def test_list_and_summarize_skip_damaged_note_and_say_so(notes_dir):
    _write_note(notes_dir, "TCS", "aaaa1111", "Strong deal wins")
    (notes_dir / "TCS" / "bbbb2222.json").write_text("garbage", encoding="utf-8")

    env = await server.notebook_ai("list")
    assert env["status"] == "partial"
    assert "aaaa1111" in env["data"]["report"]
    assert "1 unreadable" in env["data"]["report"]
    assert any("bbbb2222.json" in w for w in env["warnings"])

    env = await server.notebook_ai("summarize", symbol="TCS")
    assert env["status"] == "partial"
    assert "Strong deal wins" in env["data"]["report"]
    assert "1 unreadable" in env["data"]["report"]


async def test_list_with_only_damaged_notes_is_not_silently_empty(notes_dir):
    (notes_dir / "TCS").mkdir(parents=True)
    (notes_dir / "TCS" / "bbbb2222.json").write_text("garbage", encoding="utf-8")

    env = await server.notebook_ai("list")
    assert env["status"] == "partial" and env["warnings"]


async def test_clean_notebook_list_stays_ok(notes_dir):
    _write_note(notes_dir, "TCS", "aaaa1111", "Strong deal wins")
    env = await server.notebook_ai("list")
    assert env["status"] == "ok" and env["warnings"] == []


async def test_append_keeps_backup_and_bak_is_not_listed_as_a_note(notes_dir):
    env = await server.notebook_ai("create", symbol="TCS", content="first")
    nid = env["data"]["report"].split("`")[1]
    await server.notebook_ai("append", note_id=nid, content="second")

    path = notes_dir / "TCS" / f"{nid}.json"
    assert len(json.loads(local_store.backup_path(path).read_text(encoding="utf-8"))["entries"]) == 1
    assert len(json.loads(path.read_text(encoding="utf-8"))["entries"]) == 2

    env = await server.notebook_ai("list")
    assert "1 notes" in env["data"]["report"] and env["status"] == "ok"


async def test_damaged_note_can_still_be_deleted(notes_dir):
    (notes_dir / "TCS").mkdir(parents=True)
    bad = notes_dir / "TCS" / "deadbeef.json"
    bad.write_text("garbage", encoding="utf-8")
    env = await server.notebook_ai("delete", note_id="deadbeef")
    assert env["status"] == "ok" and not bad.exists()
