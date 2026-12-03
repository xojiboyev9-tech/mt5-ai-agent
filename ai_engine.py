"""
MT5 AI Trading Agent — AI Tahlilchi Dvigateli (SMC + Price Action + Indikatorlar + ixtiyoriy LLM).
Har bir instrument uchun:
- EMA 20 / EMA 50 trend yo'nalishi
- RSI (14) impuls va overbought/oversold holati
- MACD (12, 26, 9) histogramma tezlanishi
- ATR (14) volatillik asosida dinamik Stop Loss va Take Profit
- Smart Money Concepts (SMC): Fair Value Gap (FVG), Swing Support/Resistance, Break of Structure (BOS)
hisoblab, aniq BUY yoki SELL signalini O'zbek tilidagi izoh bilan generatsiya qiladi.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx

from market_data import INSTRUMENTS, calculate_recommended_lot


def _ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1)
    result = [values[0]]
    for price in values[1:]:
        result.append(price * k + result[-1] * (1.0 - k))
    return result


def _rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(abs(min(delta, 0.0)))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def _atr(candles: list[dict[str, Any]], period: int = 14) -> float:
    if len(candles) < 2:
        return 1.0
    trs: list[float] = []
    for i in range(1, len(candles)):
        h = candles[i]["high"]
        l = candles[i]["low"]
        pc = candles[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    window = trs[-period:] if len(trs) >= period else trs
    return sum(window) / len(window)


def _macd(closes: list[float]) -> tuple[float, float, float]:
    if len(closes) < 26:
        return 0.0, 0.0, 0.0
    ema12 = _ema(closes, 12)
    ema26 = _ema(closes, 26)
    macd_line = [a - b for a, b in zip(ema12, ema26)]
    signal_line = _ema(macd_line, 9)
    hist = macd_line[-1] - signal_line[-1]
    return macd_line[-1], signal_line[-1], hist


def _detect_smc_features(candles: list[dict[str, Any]]) -> dict[str, Any]:
    recent = candles[-30:] if len(candles) >= 30 else candles
    swing_high = max(c["high"] for c in recent[:-2]) if len(recent) > 3 else recent[-1]["high"]
    swing_low = min(c["low"] for c in recent[:-2]) if len(recent) > 3 else recent[-1]["low"]
    last_close = recent[-1]["close"]

    # Fair Value Gap (oxirgi 8 shamchada)
    bullish_fvg = False
    bearish_fvg = False
    if len(recent) >= 8:
        for i in range(len(recent) - 6, len(recent) - 1):
            c1, c3 = recent[i - 1], recent[i + 1]
            if c3["low"] > c1["high"]:
                bullish_fvg = True
            if c3["high"] < c1["low"]:
                bearish_fvg = True

    bos_bull = last_close > swing_high
    bos_bear = last_close < swing_low
    range_pos = (
        (last_close - swing_low) / (swing_high - swing_low)
        if (swing_high - swing_low) > 0
        else 0.5
    )

    return {
        "swing_high": swing_high,
        "swing_low": swing_low,
        "bullish_fvg": bullish_fvg,
        "bearish_fvg": bearish_fvg,
        "bos_bull": bos_bull,
        "bos_bear": bos_bear,
        "zone": "DISCOUNT" if range_pos < 0.42 else ("PREMIUM" if range_pos > 0.58 else "EQUILIBRIUM"),
        "range_pos": round(range_pos * 100, 1),
    }


async def _try_llm_refinement(
    symbol: str,
    timeframe: str,
    quant_summary: dict[str, Any],
) -> dict[str, Any] | None:
    """Agar AI_API_KEY kiritilgan bo'lsa, LLM orqali chuqur izoh va tasdiq oladi."""
    api_key = os.getenv("AI_API_KEY", "").strip()
    if not api_key:
        return None

    base_url = os.getenv("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("AI_MODEL", "gpt-4o-mini")
    prompt = (
        f"Sen professional MT5 institutsional AI treyding tahlilchisan. "
        f"Instrument: {symbol} ({timeframe}). Texnik ko'rsatkichlar: {json.dumps(quant_summary)}. "
        f"Faqat JSON qaytar: {{\"side\": \"BUY\" yoki \"SELL\", \"confidence\": 65-95, "
        f"\"reasoning\": \"O'zbek tilida 2-3 gaplik aniq SMC va indikator asosidagi sabab\"}}"
    )
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"},
                    "temperature": 0.2,
                },
            )
            if resp.status_code == 200:
                content = resp.json()["choices"][0]["message"]["content"]
                return json.loads(content)
    except Exception:
        return None
    return None


