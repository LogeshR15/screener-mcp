"""
Price-action metrics computed from Screener.in's public chart API.

  GET /api/company/{company_id}/chart/?q=Price-DMA50-DMA200-Volume&days=365

returns daily closes, 50/200-day moving averages, and volumes — no login
needed. Everything else (52-week range, DMA 20, RSI 14, volume vs its 20-day
average) is derived here, so technical screens work identically whether or not
Screener credentials are configured.

Note: the 52-week high/low here is on a *closing-price* basis. The overview's
"High / Low" on Screener.in may use intraday extremes, so they can differ a bit.
"""

import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from ..client import get_client

logger = logging.getLogger(__name__)

CHART_METRICS = "Price-DMA50-DMA200-Volume"
# One shared window (a little over a year) so every caller hits the same cache entry.
HISTORY_DAYS = 400
_STALE_AFTER_DAYS = 7

# ─── price-history cache ──────────────────────────────────────────────────────
# Daily bars only change once per session, yet every technical screen used to
# re-download a year of history per stock — the main reason screens took
# 15-60s under Screener's rate limiting. Cache the raw chart payload on disk:
#   * during NSE market hours (Mon-Fri 09:15-15:45 IST) for 15 minutes, since
#     the latest bar is still moving;
#   * outside market hours until the next session opens.
# Set SCREENER_PRICE_CACHE=0 to disable.
_IST = timezone(timedelta(hours=5, minutes=30))
_INTRADAY_TTL = 15 * 60
_CACHE_DIR = Path(os.getenv("SCREENER_PRICE_CACHE_DIR", str(Path.home() / ".screener-mcp" / "price_cache")))
_memory_cache: dict[str, tuple[float, int, dict]] = {}


def _cache_enabled() -> bool:
    return os.getenv("SCREENER_PRICE_CACHE", "1") not in ("0", "false", "no")


def _market_open(ist: datetime) -> bool:
    if ist.weekday() >= 5:
        return False
    minutes = ist.hour * 60 + ist.minute
    return 9 * 60 + 15 <= minutes <= 15 * 60 + 45


def _next_open(ist: datetime) -> datetime:
    candidate = ist.replace(hour=9, minute=15, second=0, microsecond=0)
    if ist >= candidate:
        candidate += timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


def cache_is_fresh(fetched_at: float, now: Optional[float] = None) -> bool:
    """Is a payload fetched at ``fetched_at`` (epoch secs) still current?"""
    now = now if now is not None else time.time()
    fetched = datetime.fromtimestamp(fetched_at, _IST)
    current = datetime.fromtimestamp(now, _IST)
    if _market_open(current):
        # moving bar: short TTL, and never trust a pre-open fetch
        return now - fetched_at < _INTRADAY_TTL and _market_open(fetched)
    if _market_open(fetched):
        # fetched intraday, market now closed → the closing bar has changed
        return False
    return current < _next_open(fetched)


# Screener's chart API switches bar size with the requested window: daily bars
# for about a year (400 days is daily), weekly bars for long ranges (1000 days
# is weekly). A cached weekly payload must never answer a daily request, or
# 14-day RSI / DMA 20 silently become 14-week / 20-week figures. The exact
# cut-over isn't documented, so the resolution is read from the payload's own
# bar spacing rather than guessed from `days`, and each resolution has its own
# cache entry.
_DAILY, _WEEKLY = "daily", "weekly"


