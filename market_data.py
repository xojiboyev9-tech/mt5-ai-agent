"""
MT5 AI Trading Agent — Jonli Spot Bozor Ma'lumotlari (Real-Time Spot Tick + OHLCV).
1) Spot Bid/Ask kotirovkalari har 2.5 soniyada interbank/broker oqimidan yangilanadi:
   - XAUUSD, EURUSD, GBPUSD: Swissquote Live Forex/Bullion BBO feed (haqiqiy MT5/Exness Spot narxi —
     COMEX GC=F fyuchersining +$33 premium xatosini butunlay yo'qotadi!)
   - US30 (^DJI), NAS100 (^NDX): Real-vaqt Spot Indeks kotirovkalari
2) OHLCV shamchalar tarixi olinganda oxirgi shamcha va barcha ko'rsatkichlar joriy Spot narxga
   avtomatik sinxronlashtiriladi (basis-adjusted spot candles).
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
        "swissquote_pair": "XAU/USD",
        "digits": 2,
        "pip_size": 0.10,
        "contract_size": 100.0,  # 1 lot = 100 oz ($1 harakat = $100)
        "base_price": 3742.50,
        "volatility": 0.0020,
        "spread": 0.25,
    },
    "EURUSD": {
        "symbol": "EURUSD",
        "name": "Euro / US Dollar",
        "category": "Forex",
        "yahoo_ticker": "EURUSD=X",
        "swissquote_pair": "EUR/USD",
        "digits": 5,
        "pip_size": 0.0001,
        "contract_size": 100000.0,
        "base_price": 1.08120,
        "volatility": 0.0008,
        "spread": 0.00012,
    },
    "GBPUSD": {
        "symbol": "GBPUSD",
        "name": "Pound / US Dollar",
        "category": "Forex",
        "yahoo_ticker": "GBPUSD=X",
        "swissquote_pair": "GBP/USD",
        "digits": 5,
        "pip_size": 0.0001,
        "contract_size": 100000.0,
        "base_price": 1.29675,
        "volatility": 0.0009,
        "spread": 0.00015,
    },
    "US30": {
        "symbol": "US30",
        "name": "Dow Jones 30 Spot",
        "category": "Indeks",
        "yahoo_ticker": "%5EDJI",  # ^DJI Spot Index (YM=F emas!)
        "swissquote_pair": None,
        "digits": 1,
        "pip_size": 1.0,
        "contract_size": 1.0,
        "base_price": 51115.0,
        "volatility": 0.0018,
        "spread": 2.2,
    },
    "NAS100": {
        "symbol": "NAS100",
        "name": "Nasdaq 100 Spot",
        "category": "Indeks",
        "yahoo_ticker": "%5ENDX",  # ^NDX Spot Index (NQ=F emas!)
        "swissquote_pair": None,
        "digits": 1,
        "pip_size": 1.0,
        "contract_size": 1.0,
        "base_price": 27645.0,
        "volatility": 0.0022,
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
        step = 900
        for sym, meta in INSTRUMENTS.items():
            price = meta["base_price"]
            digits = meta["digits"]
            vol = meta["volatility"]
            candles: list[dict[str, Any]] = []
            wave_phase = self._rng.uniform(0, math.pi * 2)
            for i in range(140):
                ts = now - (140 - i) * step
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
            "spread": round(ask - bid, digits),
            "change_pct": round(change_pct, 2),
            "high_24h": round(max(c["high"] for c in candles[-32:]), digits),
            "low_24h": round(min(c["low"] for c in candles[-32:]), digits),
            "source": source,
            "updated_at": int(time.time()),
        }

    async def refresh_realtime_spot_quotes(self) -> dict[str, dict[str, Any]]:
        """
        Har 2.5 soniyada HAQIQIY real-vaqt MT5 Spot Bid/Ask kotirovkalarini tortib keladi:
        - Swissquote Live BBO (XAU/USD, EUR/USD, GBP/USD) -> Exness/MT5 Spot bilan bir xil!
        - Yahoo Spot Index (^DJI, ^NDX) -> US30 va NAS100 real-vaqt narxi!
        """
        now = int(time.time())
        async with httpx.AsyncClient(
            timeout=3.5,
            headers={"User-Agent": "Mozilla/5.0 (compatible; MT5AIAgent/2.0)"},
        ) as client:
            # 1. XAUUSD, EURUSD, GBPUSD — Swissquote Live Interbank Spot BBO
            for sym, meta in INSTRUMENTS.items():
                sq_pair = meta.get("swissquote_pair")
                if not sq_pair:
                    continue
                try:
                    r = await client.get(
                        f"https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/{sq_pair}"
                    )
                    if r.status_code == 200:
                        arr = r.json()
                        prices = (arr[0].get("spreadProfilePrices") or []) if arr else []
                        # Eng tor spreadli institucional profilni olamiz (prime / elite / standard)
                        best = prices[-1] if prices else None
                        if best and "bid" in best and "ask" in best:
                            digits = meta["digits"]
                            bid = round(float(best["bid"]), digits)
                            ask = round(float(best["ask"]), digits)
                            mid = round((bid + ask) / 2.0, digits)
                            prev = self._live_ticks.get(sym, {})
                            high_24 = max(float(prev.get("high_24h", mid)), mid)
                            low_24 = min(float(prev.get("low_24h", mid)), mid)
                            self._live_ticks[sym] = {
                                "symbol": sym,
                                "name": meta["name"],
                                "category": meta["category"],
                                "digits": digits,
                                "bid": bid,
                                "ask": ask,
                                "mid": mid,
                                "spread": round(ask - bid, digits),
                                "change_pct": prev.get("change_pct", 0.0),
                                "high_24h": round(high_24, digits),
                                "low_24h": round(low_24, digits),
                                "source": "live_spot",
                                "updated_at": now,
                            }
                            # Keshdagi oxirgi shamchani ham joriy jonli spot narxiga yangilab qo'yamiz
                            self._sync_cached_last_candle(sym, mid)
                except Exception:
                    pass

            # 2. US30 (^DJI) va NAS100 (^NDX) — Real-vaqt Spot Indeks
            for sym in ("US30", "NAS100"):
                meta = INSTRUMENTS[sym]
                try:
                    r = await client.get(
                        f"https://query1.finance.yahoo.com/v8/finance/chart/{meta['yahoo_ticker']}?interval=5m&range=1d"
                    )
                    if r.status_code == 200:
                        res = (r.json().get("chart", {}).get("result") or [None])[0]
                        if res and res.get("meta", {}).get("regularMarketPrice"):
                            rm_meta = res["meta"]
                            digits = meta["digits"]
                            mid = round(float(rm_meta["regularMarketPrice"]), digits)
                            prev_close = float(rm_meta.get("chartPreviousClose") or mid)
                            chg = ((mid - prev_close) / prev_close * 100.0) if prev_close else 0.0
                            spread = meta["spread"]
                            bid = round(mid - spread / 2.0, digits)
                            ask = round(mid + spread / 2.0, digits)
                            self._live_ticks[sym] = {
                                "symbol": sym,
                                "name": meta["name"],
                                "category": meta["category"],
                                "digits": digits,
                                "bid": bid,
                                "ask": ask,
                                "mid": mid,
                                "spread": spread,
                                "change_pct": round(chg, 2),
                                "high_24h": round(float(rm_meta.get("regularMarketDayHigh") or mid), digits),
                                "low_24h": round(float(rm_meta.get("regularMarketDayLow") or mid), digits),
                                "source": "live_spot",
                                "updated_at": now,
                            }
                            self._sync_cached_last_candle(sym, mid)
                except Exception:
                    pass

        return self._live_ticks

    def _sync_cached_last_candle(self, symbol: str, spot_mid: float) -> None:
        digits = INSTRUMENTS[symbol]["digits"]
        for key, (ts, candles, src) in list(self._candles_cache.items()):
            if key.startswith(f"{symbol}:") and candles:
                last = candles[-1]
                last["close"] = round(spot_mid, digits)
                last["high"] = round(max(last["high"], spot_mid), digits)
                last["low"] = round(min(last["low"], spot_mid), digits)

    async def fetch_candles(
        self, symbol: str, timeframe: str = "M15", limit: int = 100
    ) -> tuple[list[dict[str, Any]], str]:
        symbol = symbol.upper()
        if symbol not in INSTRUMENTS:
            raise ValueError(f"Noma'lum instrument: {symbol}")

        # Avval joriy Spot narx yangilanganiga ishonch hosil qilamiz
        cur_tick = self._live_ticks.get(symbol)
        if not cur_tick or cur_tick.get("source") != "live_spot" or (time.time() - cur_tick.get("updated_at", 0) > 5):
            await self.refresh_realtime_spot_quotes()
            cur_tick = self._live_ticks.get(symbol)

        tf = timeframe.upper() if timeframe.upper() in TIMEFRAME_MAP else "M15"
        cache_key = f"{symbol}:{tf}"
        now = time.time()

        cached = self._candles_cache.get(cache_key)
        if cached and (now - cached[0] < 12):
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
                headers={"User-Agent": "Mozilla/5.0 (compatible; MT5AIAgent/2.0)"},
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
                                    "open": float(o),
                                    "high": float(h),
                                    "low": float(l),
                                    "close": float(c),
                                    "volume": int(v),
                                }
                            )

                        if len(parsed) >= 35:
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

                            # MUHIM: Agar GC=F (fyuchers) va XAU/USD (haqiqiy Spot) orasida premiya farqi bo'lsa
                            # barcha shamchalarni aynan MT5/Exness Spot narxiga tekislaymiz!
                            live_spot_mid = (
                                cur_tick["mid"]
                                if (cur_tick and cur_tick.get("source") == "live_spot")
                                else None
                            )
                            basis_shift = (live_spot_mid - parsed[-1]["close"]) if live_spot_mid else 0.0

                            adjusted: list[dict[str, Any]] = []
                            for c in parsed:
                                adjusted.append(
                                    {
                                        "time": c["time"],
                                        "open": round(c["open"] + basis_shift, digits),
                                        "high": round(c["high"] + basis_shift, digits),
                                        "low": round(c["low"] + basis_shift, digits),
                                        "close": round(c["close"] + basis_shift, digits),
                                        "volume": c["volume"],
                                    }
                                )

                            if live_spot_mid is not None:
                                adjusted[-1]["close"] = round(live_spot_mid, digits)
                                adjusted[-1]["high"] = round(max(adjusted[-1]["high"], live_spot_mid), digits)
                                adjusted[-1]["low"] = round(min(adjusted[-1]["low"], live_spot_mid), digits)

                            # 24 soatlik % o'zgarishni Spot shamchadan yangilaymiz
                            if symbol in self._live_ticks and len(adjusted) > 24:
                                p24 = adjusted[-24]["close"]
                                cur_c = adjusted[-1]["close"]
                                self._live_ticks[symbol]["change_pct"] = round(
                                    ((cur_c - p24) / p24) * 100.0, 2
                                )
                                self._live_ticks[symbol]["high_24h"] = round(
                                    max(x["high"] for x in adjusted[-32:]), digits
                                )
                                self._live_ticks[symbol]["low_24h"] = round(
                                    min(x["low"] for x in adjusted[-32:]), digits
                                )

                            self._candles_cache[cache_key] = (now, adjusted, "live_spot")
                            self._sim_series[symbol] = adjusted[-140:]
                            if not live_spot_mid:
                                self._update_tick_from_candles(symbol, adjusted, source="live_market")
                            return adjusted[-limit:], "live_spot"
        except Exception:
            pass

        sim = self._sim_series[symbol]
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