async def analyze_symbol(
    symbol: str,
    timeframe: str,
    candles: list[dict[str, Any]],
    quote: dict[str, Any],
    balance: float,
    risk_percent: float,
    data_source: str = "live_market",
) -> dict[str, Any]:
    symbol = symbol.upper()
    meta = INSTRUMENTS[symbol]
    digits = meta["digits"]

    closes = [c["close"] for c in candles]
    ema20_series = _ema(closes, 20)
    ema50_series = _ema(closes, 50)
    ema20 = ema20_series[-1]
    ema50 = ema50_series[-1]
    rsi_val = _rsi(closes, 14)
    macd_val, macd_sig, macd_hist = _macd(closes)
    atr_val = max(_atr(candles, 14), meta["pip_size"] * 8)
    smc = _detect_smc_features(candles)

    # Ballash tizimi (Bullish vs Bearish confluence)
    bull_score = 0
    bear_score = 0
    reasons: list[str] = []

    if ema20 > ema50:
        bull_score += 22
        reasons.append("EMA20 > EMA50 (ko'tariluvchi trend strukturasi)")
    else:
        bear_score += 22
        reasons.append("EMA20 < EMA50 (pasayuvchi trend bosimi)")

    if closes[-1] > ema20:
        bull_score += 12
    else:
        bear_score += 12

    if macd_hist > 0:
        bull_score += 16
        reasons.append("MACD histogrammasi ijobiy impuls ko'rsatmoqda")
    else:
        bear_score += 16
        reasons.append("MACD histogrammasi ayiqlar (sotuvchilar) impulsida")

    if rsi_val < 36:
        bull_score += 24
        reasons.append(f"RSI ({rsi_val}) kuchli sotilgan (Oversold) hududdan qaytish bermoqda")
    elif rsi_val > 64:
        bear_score += 24
        reasons.append(f"RSI ({rsi_val}) haddan tashqari olingan (Overbought) zonada")
    elif 50 <= rsi_val <= 63:
        bull_score += 12
    else:
        bear_score += 12

    if smc["zone"] == "DISCOUNT":
        bull_score += 16
        reasons.append("Narx SMC Discount (arzon likvidlik) zonasida joylashgan")
    elif smc["zone"] == "PREMIUM":
        bear_score += 16
        reasons.append("Narx SMC Premium (qimmat likvidlik) zonasidan reaksiya bermoqda")

    if smc["bullish_fvg"]:
        bull_score += 10
        reasons.append("Bullish Fair Value Gap (FVG) disbalansi aniqlandi")
    if smc["bearish_fvg"]:
        bear_score += 10
        reasons.append("Bearish Fair Value Gap (FVG) qarshiligi mavjud")

    if smc["bos_bull"]:
        bull_score += 14
        reasons.append("Break of Structure (BOS) yuqoriga yangilandi")
    elif smc["bos_bear"]:
        bear_score += 14
        reasons.append("Break of Structure (BOS) pastga sindirildi")

    side = "BUY" if bull_score >= bear_score else "SELL"
    dominant = max(bull_score, bear_score)
    diff_edge = abs(bull_score - bear_score)
    confidence = min(94, max(64, int(58 + diff_edge * 0.55 + (dominant / 110.0) * 14)))

    entry_price = quote["ask"] if side == "BUY" else quote["bid"]
    sl_mult = 1.45
    tp_mult = 3.05  # ~1:2.1 Risk/Reward

    if side == "BUY":
        stop_loss = round(entry_price - atr_val * sl_mult, digits)
        take_profit = round(entry_price + atr_val * tp_mult, digits)
    else:
        stop_loss = round(entry_price + atr_val * sl_mult, digits)
        take_profit = round(entry_price - atr_val * tp_mult, digits)

    sl_dist = abs(entry_price - stop_loss)
    tp_dist = abs(take_profit - entry_price)
    rr = round(tp_dist / sl_dist, 2) if sl_dist > 0 else 2.1

    lot_size = calculate_recommended_lot(
        symbol=symbol,
        balance=balance,
        risk_percent=risk_percent,
        entry_price=entry_price,
        stop_loss=stop_loss,
    )

    reasoning = " • ".join(reasons[:4]) + "."

    indicators_payload = {
        "ema20": round(ema20, digits),
        "ema50": round(ema50, digits),
        "rsi14": rsi_val,
        "macd_hist": round(macd_hist, digits + 2),
        "atr14": round(atr_val, digits),
        "smc_zone": smc["zone"],
        "swing_high": round(smc["swing_high"], digits),
        "swing_low": round(smc["swing_low"], digits),
        "bullish_fvg": smc["bullish_fvg"],
        "bearish_fvg": smc["bearish_fvg"],
        "data_source": data_source,
    }

    llm_data = await _try_llm_refinement(
        symbol=symbol,
        timeframe=timeframe,
        quant_summary={
            "side_quant": side,
            "entry": entry_price,
            "indicators": indicators_payload,
        },
    )
    strategy_label = "SMC + EMA/RSI Confluence"
    if llm_data and llm_data.get("reasoning"):
        reasoning = str(llm_data["reasoning"])
        if llm_data.get("confidence"):
            confidence = max(60, min(96, int(llm_data["confidence"])))
        strategy_label = "LLM + SMC Institutional AI"

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "side": side,
        "entry_price": entry_price,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "lot_size": lot_size,
        "risk_reward": rr,
        "confidence": confidence,
        "strategy": strategy_label,
        "reasoning": reasoning,
        "indicators": indicators_payload,
    }


