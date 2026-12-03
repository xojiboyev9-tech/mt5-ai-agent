"""
MT5 AI Trading Agent — Bozor ma'lumotlari va OHLCV shamchalar (Candlestick) oqimi.
1) Real vaqt kotirovkalari (Yahoo Finance public chart API orqali hech qanday kalitsiz ishlaydi)
2) Offline / Fallback rejimida realistik Geometric Brownian Motion + mean-reversion shamcha generatori
Qo'llab-quvvatlanadigan instrumentlar:
- XAUUSD (Oltin / Gold)
- EURUSD (Euro / US Dollar)
- GBPUSD (British Pound / US Dollar)
- US30   (Dow Jones Industrial Average)
- NAS100 (Nasdaq 100)
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

import httpx

INSTRUMENTS: dict[str, dict[str, Any]] = {
    "XAUUSD": {
        "symbol": "XAUUSD",
        "name": "Oltin / Gold Spot",
        "category": "Metall",
        "yahoo_ticker": "GC=F",
        "digits": 2,
        "pip_size": 0.10,
        "contract_size": 100.0,  # 1 lot = 100 oz ($1 move = $100 per 1.0 lot)
        "base_price": 2658.40,
        "volatility": 0.0022,
        "spread": 0.25,
    },
    "EURUSD": {
        "symbol": "EURUSD",
        "name": "Euro / US Dollar",
        "category": "Forex",
        "yahoo_ticker": "EURUSD=X",
        "digits": 5,
        "pip_size": 0.0001,
        "contract_size": 100000.0,  # 1 lot = 100,000 EUR ($10 per pip)
        "base_price": 1.05840,
        "volatility": 0.0008,
        "spread": 0.00012,
    },
    "GBPUSD": {
        "symbol": "GBPUSD",
        "name": "Pound / US Dollar",
        "category": "Forex",
        "yahoo_ticker": "GBPUSD=X",
        "digits": 5,
        "pip_size": 0.0001,
        "contract_size": 100000.0,
        "base_price": 1.27420,
        "volatility": 0.0009,
        "spread": 0.00015,
    },
    "US30": {
        "symbol": "US30",
        "name": "Dow Jones 30 Index",
        "category": "Indeks",
        "yahoo_ticker": "YM=F",
        "digits": 1,
        "pip_size": 1.0,
        "contract_size": 1.0,  # CFD mini/standard: $1 per point per 1.0 lot
        "base_price": 44780.0,
        "volatility": 0.0018,
        "spread": 2.2,
    },
    "NAS100": {
        "symbol": "NAS100",
        "name": "Nasdaq 100 Tech Index",
        "category": "Indeks",
        "yahoo_ticker": "NQ=F",
        "digits": 1,
        "pip_size": 1.0,
        "contract_size": 1.0,
        "base_price": 20945.0,
        "volatility": 0.0024,
        "spread": 1.6,
    },
}

TIMEFRAME_MAP = {
    "M5": {"yf_interval": "5m", "yf_range": "5d", "seconds": 300},
    "M15": {"yf_interval": "15m", "yf_range": "5d", "seconds": 900},
    "H1": {"yf_interval": "60m", "yf_range": "1mo", "seconds": 3600},
    "H4": {"yf_interval": "60m", "yf_range": "1mo", "seconds": 14400},
}


class MarketDataFeed:
    def __init__(self) -> None:
        self._candles_cache: dict[str, tuple[float, list[dict[str, Any]], str]] = {}
        self._sim_series: dict[str, list[dict[str, Any]]] = {}
        self._live_ticks: dict[str, dict[str, Any]] = {}
        self._rng = random.Random(4242)
        self._init_simulated_series()

    def _init_simulated_series(self) -> None:
        now = int(time.time())
        step = 900  # 15m base
        for sym, meta in INSTRUMENTS.items():
            price = meta["base_price"]
            digits = meta["digits"]
            vol = meta["volatility"]
            candles: list[dict[str, Any]] = []
            wave_phase = self._rng.uniform(0, math.pi * 2)
            for i in range(140):
                ts = now - (140 - i) * step
                # Trend + wave + impulse structure so indicators produce realistic setups
                trend_bias = math.sin(wave_phase + i * 0.09) * vol * 0.55
                shock = self._rng.gauss(trend_bias, vol)
                open_p = price
                close_p = max(open_p * 0.5, open_p * (1.0 + shock))
                wick_up = abs(self._rng.gauss(0, vol * 0.65)) * open_p
                wick_dn = abs(self._rng.gauss(0, vol * 0.65)) * open_p
                high_p = max(open_p, close_p) + wick_up
                low_p = min(open_p, close_p) - wick_dn
                candles.append(
                    {
                        "time": ts,
                        "open": round(open_p, digits),
                        "high": round(high_p, digits),
                        "low": round(low_p, digits),
                        "close": round(close_p, digits),
                        "volume": int(abs(shock / vol) * 850 + self._rng.randint(220, 900)),
                    }
                )
                price = close_p
            self._sim_series[sym] = candles
            self._update_tick_from_candles(sym, candles, source="simulator")

    def _update_tick_from_candles(
        self, symbol: str, candles: list[dict[str, Any]], source: str
    ) -> None:
        if not candles:
            return
        meta = INSTRUMENTS[symbol]
        digits = meta["digits"]
        spread = meta["spread"]
        last_close = candles[-1]["close"]
        prev_close = candles[-24]["close"] if len(candles) > 24 else candles[0]["open"]
        change_pct = ((last_close - prev_close) / prev_close * 100.0) if prev_close else 0.0
        bid = round(last_close - spread / 2.0, digits)
        ask = round(last_close + spread / 2.0, digits)
        self._live_ticks[symbol] = {
            "symbol": symbol,
            "name": meta["name"],
            "category": meta["category"],
            "digits": digits,
            "bid": bid,
            "ask": ask,
            "mid": round(last_close, digits),
            "spread": spread,
            "change_pct": round(change_pct, 2),
            "high_24h": round(max(c["high"] for c in candles[-32:]), digits),
            "low_24h": round(min(c["low"] for c in candles[-32:]), digits),
            "source": source,
            "updated_at": int(time.time()),
        }

    def step_simulator_ticks(self) -> dict[str, dict[str, Any]]:
        """Har bir necha soniyada narxlarni jonli harakatlantirib turadi (Demo SL/TP ishlashi uchun)."""
        now = int(time.time())
        for sym, meta in INSTRUMENTS.items():
            series = self._sim_series[sym]
            last = series[-1]
            digits = meta["digits"]
            vol = meta["volatility"] * 0.22
            drift = math.sin(now / 180.0 + hash(sym) % 7) * vol * 0.25
            delta = random.gauss(drift, vol)
            new_close = round(max(last["close"] * 0.2, last["close"] * (1.0 + delta)), digits)

            if now - last["time"] >= 900:
                series.append(
                    {
                        "time": now,
                        "open": last["close"],
                        "high": max(last["close"], new_close),
                        "low": min(last["close"], new_close),
                        "close": new_close,
                        "volume": random.randint(250, 950),
                    }
                )
                if len(series) > 180:
                    series.pop(0)
            else:
                last["close"] = new_close
                last["high"] = round(max(last["high"], new_close), digits)
                last["low"] = round(min(last["low"], new_close), digits)
                last["volume"] += random.randint(3, 18)

            # Agar yaqinda real Yahoo narx olingan bo'lsa, kichik mikro-tebranish qo'shamiz
            existing = self._live_ticks.get(sym)
            if existing and existing.get("source") == "live_market" and (now - existing["updated_at"] < 90):
                micro = existing["mid"] * random.gauss(0, meta["volatility"] * 0.06)
                mid = round(existing["mid"] + micro, digits)
                existing["mid"] = mid
                existing["bid"] = round(mid - meta["spread"] / 2.0, digits)
                existing["ask"] = round(mid + meta["spread"] / 2.0, digits)
            else:
                self._update_tick_from_candles(sym, series, source="simulator")

        return self._live_ticks

    async def fetch_candles(
        self, symbol: str, timeframe: str = "M15", limit: int = 100
    ) -> tuple[list[dict[str, Any]], str]:
        symbol = symbol.upper()
        if symbol not in INSTRUMENTS:
            raise ValueError(f"Noma'lum instrument: {symbol}")

        tf = timeframe.upper() if timeframe.upper() in TIMEFRAME_MAP else "M15"
        cache_key = f"{symbol}:{tf}"
        now = time.time()

        cached = self._candles_cache.get(cache_key)
        if cached and (now - cached[0] < 45):
            return cached[1][-limit:], cached[2]

        meta = INSTRUMENTS[symbol]
        tf_cfg = TIMEFRAME_MAP[tf]
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{meta['yahoo_ticker']}"
            f"?interval={tf_cfg['yf_interval']}&range={tf_cfg['yf_range']}"
        )

        try:
            async with httpx.AsyncClient(
                timeout=4.5,
                headers={"User-Agent": "Mozilla/5.0 (compatible; MT5AIAgent/1.0)"},
            ) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    payload = resp.json()
                    result = (payload.get("chart", {}).get("result") or [None])[0]
                    if result:
                        timestamps = result.get("timestamp") or []
                        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
                        opens = quote.get("open") or []
                        highs = quote.get("high") or []
                        lows = quote.get("low") or []
                        closes = quote.get("close") or []
                        volumes = quote.get("volume") or []

                        digits = meta["digits"]
                        parsed: list[dict[str, Any]] = []
                        for i, ts in enumerate(timestamps):
                            o = opens[i] if i < len(opens) else None
                            h = highs[i] if i < len(highs) else None
                            l = lows[i] if i < len(lows) else None
                            c = closes[i] if i < len(closes) else None
                            v = volumes[i] if i < len(volumes) and volumes[i] is not None else 500
                            if None in (o, h, l, c):
                                continue
                            parsed.append(
                                {
                                    "time": int(ts),
                                    "open": round(float(o), digits),
                                    "high": round(float(h), digits),
                                    "low": round(float(l), digits),
                                    "close": round(float(c), digits),
                                    "volume": int(v),
                                }
                            )

                        if len(parsed) >= 35:
                            # H4 bo'lsa 4 ta H1 shamchani birlashtiramiz
                            if tf == "H4":
                                agg: list[dict[str, Any]] = []
                                for idx in range(0, len(parsed) - 3, 4):
                                    chunk = parsed[idx : idx + 4]
                                    agg.append(
                                        {
                                            "time": chunk[0]["time"],
                                            "open": chunk[0]["open"],
                                            "high": max(x["high"] for x in chunk),
                                            "low": min(x["low"] for x in chunk),
                                            "close": chunk[-1]["close"],
                                            "volume": sum(x["volume"] for x in chunk),
                                        }
                                    )
                                if len(agg) >= 30:
                                    parsed = agg

                            self._candles_cache[cache_key] = (now, parsed, "live_market")
                            self._sim_series[symbol] = parsed[-140:]
                            self._update_tick_from_candles(symbol, parsed, source="live_market")
                            return parsed[-limit:], "live_market"
        except Exception:
            pass

        # Fallback: Simulator shamchalari
        sim = self._sim_series[symbol]
        self._update_tick_from_candles(symbol, sim, source="simulator")
        return sim[-limit:], "simulator"

    def get_quote(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.upper()
        if symbol not in self._live_ticks:
            self._update_tick_from_candles(symbol, self._sim_series[symbol], source="simulator")
        return self._live_ticks[symbol]

    def get_all_quotes(self) -> list[dict[str, Any]]:
        return [self.get_quote(sym) for sym in INSTRUMENTS]


def calculate_pnl_usd(
    symbol: str,
    side: str,
    lot_size: float,
    open_price: float,
    current_price: float,
) -> float:
    meta = INSTRUMENTS[symbol.upper()]
    diff = (current_price - open_price) if side.upper() == "BUY" else (open_price - current_price)
    return round(diff * meta["contract_size"] * lot_size, 2)


def calculate_recommended_lot(
    symbol: str,
    balance: float,
    risk_percent: float,
    entry_price: float,
    stop_loss: float,
) -> float:
    meta = INSTRUMENTS[symbol.upper()]
    sl_distance = abs(entry_price - stop_loss)
    if sl_distance <= 0:
        return 0.01
    risk_usd = balance * (max(0.1, min(risk_percent, 10.0)) / 100.0)
    loss_per_one_lot = sl_distance * meta["contract_size"]
    if loss_per_one_lot <= 0:
        return 0.01
    raw_lot = risk_usd / loss_per_one_lot
    return round(max(0.01, min(raw_lot, 20.0)), 2)


market_feed = MarketDataFeed()
