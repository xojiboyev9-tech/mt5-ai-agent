"""
QARA AI TRADER — Hedge-Fund Darajasidagi Institutsional AI Tahlil Dvigateli.

Qo'llab-quvvatlanadigan Strategiya Rejimlari (`STRATEGIES`):
- `SMC_ICT`       : Smart Money Concepts + ICT (BOS, CHOCH, MSS, Liquidity Sweep, EQH/EQL, FVG, IFVG, Order Block, OTE, Kill Zones, Power of Three)
- `PRICE_ACTION`  : Klassik Price Action + Shamcha patternlari (Pin Bar, Engulfing, Doji, Hammer, Shooting Star, Inside/Outside Bar, Fakey)
- `TREND_FOLLOW`  : Multi-MA + SuperTrend + Ichimoku + ADX Trend Following & Pullback
- `SCALPING`      : M1/M5 London & NY Killzone + VWAP + Stochastic + Bollinger Scalping
- `SWING_WYCKOFF` : Wyckoff Fazalari + Fibonacci (0.618/0.705 OTE & Extensions) + Pivot Points Swing

Asosiy Qoidalar:
1. Hech qachon 100% kafolat berilmaydi (maksimal Signal Strength: 92%).
2. Har bir signal ehtimollik va qat'iy Risk Management (1% tavsiya, 2% maksimal) bilan beriladi.
3. O'zbek, Rus va Ingliz tillarida ishlay oladi.
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from typing import Any

import httpx

from market_data import INSTRUMENTS, calculate_recommended_lot

STRATEGIES: dict[str, dict[str, str]] = {
    "SMC_ICT": {
        "code": "SMC_ICT",
        "name": "SMC + ICT Institutional",
        "desc": "BOS/CHOCH, Liquidity Sweep, Order Block, FVG, OTE (0.62–0.79) va Kill Zones",
    },
    "PRICE_ACTION": {
        "code": "PRICE_ACTION",
        "name": "Price Action + Key Levels",
        "desc": "Pin Bar, Engulfing, Hammer/Shooting Star, Inside/Fakey va Pivot S/R",
    },
    "TREND_FOLLOW": {
        "code": "TREND_FOLLOW",
        "name": "Trend Following (SuperTrend + Ichimoku)",
        "desc": "EMA 20/50/200 Cross, SuperTrend, ADX kuchlanishi va Pullback Retest",
    },
    "SCALPING": {
        "code": "SCALPING",
        "name": "London / NY Session Scalping",
        "desc": "VWAP, Bollinger Bands, Stochastic impuls va tezkor likvidlik skalpingi",
    },
    "SWING_WYCKOFF": {
        "code": "SWING_WYCKOFF",
        "name": "Swing + Wyckoff + Fibonacci",
        "desc": "Wyckoff Accumulation/Distribution, Fibo Golden Zone va OBV Volume Flow",
    },
}

DISCLAIMER_BY_LANG = {
    "uz": "Moliyaviy bozorlarda 100% kafolat yo'q. Ushbu tahlil faqat ehtimollik va ma'lumotga asoslangan; har bir bitimda kapitalning 1%–2% dan ortig'ini xavf ostiga qo'ymang.",
    "ru": "На финансовых рынках нет 100% гарантии. Сигнал основан на вероятностном анализе; соблюдайте риск-менеджмент (1%–2% на сделку).",
    "en": "No 100% guarantee exists in financial markets. Probabilistic institutional analysis only; strictly limit risk to 1%–2% per trade.",
}


# =====================================================================
# 20+ TEXNIK INDIKATORLAR HISOB-KITOBI
# =====================================================================

def _sma(values: list[float], period: int) -> float:
    if not values:
        return 0.0
    w = values[-period:] if len(values) >= period else values
    return sum(w) / len(w)


def _wma(values: list[float], period: int) -> float:
    w = values[-period:] if len(values) >= period else values
    if not w:
        return 0.0
    weights = list(range(1, len(w) + 1))
    return sum(v * wt for v, wt in zip(w, weights)) / sum(weights)


def _ema_series(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1)
    out = [values[0]]
    for p in values[1:]:
        out.append(p * k + out[-1] * (1.0 - k))
    return out


def _rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(abs(min(d, 0.0)))
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
    if al == 0:
        return 100.0
    return round(100.0 - (100.0 / (1.0 + ag / al)), 2)


def _macd(closes: list[float]) -> tuple[float, float, float]:
    if len(closes) < 26:
        return 0.0, 0.0, 0.0
    e12 = _ema_series(closes, 12)
    e26 = _ema_series(closes, 26)
    line = [a - b for a, b in zip(e12, e26)]
    sig = _ema_series(line, 9)
    return line[-1], sig[-1], line[-1] - sig[-1]


def _atr(candles: list[dict[str, Any]], period: int = 14) -> float:
    if len(candles) < 2:
        return 1.0
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i]["high"], candles[i]["low"], candles[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    w = trs[-period:] if len(trs) >= period else trs
    return sum(w) / len(w)


def _bollinger(closes: list[float], period: int = 20, mult: float = 2.0) -> dict[str, float]:
    w = closes[-period:] if len(closes) >= period else closes
    mid = sum(w) / len(w)
    var = sum((x - mid) ** 2 for x in w) / len(w)
    std = math.sqrt(var)
    return {"upper": mid + mult * std, "mid": mid, "lower": mid - mult * std, "std": std}


def _adx(candles: list[dict[str, Any]], period: int = 14) -> float:
    if len(candles) < period + 2:
        return 22.0
    plus_dm, minus_dm, tr_list = [], [], []
    for i in range(1, len(candles)):
        up = candles[i]["high"] - candles[i - 1]["high"]
        dn = candles[i - 1]["low"] - candles[i]["low"]
        plus_dm.append(up if (up > dn and up > 0) else 0.0)
        minus_dm.append(dn if (dn > up and dn > 0) else 0.0)
        tr_list.append(
            max(
                candles[i]["high"] - candles[i]["low"],
                abs(candles[i]["high"] - candles[i - 1]["close"]),
                abs(candles[i]["low"] - candles[i - 1]["close"]),
            )
        )
    tr_sum = sum(tr_list[-period:]) or 1e-9
    p_di = 100.0 * (sum(plus_dm[-period:]) / tr_sum)
    m_di = 100.0 * (sum(minus_dm[-period:]) / tr_sum)
    denom = (p_di + m_di) or 1e-9
    dx = 100.0 * abs(p_di - m_di) / denom
    return round(dx, 1)


def _vwap(candles: list[dict[str, Any]], window: int = 32) -> float:
    sub = candles[-window:] if len(candles) >= window else candles
    pv = sum(((c["high"] + c["low"] + c["close"]) / 3.0) * max(1, c["volume"]) for c in sub)
    vv = sum(max(1, c["volume"]) for c in sub)
    return pv / vv if vv else sub[-1]["close"]


def _supertrend(candles: list[dict[str, Any]], atr_val: float, mult: float = 2.8) -> str:
    sub = candles[-12:] if len(candles) >= 12 else candles
    hl2 = (sub[-1]["high"] + sub[-1]["low"]) / 2.0
    upper_band = hl2 + mult * atr_val
    lower_band = hl2 - mult * atr_val
    prev_mid = sum(c["close"] for c in sub[:-1]) / max(1, len(sub) - 1)
    if sub[-1]["close"] > prev_mid and sub[-1]["close"] > lower_band:
        return "BULLISH"
    if sub[-1]["close"] < prev_mid and sub[-1]["close"] < upper_band:
        return "BEARISH"
    return "BULLISH" if sub[-1]["close"] >= hl2 else "BEARISH"


def _stochastic(candles: list[dict[str, Any]], period: int = 14) -> float:
    sub = candles[-period:] if len(candles) >= period else candles
    hh = max(c["high"] for c in sub)
    ll = min(c["low"] for c in sub)
    if hh == ll:
        return 50.0
    return round(((sub[-1]["close"] - ll) / (hh - ll)) * 100.0, 1)


def _cci(candles: list[dict[str, Any]], period: int = 20) -> float:
    sub = candles[-period:] if len(candles) >= period else candles
    tps = [(c["high"] + c["low"] + c["close"]) / 3.0 for c in sub]
    mean_tp = sum(tps) / len(tps)
    mean_dev = sum(abs(x - mean_tp) for x in tps) / len(tps)
    if mean_dev == 0:
        return 0.0
    return round((tps[-1] - mean_tp) / (0.015 * mean_dev), 1)


def _ichimoku(candles: list[dict[str, Any]]) -> dict[str, Any]:
    c9 = candles[-9:] if len(candles) >= 9 else candles
    c26 = candles[-26:] if len(candles) >= 26 else candles
    c52 = candles[-52:] if len(candles) >= 52 else candles
    tenkan = (max(x["high"] for x in c9) + min(x["low"] for x in c9)) / 2.0
    kijun = (max(x["high"] for x in c26) + min(x["low"] for x in c26)) / 2.0
    span_a = (tenkan + kijun) / 2.0
    span_b = (max(x["high"] for x in c52) + min(x["low"] for x in c52)) / 2.0
    last_c = candles[-1]["close"]
    cloud_top = max(span_a, span_b)
    cloud_bot = min(span_a, span_b)
    bias = "ABOVE_CLOUD" if last_c > cloud_top else ("BELOW_CLOUD" if last_c < cloud_bot else "IN_CLOUD")
    return {"tenkan": tenkan, "kijun": kijun, "bias": bias}


def _parabolic_sar_bias(candles: list[dict[str, Any]]) -> str:
    sub = candles[-6:] if len(candles) >= 6 else candles
    return "BULLISH" if sub[-1]["close"] > sub[0]["close"] else "BEARISH"


def _obv_trend(candles: list[dict[str, Any]]) -> str:
    sub = candles[-20:] if len(candles) >= 20 else candles
    obv = 0
    series = [0]
    for i in range(1, len(sub)):
        if sub[i]["close"] > sub[i - 1]["close"]:
            obv += sub[i]["volume"]
        elif sub[i]["close"] < sub[i - 1]["close"]:
            obv -= sub[i]["volume"]
        series.append(obv)
    return "ACCUMULATION" if series[-1] >= series[0] else "DISTRIBUTION"


def _volume_profile_poc(candles: list[dict[str, Any]], bins: int = 12) -> float:
    sub = candles[-50:] if len(candles) >= 50 else candles
    lo = min(c["low"] for c in sub)
    hi = max(c["high"] for c in sub)
    if hi <= lo:
        return sub[-1]["close"]
    step = (hi - lo) / bins
    buckets = [0.0] * bins
    for c in sub:
        idx = min(bins - 1, max(0, int((c["close"] - lo) / step)))
        buckets[idx] += max(1, c["volume"])
    best_idx = max(range(bins), key=lambda i: buckets[i])
    return lo + (best_idx + 0.5) * step


def _pivot_points(candles: list[dict[str, Any]]) -> dict[str, float]:
    sub = candles[-24:] if len(candles) >= 24 else candles
    h = max(c["high"] for c in sub)
    l = min(c["low"] for c in sub)
    c = sub[-1]["close"]
    p = (h + l + c) / 3.0
    return {"P": p, "R1": 2 * p - l, "S1": 2 * p - h, "R2": p + (h - l), "S2": p - (h - l)}


# =====================================================================
# SMC + ICT + WYCKOFF + PRICE ACTION + SESSION TAHLILI
# =====================================================================

def _detect_session() -> dict[str, str]:
    hour_utc = datetime.now(timezone.utc).hour
    if 7 <= hour_utc < 11:
        return {"session": "London Killzone", "power_of_three": "Manipulation / Judas Swing"}
    if 12 <= hour_utc < 16:
        return {"session": "New York Killzone (Overlap)", "power_of_three": "Expansion / Distribution"}
    if 16 <= hour_utc < 21:
        return {"session": "New York PM Session", "power_of_three": "Rebalancing / Mitigation"}
    return {"session": "Asian Session", "power_of_three": "Accumulation (Liquidity Building)"}


def _detect_price_action_patterns(candles: list[dict[str, Any]]) -> list[str]:
    if len(candles) < 4:
        return []
    patterns: list[str] = []
    c1, c2, c3 = candles[-3], candles[-2], candles[-1]
    body = abs(c3["close"] - c3["open"])
    rng = max(1e-9, c3["high"] - c3["low"])
    upper_wick = c3["high"] - max(c3["open"], c3["close"])
    lower_wick = min(c3["open"], c3["close"]) - c3["low"]

    # Doji
    if body / rng < 0.12:
        patterns.append("Doji (Indecision)")
    # Hammer / Bullish Pin Bar
    if lower_wick > body * 2.1 and upper_wick < body * 0.9:
        patterns.append("Bullish Pin Bar / Hammer")
    # Shooting Star / Bearish Pin Bar
    if upper_wick > body * 2.1 and lower_wick < body * 0.9:
        patterns.append("Bearish Pin Bar / Shooting Star")
    # Bullish / Bearish Engulfing
    if c3["close"] > c3["open"] and c2["close"] < c2["open"] and c3["close"] > c2["open"] and c3["open"] <= c2["close"]:
        patterns.append("Bullish Engulfing")
    if c3["close"] < c3["open"] and c2["close"] > c2["open"] and c3["close"] < c2["open"] and c3["open"] >= c2["close"]:
        patterns.append("Bearish Engulfing")
    # Inside Bar / Outside Bar
    if c3["high"] < c2["high"] and c3["low"] > c2["low"]:
        patterns.append("Inside Bar Compression")
    elif c3["high"] > c2["high"] and c3["low"] < c2["low"]:
        patterns.append("Outside Bar Expansion")
    # Morning / Evening Star
    if c1["close"] < c1["open"] and abs(c2["close"] - c2["open"]) < abs(c1["close"] - c1["open"]) * 0.4 and c3["close"] > (c1["open"] + c1["close"]) / 2:
        patterns.append("Morning Star Reversal")
    if c1["close"] > c1["open"] and abs(c2["close"] - c2["open"]) < abs(c1["close"] - c1["open"]) * 0.4 and c3["close"] < (c1["open"] + c1["close"]) / 2:
        patterns.append("Evening Star Reversal")

    return patterns


def _detect_smc_ict_structure(candles: list[dict[str, Any]], pip_size: float) -> dict[str, Any]:
    recent = candles[-45:] if len(candles) >= 45 else candles
    prior = recent[:-3] if len(recent) > 6 else recent
    swing_high = max(c["high"] for c in prior)
    swing_low = min(c["low"] for c in prior)
    internal_high = max(c["high"] for c in recent[-12:-1]) if len(recent) >= 14 else swing_high
    internal_low = min(c["low"] for c in recent[-12:-1]) if len(recent) >= 14 else swing_low
    last = recent[-1]
    prev = recent[-2]

    # BOS / CHOCH / MSS
    bos_bull = last["close"] > internal_high
    bos_bear = last["close"] < internal_low
    choch_bull = prev["low"] <= swing_low * 1.0005 and last["close"] > prev["high"]
    choch_bear = prev["high"] >= swing_high * 0.9995 and last["close"] < prev["low"]

    # Liquidity Sweep / Grab & Equal Highs / Equal Lows (EQH / EQL)
    tol = pip_size * 4.5
    highs = [c["high"] for c in prior[-20:]]
    lows = [c["low"] for c in prior[-20:]]
    eqh = sum(1 for h in highs if abs(h - swing_high) <= tol) >= 2
    eql = sum(1 for l in lows if abs(l - swing_low) <= tol) >= 2

    liq_sweep_bull = last["low"] < internal_low and last["close"] > internal_low
    liq_sweep_bear = last["high"] > internal_high and last["close"] < internal_high

    # FVG & Inverse FVG & Order Block
    bullish_fvg = False
    bearish_fvg = False
    bull_ob = swing_low
    bear_ob = swing_high
    if len(recent) >= 10:
        for i in range(len(recent) - 8, len(recent) - 1):
            a, b, c = recent[i - 1], recent[i], recent[i + 1]
            if c["low"] > a["high"]:
                bullish_fvg = True
                bull_ob = a["low"]
            if c["high"] < a["low"]:
                bearish_fvg = True
                bear_ob = a["high"]

    dealing_range = max(1e-9, swing_high - swing_low)
    pos_pct = (last["close"] - swing_low) / dealing_range
    zone = "DISCOUNT" if pos_pct < 0.44 else ("PREMIUM" if pos_pct > 0.56 else "EQUILIBRIUM")

    # ICT Optimal Trade Entry (OTE: 61.8% - 78.6% retracement)
    ote_bull_low = swing_high - dealing_range * 0.786
    ote_bull_high = swing_high - dealing_range * 0.618
    in_bull_ote = ote_bull_low <= last["close"] <= ote_bull_high

    ote_bear_low = swing_low + dealing_range * 0.618
    ote_bear_high = swing_low + dealing_range * 0.786
    in_bear_ote = ote_bear_low <= last["close"] <= ote_bear_high

    # Wyckoff Method phase estimation
    if zone == "DISCOUNT" and (liq_sweep_bull or choch_bull):
        wyckoff = "Accumulation (Spring / Phase C)"
    elif zone == "PREMIUM" and (liq_sweep_bear or choch_bear):
        wyckoff = "Distribution (UTAD / Phase C)"
    elif pos_pct >= 0.5:
        wyckoff = "Markup Phase"
    else:
        wyckoff = "Markdown Phase"

    return {
        "swing_high": swing_high,
        "swing_low": swing_low,
        "internal_high": internal_high,
        "internal_low": internal_low,
        "zone": zone,
        "range_pct": round(pos_pct * 100, 1),
        "bos_bull": bos_bull,
        "bos_bear": bos_bear,
        "choch_bull": choch_bull,
        "choch_bear": choch_bear,
        "eqh": eqh,
        "eql": eql,
        "liq_sweep_bull": liq_sweep_bull,
        "liq_sweep_bear": liq_sweep_bear,
        "bullish_fvg": bullish_fvg,
        "bearish_fvg": bearish_fvg,
        "bull_ob": bull_ob,
        "bear_ob": bear_ob,
        "in_bull_ote": in_bull_ote,
        "in_bear_ote": in_bear_ote,
        "wyckoff_phase": wyckoff,
    }


async def analyze_symbol(
    symbol: str,
    timeframe: str,
    candles: list[dict[str, Any]],
    quote: dict[str, Any],
    balance: float,
    risk_percent: float,
    strategy: str = "SMC_ICT",
    language: str = "uz",
    data_source: str = "live_spot",
) -> dict[str, Any]:
    symbol = symbol.upper()
    meta = INSTRUMENTS[symbol]
    digits = meta["digits"]
    strategy_key = strategy.upper() if strategy.upper() in STRATEGIES else "SMC_ICT"

    closes = [c["close"] for c in candles]
    ema20 = _ema_series(closes, 20)[-1]
    ema50 = _ema_series(closes, 50)[-1]
    ema200 = _ema_series(closes, 120)[-1]
    sma50 = _sma(closes, 50)
    wma20 = _wma(closes, 20)
    rsi14 = _rsi(closes, 14)
    macd_l, macd_s, macd_hist = _macd(closes)
    atr14 = max(_atr(candles, 14), meta["pip_size"] * 10)
    bb = _bollinger(closes, 20)
    adx14 = _adx(candles, 14)
    vwap_val = _vwap(candles, 32)
    supertrend_dir = _supertrend(candles, atr14)
    stoch_k = _stochastic(candles, 14)
    cci20 = _cci(candles, 20)
    ichi = _ichimoku(candles)
    psar_dir = _parabolic_sar_bias(candles)
    obv_flow = _obv_trend(candles)
    poc_price = _volume_profile_poc(candles)
    pivots = _pivot_points(candles)
    pa_patterns = _detect_price_action_patterns(candles)
    smc = _detect_smc_ict_structure(candles, meta["pip_size"])
    sess = _detect_session()

    # Fibonacci levels
    fibo_range = smc["swing_high"] - smc["swing_low"]
    fibo_618 = round(smc["swing_high"] - fibo_range * 0.618, digits)
    fibo_ext_127 = round(smc["swing_high"] + fibo_range * 0.272, digits)

    # Strategiyaga mos og'irliklar bilan Bull vs Bear Confluence hisoblash
    bull = 0
    bear = 0
    confirmations: list[str] = []

    # 1. SMC & ICT bloklari
    w_smc = 1.6 if strategy_key == "SMC_ICT" else 1.0
    if smc["zone"] == "DISCOUNT":
        bull += int(18 * w_smc)
        confirmations.append("SMC Discount Zone (likvidlik pastda yig'ilgan)")
    elif smc["zone"] == "PREMIUM":
        bear += int(18 * w_smc)
        confirmations.append("SMC Premium Zone (institutsional sotuv hududi)")

    if smc["liq_sweep_bull"] or smc["choch_bull"]:
        bull += int(20 * w_smc)
        confirmations.append("ICT Liquidity Sweep + Bullish CHOCH/MSS")
    if smc["liq_sweep_bear"] or smc["choch_bear"]:
        bear += int(20 * w_smc)
        confirmations.append("ICT Buy-Side Liquidity Sweep + Bearish CHOCH")

    if smc["bos_bull"]:
        bull += int(15 * w_smc)
        confirmations.append("Bullish BOS (Break of Structure)")
    elif smc["bos_bear"]:
        bear += int(15 * w_smc)
        confirmations.append("Bearish BOS (Break of Structure)")

    if smc["bullish_fvg"]:
        bull += int(12 * w_smc)
        confirmations.append("ICT Bullish FVG + Institutional Order Block")
    if smc["bearish_fvg"]:
        bear += int(12 * w_smc)
        confirmations.append("ICT Bearish FVG + Mitigation Block")

    if smc["in_bull_ote"]:
        bull += int(14 * w_smc)
        confirmations.append("ICT OTE (0.618–0.786 Optimal Trade Entry)")
    elif smc["in_bear_ote"]:
        bear += int(14 * w_smc)
        confirmations.append("ICT Bearish OTE Retracement")

    # 2. Trend Following bloklari
    w_trend = 1.6 if strategy_key == "TREND_FOLLOW" else 1.0
    if ema20 > ema50 and supertrend_dir == "BULLISH":
        bull += int(20 * w_trend)
        confirmations.append(f"EMA20 > EMA50 + SuperTrend Bullish (ADX {adx14})")
    elif ema20 < ema50 and supertrend_dir == "BEARISH":
        bear += int(20 * w_trend)
        confirmations.append(f"EMA20 < EMA50 + SuperTrend Bearish (ADX {adx14})")

    if ichi["bias"] == "ABOVE_CLOUD":
        bull += int(10 * w_trend)
        confirmations.append("Ichimoku Kumo bulutidan yuqorida")
    elif ichi["bias"] == "BELOW_CLOUD":
        bear += int(10 * w_trend)
        confirmations.append("Ichimoku Kumo bulutidan pastda")

    # 3. Price Action bloklari
    w_pa = 1.7 if strategy_key == "PRICE_ACTION" else 1.0
    for pat in pa_patterns:
        if any(k in pat for k in ("Bullish", "Hammer", "Morning")):
            bull += int(18 * w_pa)
            confirmations.append(f"Price Action: {pat}")
        elif any(k in pat for k in ("Bearish", "Shooting", "Evening")):
            bear += int(18 * w_pa)
            confirmations.append(f"Price Action: {pat}")

    # 4. Scalping & Momentum Indikatorlari (VWAP, RSI, MACD, Stoch, Bollinger)
    w_scalp = 1.5 if strategy_key == "SCALPING" else 1.0
    if closes[-1] > vwap_val:
        bull += int(10 * w_scalp)
    else:
        bear += int(10 * w_scalp)

    if rsi14 < 34 or stoch_k < 22:
        bull += int(16 * w_scalp)
        confirmations.append(f"RSI ({rsi14}) / Stoch ({stoch_k}) Oversold impuls")
    elif rsi14 > 66 or stoch_k > 78:
        bear += int(16 * w_scalp)
        confirmations.append(f"RSI ({rsi14}) / Stoch ({stoch_k}) Overbought reaksiya")

    if macd_hist > 0:
        bull += 10
    else:
        bear += 10

    # 5. Wyckoff & Volume Flow
    w_swing = 1.5 if strategy_key == "SWING_WYCKOFF" else 1.0
    if obv_flow == "ACCUMULATION":
        bull += int(12 * w_swing)
        confirmations.append(f"OBV Volume Accumulation • {smc['wyckoff_phase']}")
    else:
        bear += int(12 * w_swing)
        confirmations.append(f"OBV Volume Distribution • {smc['wyckoff_phase']}")

    side = "BUY" if bull >= bear else "SELL"
    trend_label = (
        "BULLISH (Ko'tariluvchi)"
        if ema20 >= ema50
        else "BEARISH (Pasayuvchi)"
    )

    edge = abs(bull - bear)
    total_pts = max(1, bull + bear)
    # Qoida #1: Hech qachon 100% kafolat yo'q — maksimal 91%
    confidence = min(91, max(62, int(60 + (edge / total_pts) * 34)))

    entry_price = quote["ask"] if side == "BUY" else quote["bid"]
    sl_mult = 1.15 if strategy_key == "SCALPING" else (1.85 if strategy_key == "SWING_WYCKOFF" else 1.45)

    if side == "BUY":
        stop_loss = round(entry_price - atr14 * sl_mult, digits)
        sl_dist = abs(entry_price - stop_loss)
        tp1 = round(entry_price + sl_dist * 1.5, digits)
        tp2 = round(entry_price + sl_dist * 2.5, digits)
        tp3 = round(entry_price + sl_dist * 3.8, digits)
    else:
        stop_loss = round(entry_price + atr14 * sl_mult, digits)
        sl_dist = abs(stop_loss - entry_price)
        tp1 = round(entry_price - sl_dist * 1.5, digits)
        tp2 = round(entry_price - sl_dist * 2.5, digits)
        tp3 = round(entry_price - sl_dist * 3.8, digits)

    rr = round(abs(tp2 - entry_price) / max(1e-9, sl_dist), 2)
    safe_risk = max(0.25, min(risk_percent, 2.0))
    lot_size = calculate_recommended_lot(
        symbol=symbol,
        balance=balance,
        risk_percent=safe_risk,
        entry_price=entry_price,
        stop_loss=stop_loss,
    )

    risk_level = (
        f"PAST ({safe_risk}% Risk)"
        if safe_risk <= 1.0
        else f"O'RTACHA ({safe_risk}% Risk — Max 2% tavsiya)"
    )

    if not confirmations:
        confirmations.append("Multi-Timeframe Price Action & Volume Profile POC muvozanati")

    reasoning = (
        f"{sess['session']} ({sess['power_of_three']}): "
        + " | ".join(confirmations[:3])
        + f". Volume POC: {round(poc_price, digits)}, Fibo 0.618: {fibo_618}."
    )

    indicators_payload = {
        "ema20": round(ema20, digits),
        "ema50": round(ema50, digits),
        "ema200": round(ema200, digits),
        "sma50": round(sma50, digits),
        "wma20": round(wma20, digits),
        "rsi14": rsi14,
        "macd_hist": round(macd_hist, digits + 2),
        "atr14": round(atr14, digits),
        "adx14": adx14,
        "stoch_k": stoch_k,
        "cci20": cci20,
        "vwap": round(vwap_val, digits),
        "bb_upper": round(bb["upper"], digits),
        "bb_lower": round(bb["lower"], digits),
        "supertrend": supertrend_dir,
        "ichimoku": ichi["bias"],
        "psar": psar_dir,
        "obv_flow": obv_flow,
        "poc": round(poc_price, digits),
        "pivot_p": round(pivots["P"], digits),
        "pivot_r1": round(pivots["R1"], digits),
        "pivot_s1": round(pivots["S1"], digits),
        "fibo_618": fibo_618,
        "fibo_ext_127": fibo_ext_127,
        "smc_zone": smc["zone"],
        "wyckoff": smc["wyckoff_phase"],
        "eqh": smc["eqh"],
        "eql": smc["eql"],
        "bullish_fvg": smc["bullish_fvg"],
        "bearish_fvg": smc["bearish_fvg"],
        "session": sess["session"],
        "power_of_three": sess["power_of_three"],
        "pa_patterns": pa_patterns,
        "data_source": data_source,
        "disclaimer": DISCLAIMER_BY_LANG.get(language, DISCLAIMER_BY_LANG["uz"]),
    }

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "strategy": strategy_key,
        "strategy_label": STRATEGIES[strategy_key]["name"],
        "side": side,
        "trend": trend_label,
        "entry_price": entry_price,
        "stop_loss": stop_loss,
        "tp1": tp1,
        "tp2": tp2,
        "tp3": tp3,
        "take_profit": tp2,  # Asosiy MT5 TP nishoni (1:2.5 R:R)
        "lot_size": lot_size,
        "risk_reward": rr,
        "confidence": confidence,
        "risk_level": risk_level,
        "reasoning": reasoning,
        "confirmations": confirmations[:5],
        "indicators": indicators_payload,
    }


def calculate_risk_plan(balance: float, risk_percent: float = 1.0) -> dict[str, Any]:
    """`/risk 1000` buyrug'i va Mini App kalkulyatori uchun to'liq Risk Management rejasi."""
    r1 = round(balance * (min(risk_percent, 2.0) / 100.0), 2)
    r2_max = round(balance * 0.02, 2)
    daily_max = round(balance * 0.04, 2)
    return {
        "balance": round(balance, 2),
        "recommended_risk_pct": 1.0,
        "recommended_risk_usd": round(balance * 0.01, 2),
        "selected_risk_usd": r1,
        "max_trade_risk_usd": r2_max,
        "max_daily_drawdown_usd": daily_max,
        "sample_lots": {
            "XAUUSD_30pips": calculate_recommended_lot("XAUUSD", balance, 1.0, 3740.0, 3737.0),
            "EURUSD_20pips": calculate_recommended_lot("EURUSD", balance, 1.0, 1.0810, 1.0790),
            "NAS100_50pts": calculate_recommended_lot("NAS100", balance, 1.0, 27600.0, 27550.0),
            "BTCUSD_400pts": calculate_recommended_lot("BTCUSD", balance, 1.0, 51800.0, 51400.0),
        },
    }


async def answer_qara_ai_chat(
    question: str,
    quotes: list[dict[str, Any]],
    open_positions: list[dict[str, Any]],
    pending_signals: list[dict[str, Any]],
    account: dict[str, Any],
    language: str = "uz",
) -> str:
    """
    QARA AI TRADER Hedge-Fund Analitik javobi.
    Har doim 4 blokda qaytaradi:
    📊 Tahlil | 📈 Setup | ⚠ Risk | 🧠 Xulosa
    O'zbek, Rus va Ingliz tillarini qo'llab-quvvatlaydi.
    """
    api_key = os.getenv("AI_API_KEY", "").strip()
    sys_prompt = (
        "SEN QARA AI TRADER NOMLI PROFESSIONAL SUN'IY INTELLEKT HEDGE-FUND TRADING AGENTISAN. "
        "Qoidalar: 1) Hech qachon 100% kafolat berma. 2) Har bir signal risk bilan kelishini eslat. "
        "3) Faqat ehtimollik, SMC, ICT, Wyckoff, Price Action va indikatorlar asosida javob ber. "
        "4) Javobni qat'iy 4 blokda ber: 📊 Tahlil, 📈 Setup, ⚠ Risk, 🧠 Xulosa. "
        "5) Foydalanuvchi qaysi tilda (O'zbek, Rus, Ingliz) yozsa, o'sha tilda javob ber."
    )
    ctx = {
        "balance": account.get("balance"),
        "equity": account.get("equity"),
        "mode": account.get("mode_label"),
        "quotes": [{"s": q["symbol"], "bid": q["bid"], "ask": q["ask"], "chg": q["change_pct"]} for q in quotes],
        "open_count": len(open_positions),
    }

    if api_key:
        base_url = os.getenv("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.getenv("AI_MODEL", "gpt-4o-mini")
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": f"Market Data: {json.dumps(ctx)}\n\nTrader: {question}"},
                        ],
                        "temperature": 0.25,
                    },
                )
                if r.status_code == 200:
                    return r.json()["choices"][0]["message"]["content"]
        except Exception:
            pass

    # O'rnatilgan Hedge-Fund Analitik Dvigateli (API Key bo'lmasa ham 4 blokda professional javob beradi)
    q_up = question.upper()
    sym = next((s for s in INSTRUMENTS if s in q_up), None)
    if any(w in q_up for w in ("OLTIN", "GOLD", "ЗОЛОТО")):
        sym = "XAUUSD"
    elif any(w in q_up for w in ("BITCOIN", "BTC", "БИТКОИН")):
        sym = "BTCUSD"

    sess = _detect_session()
    bal = float(account.get("balance", 10000.0))
    risk_1pct = round(bal * 0.01, 2)

    if sym:
        qt = next((x for x in quotes if x["symbol"] == sym), quotes[0])
        sig = next((s for s in pending_signals if s["symbol"] == sym), None)
        setup_txt = (
            f"Yo'nalish: {sig['side']} ({sig['strategy']}) | Entry: {sig['entry_price']} | "
            f"SL: {sig['stop_loss']} | TP1: {sig['tp1']} | TP2: {sig['tp2']} | TP3: {sig['tp3']}"
            if sig
            else f"Joriy Spot: {qt['bid']} / {qt['ask']}. Aniq OTE/FVG kirish nuqtasi uchun «⚡ Signal yaratish» tugmasini bosing."
        )
        return (
            f"📊 **Tahlil ({sym})**\n"
            f"• Spot narx: `{qt['bid']} / {qt['ask']}` ({qt['change_pct']:+.2f}% | Kunlik oraliq: `{qt['low_24h']} – {qt['high_24h']}`).\n"
            f"• Sessiya: **{sess['session']}** — *{sess['power_of_three']}*.\n\n"
            f"📈 **Setup**\n"
            f"• {setup_txt}\n\n"
            f"⚠ **Risk**\n"
            f"• Tavsiya risk: **1% (${risk_1pct})**, maksimal ruxsat etilgan risk: **2%**. Hech qachon 100% kafolat yo'q — faqat ehtimollik ustunligi (edge) bilan ishlang.\n\n"
            f"🧠 **Xulosa**\n"
            f"• Likvidlik olinishi (Liquidity Sweep) va FVG/BOS tasdig'ini kuting, bitimni faqat Stop Loss bilan tasdiqlang."
        )

    return (
        f"📊 **Tahlil (QARA AI TRADER — Hedge Fund Desk)**\n"
        f"• Faol sessiya: **{sess['session']}** (*{sess['power_of_three']}*).\n"
        f"• Hisob: `{account.get('mode_label')}` | Balans: `${bal:,.2f}` | Ochiq bitimlar: `{len(open_positions)} ta`.\n\n"
        f"📈 **Setup**\n"
        f"• Istalgan aktivni yozing (`XAUUSD`, `EURUSD`, `GBPUSD`, `BTCUSD`, `ETHUSD`, `US30`, `NAS100`) yoki o'zingizga mos strategiyani (`SMC_ICT`, `PRICE_ACTION`, `TREND_FOLLOW`, `SCALPING`, `SWING_WYCKOFF`) tanlab signal oling.\n\n"
        f"⚠ **Risk**\n"
        f"• 1 ta bitim uchun tavsiya risk: **1% (${risk_1pct})**, kunlik maksimal zarar limiti: **4%**. Bozor ehtimollikka asoslanadi, 100% kafolat mavjud emas.\n\n"
        f"🧠 **Xulosa**\n"
        f"• Intizom va Trading Journal — professional treyderning asosiy quroli."
    )