async def answer_trader_question(
    question: str,
    quotes: list[dict[str, Any]],
    open_positions: list[dict[str, Any]],
    pending_signals: list[dict[str, Any]],
    account: dict[str, Any],
) -> str:
    """Foydalanuvchining erkin savollariga O'zbek tilida javob beruvchi AI yordamchi."""
    api_key = os.getenv("AI_API_KEY", "").strip()
    context_text = (
        f"Hisob rejimi: {account.get('mode')}, Balans: ${account.get('balance')}, "
        f"Equity: ${account.get('equity')}. "
        f"Kotirovkalar: {json.dumps([{ 's': q['symbol'], 'bid': q['bid'], 'chg': q['change_pct']} for q in quotes])}. "
        f"Ochiq bitimlar soni: {len(open_positions)}, Kutilayotgan tasdiq signallari: {len(pending_signals)}."
    )

    if api_key:
        base_url = os.getenv("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.getenv("AI_MODEL", "gpt-4o-mini")
        try:
            async with httpx.AsyncClient(timeout=9.0) as client:
                resp = await client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model,
                        "messages": [
                            {
                                "role": "system",
                                "content": (
                                    "Sen MT5 AI Agent treyder yordamchisisan. Faqat O'zbek tilida, "
                                    "qisqa, aniq va professional javob ber. Har doim risk-menejmentni eslat."
                                ),
                            },
                            {"role": "user", "content": f"Kontekst: {context_text}\n\nSavol: {question}"},
                        ],
                        "temperature": 0.3,
                    },
                )
                if resp.status_code == 200:
                    return resp.json()["choices"][0]["message"]["content"]
        except Exception:
            pass

    # O'rnatilgan intellektual javob beruvchi (API key talab qilmaydi)
    q_upper = question.upper()
    matched_sym = next((sym for sym in INSTRUMENTS if sym in q_upper), None)
    if "OLTIN" in q_upper or "GOLD" in q_upper:
        matched_sym = "XAUUSD"

    if matched_sym:
        qt = next((x for x in quotes if x["symbol"] == matched_sym), None)
        sig = next((s for s in pending_signals if s["symbol"] == matched_sym), None)
        if qt:
            msg = (
                f"📊 **{matched_sym} ({qt['name']})** hozirgi narxi: **{qt['bid']} / {qt['ask']}** "
                f"(24s o'zgarish: {qt['change_pct']:+.2f}%, kunlik oraliq: {qt['low_24h']} – {qt['high_24h']}).\n\n"
            )
            if sig:
                msg += (
                    f"🤖 Oxirgi AI signal: **{sig['side']}** ({sig['confidence']}% ishonch) | "
                    f"Entry: `{sig['entry_price']}` | SL: `{sig['stop_loss']}` | TP: `{sig['take_profit']}`.\n"
                    f"Sabab: {sig['reasoning']}\n\n"
                    f"Agar ma'qul kelsa, **Signallar** bo'limidan **Tasdiqlash (MT5 da ochish)** tugmasini bosing."
                )
            else:
                msg += (
                    f"Yangi kirish nuqtasini topish uchun **{matched_sym} AI Tahlil** tugmasini bosing — "
                    f"agent SMC, RSI va EMA bo'yicha aniq SL/TP hisoblab beradi."
                )
            return msg

    return (
        f"🤖 **MT5 AI Agent holati:**\n"
        f"• Balans: **${account.get('balance', 0):,.2f}** | Equity: **${account.get('equity', 0):,.2f}**\n"
        f"• Ochiq pozitsiyalar: **{len(open_positions)} ta** | Tasdiq kutayotgan signallar: **{len(pending_signals)} ta**\n\n"
        f"Istalgan instrument nomini yozing (masalan: *\"XAUUSD holati qanday?\"*, *\"EURUSD tahlil\"*, *\"NAS100\"*) "
        f"yoki yuqoridagi **AI Skaner** tugmasi orqali yangi tasdiqlanuvchi signal oling."
    )