def payload_resolution(payload: dict) -> Optional[str]:
    """'daily' or 'weekly' from the median gap between price bars; None if unknown."""
    for ds in (payload or {}).get("datasets", []):
        if ds.get("metric") != "Price":
            continue
        try:
            dates = [datetime.strptime(p[0], "%Y-%m-%d") for p in ds.get("values", [])]
        except (TypeError, ValueError, IndexError):
            return None
        gaps = sorted((b - a).days for a, b in zip(dates, dates[1:]))
        if not gaps:
            return None
        return _WEEKLY if gaps[len(gaps) // 2] >= 5 else _DAILY
    return None


def _cache_path(company_id: str, resolution: str) -> Path:
    suffix = "" if resolution == _DAILY else f".{resolution}"
    return _CACHE_DIR / f"{company_id}{suffix}.json"


def _cache_lookup(company_id: str, resolution: str) -> Optional[tuple[float, int, dict]]:
    key = f"{company_id}:{resolution}"
    hit = _memory_cache.get(key)
    if hit is None:
        try:
            raw = json.loads(_cache_path(company_id, resolution).read_text(encoding="utf-8"))
            # entries written before resolution was recorded can't be trusted → miss
            if raw.get("resolution") != resolution:
                return None
            hit = (raw["fetched_at"], raw["days"], raw["payload"])
            _memory_cache[key] = hit
        except (OSError, ValueError, KeyError, AttributeError):
            return None
    return hit


def _cache_get(company_id: str, days: int) -> Optional[dict]:
    # A shorter window than a cached daily payload is daily too, so trim it.
    hit = _cache_lookup(company_id, _DAILY)
    if hit and hit[1] >= days and cache_is_fresh(hit[0]):
        return hit[2]
    # A weekly payload only answers the exact window it was fetched for: a
    # shorter request might be served daily upstream.
    hit = _cache_lookup(company_id, _WEEKLY)
    if hit and hit[1] == days and cache_is_fresh(hit[0]):
        return hit[2]
    return None


def _cache_put(company_id: str, days: int, payload: dict):
    resolution = payload_resolution(payload)
    if resolution is None:
        return
    now = time.time()
    _memory_cache[f"{company_id}:{resolution}"] = (now, days, payload)
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(company_id, resolution).write_text(
            json.dumps({"fetched_at": now, "days": days, "resolution": resolution, "payload": payload}),
            encoding="utf-8",
        )
    except OSError as e:
        logger.debug("price cache write failed for %s: %s", company_id, e)


def clear_price_cache():
    _memory_cache.clear()


@dataclass
class PriceHistory:
    dates: list[str] = field(default_factory=list)
    closes: list[float] = field(default_factory=list)
    volumes: list[Optional[float]] = field(default_factory=list)
    dma50: dict[str, float] = field(default_factory=dict)
    dma200: dict[str, float] = field(default_factory=dict)


def parse_chart(payload: dict) -> PriceHistory:
    hist = PriceHistory()
    volumes: dict[str, float] = {}
    for ds in (payload or {}).get("datasets", []):
        metric = ds.get("metric")
        values = ds.get("values", [])
        if metric == "Price":
            for point in values:
                try:
                    hist.dates.append(point[0])
                    hist.closes.append(float(point[1]))
                except (TypeError, ValueError, IndexError):
                    continue
        elif metric in ("DMA50", "DMA200"):
            target = hist.dma50 if metric == "DMA50" else hist.dma200
            for point in values:
                try:
                    target[point[0]] = float(point[1])
                except (TypeError, ValueError, IndexError):
                    continue
        elif metric == "Volume":
            for point in values:
                try:
                    volumes[point[0]] = float(point[1])
                except (TypeError, ValueError, IndexError):
                    continue
    hist.volumes = [volumes.get(d) for d in hist.dates]
    return hist


async def fetch_price_history(company_id: str, days: int = HISTORY_DAYS) -> PriceHistory:
    """Price history for a company/index id, served from cache when current.

    Screener returns daily bars for windows up to about a year and weekly bars
    for long ranges. A cached daily payload covering more days than requested
    is trimmed to the requested window, so a 365-day fetch also serves later
    120-day requests; a weekly payload is never reused for a shorter window.
    """
    days = int(days)
    payload = _cache_get(company_id, days) if _cache_enabled() else None
    if payload is None:
        client = await get_client()
        payload = await client.get_json(
            f"/api/company/{company_id}/chart/",
            params={"q": CHART_METRICS, "days": str(days)},
        )
        payload = payload if isinstance(payload, dict) else {}
        if _cache_enabled() and payload.get("datasets"):
            _cache_put(company_id, days, payload)
    hist = parse_chart(payload)
    return _trim(hist, days)


def _trim(hist: PriceHistory, days: int) -> PriceHistory:
    if not hist.dates:
        return hist
    cutoff = (datetime.strptime(hist.dates[-1], "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
    keep = [i for i, d in enumerate(hist.dates) if d > cutoff]
    if len(keep) == len(hist.dates):
        return hist
    return PriceHistory(
        dates=[hist.dates[i] for i in keep],
        closes=[hist.closes[i] for i in keep],
        volumes=[hist.volumes[i] for i in keep],
        dma50=hist.dma50,
        dma200=hist.dma200,
    )


# ─── indicators ────────────────────────────────────────────────────────────────

def sma(values: list[float], n: int) -> Optional[float]:
    if len(values) < n or n <= 0:
        return None
    return sum(values[-n:]) / n


def rsi(closes: list[float], period: int = 14) -> Optional[float]:
    """Wilder's RSI over the full series (needs period + 1 closes)."""
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for prev, cur in zip(closes, closes[1:]):
        change = cur - prev
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for g, l in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def pct_return(closes: list[float], sessions: int) -> Optional[float]:
    if len(closes) <= sessions or closes[-1 - sessions] == 0:
        return None
    return (closes[-1] / closes[-1 - sessions] - 1) * 100


def _r(x: Optional[float], nd: int = 2) -> Optional[float]:
    return None if x is None else round(x, nd)


def compute_technicals(hist: PriceHistory, today: Optional[date] = None) -> tuple[dict, list[str]]:
    """Return (metrics, warnings). Metrics that can't be computed are None."""
    warnings: list[str] = []
    closes = hist.closes
    if not closes:
        return {}, ["No price history returned by Screener.in's chart API."]

    last_date = hist.dates[-1]
    price = closes[-1]
    window = closes[-250:]  # ≈ 52 weeks of sessions
    high_52w, low_52w = max(window), min(window)
    if len(closes) < 240:
        warnings.append(f"Only {len(closes)} sessions of history — 52-week range covers less than a year.")

    dma20 = sma(closes, 20)
    dma50 = hist.dma50.get(last_date) or sma(closes, 50)
    dma200 = hist.dma200.get(last_date) or sma(closes, 200)
    if dma200 is None:
        warnings.append("Not enough history for a 200 DMA.")

    vols = hist.volumes
    volume = vols[-1] if vols else None
    prior = [v for v in vols[-21:-1] if v is not None]
    avg_vol_20 = sum(prior) / len(prior) if len(prior) >= 15 else None
    volume_ratio = volume / avg_vol_20 if volume is not None and avg_vol_20 else None

    try:
        age = ((today or date.today()) - datetime.strptime(last_date, "%Y-%m-%d").date()).days
        if age > _STALE_AFTER_DAYS:
            warnings.append(f"Latest price is from {last_date} ({age} days old) — the stock may be suspended or illiquid.")
    except ValueError:
        pass

    def vs(level):
        return _r((price / level - 1) * 100) if level else None

    metrics = {
        "as_of": last_date,
        "price": _r(price),
        "high_52w": _r(high_52w),
        "low_52w": _r(low_52w),
        "pct_above_52w_low": _r((price / low_52w - 1) * 100) if low_52w else None,
        "pct_below_52w_high": _r((1 - price / high_52w) * 100) if high_52w else None,
        "dma20": _r(dma20),
        "dma50": _r(dma50),
        "dma200": _r(dma200),
        "pct_vs_dma20": vs(dma20),
        "pct_vs_dma50": vs(dma50),
        "pct_vs_dma200": vs(dma200),
        "rsi14": _r(rsi(closes, 14), 1),
        "volume": volume,
        "avg_volume_20d": _r(avg_vol_20, 0),
        "volume_vs_20d_avg": _r(volume_ratio),
        "return_1w_pct": _r(pct_return(closes, 5)),
        "return_1m_pct": _r(pct_return(closes, 21)),
        "return_3m_pct": _r(pct_return(closes, 63)),
        "basis": "daily closes (52W range is close-based)",
    }
    return metrics, warnings


async def price_freshness(company_id: str) -> dict:
    """When is the latest price from, and is it a live intraday print or a close?

    Uses the (cached) chart series: its last bar is today's during market
    hours, otherwise the latest close.
    """
    hist = await fetch_price_history(company_id)
    if not hist.closes:
        return {}
    now = datetime.now(_IST)
    last_date = hist.dates[-1]
    intraday = _market_open(now) and last_date == now.strftime("%Y-%m-%d")
    prev = hist.closes[-2] if len(hist.closes) > 1 else None
    age_days = (now.date() - datetime.strptime(last_date, "%Y-%m-%d").date()).days
    out = {
        "price_as_of": last_date,
        "price_basis": (
            "intraday — market open, latest trade (may be delayed a few minutes)"
            if intraday else f"last close ({last_date})"
        ),
        "market_open_now": _market_open(now),
        "last_close_or_trade": round(hist.closes[-1], 2),
        "previous_close": round(prev, 2) if prev else None,
        "day_change_pct": round((hist.closes[-1] / prev - 1) * 100, 2) if prev else None,
    }
    if age_days > 4:
        out["stale"] = True
        out["stale_note"] = f"Latest price is {age_days} days old — the stock may be suspended or thinly traded."
    return out
