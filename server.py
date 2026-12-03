"""
MT5 AI Trading Agent — Asosiy FastAPI Server + Fon Skaneri + Telegram Bot ishga tushiruvchisi.
Endpointlar:
- GET  /                         -> Mobil MT5 AI Terminal WebApp (`index.html`)
- GET  /api/health               -> Server va rejim holati
- GET  /api/dashboard            -> To'liq holat (hisob, kotirovkalar, tasdiq kutayotgan signallar, ochiq bitimlar)
- GET  /api/candles/{symbol}     -> Shamchalar (Candlestick OHLCV) ma'lumoti
- POST /api/signals/scan         -> Tanlangan yoki barcha instrumentlar bo'yicha yangi AI signal generatsiya qilish
- POST /api/signals/{id}/confirm -> Foydalanuvchi tasdiqlaganda MT5 (yoki Demo Simulyator) da bitim ochish
- POST /api/signals/{id}/reject  -> Signalni rad etish
- POST /api/positions/{id}/close -> Ochiq bitimni yopish
- POST /api/positions/{id}/be    -> Bitimni Bez-ubitok (Breakeven) ga o'tkazish
- POST /api/demo/reset           -> Demo balansni qayta tiklash ($10,000)
- POST /api/settings             -> Risk %, Timeframe va MT5 (MetaApi / VPS Bridge) ulanish sozlamalari
- POST /api/chat                 -> AI Treyder yordamchisiga savol berish
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

load_dotenv()

import database as db
from ai_engine import analyze_symbol, answer_trader_question
from bot import (
    create_telegram_bot,
    send_telegram_close_alert,
    send_telegram_signal_alert,
)
from market_data import INSTRUMENTS, market_feed
from mt5_adapter import broker

BASE_DIR = Path(__file__).parent
INDEX_HTML = BASE_DIR / "index.html"

bot_instance = None
dp_instance = None


async def _seed_initial_signals() -> None:
    """Birinchi marta ishga tushganda haqiqiy real-vaqt Spot narxlarda boshlang'ich signallar tayyorlaydi."""
    await market_feed.refresh_realtime_spot_quotes()
    existing = db.list_signals(status="PENDING")
    if existing:
        return
    settings = db.get_all_settings()
    acc = await broker.get_account_summary()
    for sym in ("XAUUSD", "EURUSD", "NAS100"):
        candles, source = await market_feed.fetch_candles(sym, settings["default_timeframe"])
        quote = market_feed.get_quote(sym)
        sig_data = await analyze_symbol(
            symbol=sym,
            timeframe=settings["default_timeframe"],
            candles=candles,
            quote=quote,
            balance=acc["balance"],
            risk_percent=settings["risk_percent"],
            data_source=source,
        )
        db.create_signal(sig_data)


async def _price_and_position_loop() -> None:
    """Har 2.5 soniyada HAQIQIY Spot kotirovkalarni va ochiq pozitsiyalarning PnL / SL / TP holatini yangilaydi."""
    while True:
        try:
            await market_feed.refresh_realtime_spot_quotes()
            closed_list = broker.refresh_simulator_positions()
            for closed_pos in closed_list:
                await send_telegram_close_alert(bot_instance, closed_pos)
        except Exception:
            pass
        await asyncio.sleep(2.5)


async def _auto_ai_scanner_loop() -> None:
    """Belgilangan vaqt oralig'ida bozorni kuzatib, yuqori ishonchli signal chiqsa Telegram va WebApp ga yuboradi (o'zi ochmaydi!)."""
    interval = max(60, int(os.getenv("AUTO_SCAN_INTERVAL_SEC", "180")))
    symbols_cycle = list(INSTRUMENTS.keys())
    idx = 0
    while True:
        await asyncio.sleep(interval)
        try:
            settings = db.get_all_settings()
            if not settings["auto_scan_enabled"]:
                continue
            sym = symbols_cycle[idx % len(symbols_cycle)]
            idx += 1
            # Agar shu simvolda allaqachon PENDING signal tursa, qayta bezovta qilmaymiz
            pending_same = [
                s for s in db.list_signals(status="PENDING") if s["symbol"] == sym
            ]
            if pending_same:
                continue

            acc = await broker.get_account_summary()
            candles, source = await market_feed.fetch_candles(sym, settings["default_timeframe"])
            quote = market_feed.get_quote(sym)
            analysis = await analyze_symbol(
                symbol=sym,
                timeframe=settings["default_timeframe"],
                candles=candles,
                quote=quote,
                balance=acc["balance"],
                risk_percent=settings["risk_percent"],
                data_source=source,
            )
            if analysis["confidence"] >= settings["min_confidence"]:
                saved = db.create_signal(analysis)
                await send_telegram_signal_alert(bot_instance, saved)
        except Exception:
            pass


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    global bot_instance, dp_instance
    db.init_db()
    await _seed_initial_signals()

    tasks: list[asyncio.Task] = [
        asyncio.create_task(_price_and_position_loop()),
        asyncio.create_task(_auto_ai_scanner_loop()),
    ]

    bot_instance, dp_instance = create_telegram_bot()
    if bot_instance and dp_instance:
        with contextlib.suppress(Exception):
            await bot_instance.delete_webhook(drop_pending_updates=False)
        tasks.append(
            asyncio.create_task(
                dp_instance.start_polling(bot_instance, handle_signals=False)
            )
        )

    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
        if bot_instance:
            await bot_instance.session.close()


app = FastAPI(
    title="MT5 AI Trading Agent API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ScanRequest(BaseModel):
    symbol: str | None = None  # Bo'sh bo'lsa barcha instrumentlarni skanerlaydi
    timeframe: str | None = None


class ConfirmSignalRequest(BaseModel):
    lot_size: float | None = None


class SettingsUpdateRequest(BaseModel):
    broker_mode: str | None = None
    risk_percent: float | None = None
    default_timeframe: str | None = None
    auto_scan_enabled: bool | None = None
    min_confidence: int | None = None
    metaapi_token: str | None = None
    metaapi_account_id: str | None = None
    mt5_login: str | None = None
    mt5_server: str | None = None
    mt5_account_name: str | None = None
    mt5_symbol_suffix: str | None = None
    mt5_bridge_url: str | None = None
    mt5_bridge_secret: str | None = None


class MT5ConnectRequest(BaseModel):
    login: str
    password: str
    server: str
    account_name: str = "Exness MT5 Demo"
    metaapi_token: str | None = None
    symbol_suffix: str = ""


class ChatRequest(BaseModel):
    message: str


@app.get("/")
async def serve_index():
    return FileResponse(INDEX_HTML)


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    settings = db.get_all_settings()
    return {
        "ok": True,
        "service": "mt5-ai-agent",
        "broker_mode": settings["broker_mode"],
        "confirmation_only": True,
        "telegram_bot_active": bot_instance is not None,
        "instruments": list(INSTRUMENTS.keys()),
    }


@app.get("/api/dashboard")
async def api_dashboard() -> dict[str, Any]:
    broker.refresh_simulator_positions()
    account = await broker.get_account_summary()
    return {
        "account": account,
        "quotes": market_feed.get_all_quotes(),
        "pending_signals": db.list_signals(status="PENDING", limit=15),
        "recent_signals": db.list_signals(status=None, limit=20),
        "open_positions": db.list_positions(status="OPEN", limit=30),
        "closed_positions": db.list_positions(status="CLOSED", limit=25),
        "stats": db.get_performance_stats(),
        "settings": db.get_all_settings(),
    }


@app.get("/api/candles/{symbol}")
async def api_candles(symbol: str, timeframe: str = "M15", limit: int = 90) -> dict[str, Any]:
    sym = symbol.upper()
    if sym not in INSTRUMENTS:
        raise HTTPException(status_code=404, detail=f"Instrument topilmadi: {sym}")
    candles, source = await market_feed.fetch_candles(sym, timeframe=timeframe, limit=limit)
    quote = market_feed.get_quote(sym)
    return {
        "symbol": sym,
        "timeframe": timeframe.upper(),
        "source": source,
        "quote": quote,
        "candles": candles,
    }


@app.post("/api/signals/scan")
async def api_scan_signals(req: ScanRequest) -> dict[str, Any]:
    settings = db.get_all_settings()
    tf = (req.timeframe or settings["default_timeframe"]).upper()
    acc = await broker.get_account_summary()

    targets = [req.symbol.upper()] if req.symbol else list(INSTRUMENTS.keys())
    for sym in targets:
        if sym not in INSTRUMENTS:
            raise HTTPException(status_code=400, detail=f"Noto'g'ri simvol: {sym}")

    generated: list[dict[str, Any]] = []
    for sym in targets:
        candles, source = await market_feed.fetch_candles(sym, timeframe=tf)
        quote = market_feed.get_quote(sym)
        analysis = await analyze_symbol(
            symbol=sym,
            timeframe=tf,
            candles=candles,
            quote=quote,
            balance=acc["balance"],
            risk_percent=settings["risk_percent"],
            data_source=source,
        )
        saved = db.create_signal(analysis)
        generated.append(saved)
        await send_telegram_signal_alert(bot_instance, saved)

    generated.sort(key=lambda s: s["confidence"], reverse=True)
    return {"ok": True, "count": len(generated), "signals": generated}


@app.post("/api/signals/{signal_id}/confirm")
async def api_confirm_signal(
    signal_id: int, req: ConfirmSignalRequest | None = None
) -> dict[str, Any]:
    try:
        lot = req.lot_size if req else None
        result = await broker.execute_confirmed_signal(signal_id=signal_id, custom_lot=lot)
        return {"ok": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/signals/{signal_id}/reject")
async def api_reject_signal(signal_id: int) -> dict[str, Any]:
    sig = db.get_signal(signal_id)
    if not sig:
        raise HTTPException(status_code=404, detail="Signal topilmadi")
    if sig["status"] != "PENDING":
        raise HTTPException(status_code=400, detail=f"Signal holati: {sig['status']}")
    updated = db.mark_signal_status(signal_id, "REJECTED")
    return {"ok": True, "signal": updated}


@app.post("/api/positions/{ticket}/close")
async def api_close_position(ticket: int) -> dict[str, Any]:
    try:
        closed = await broker.close_position(ticket=ticket, reason="WEBAPP_MANUAL")
        return {"ok": True, "position": closed}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/positions/{ticket}/be")
async def api_breakeven_position(ticket: int) -> dict[str, Any]:
    try:
        updated = await broker.move_to_breakeven(ticket=ticket)
        return {"ok": True, "position": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/demo/reset")
async def api_reset_demo() -> dict[str, Any]:
    for pos in db.list_positions(status="OPEN"):
        await broker.close_position(pos["ticket"], reason="DEMO_RESET")
    updated = db.update_settings({"demo_balance": 10000.0, "initial_balance": 10000.0})
    return {"ok": True, "settings": updated}


@app.post("/api/settings")
async def api_update_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
    payload = req.model_dump(exclude_none=True)
    if "broker_mode" in payload and payload["broker_mode"] not in (
        "simulator",
        "metaapi",
        "mt5_bridge",
    ):
        raise HTTPException(status_code=400, detail="Noto'g'ri broker_mode")
    updated = db.update_settings(payload)
    return {"ok": True, "settings": updated}


@app.post("/api/mt5/connect")
async def api_connect_mt5_account(req: MT5ConnectRequest) -> dict[str, Any]:
    if not req.login.strip() or not req.password or not req.server.strip():
        raise HTTPException(status_code=400, detail="MT5 Login, Parol va Server to'ldirilishi shart!")
    try:
        res = await broker.provision_mt5_account_via_metaapi(
            login=req.login,
            password=req.password,
            server=req.server,
            account_name=req.account_name,
            metaapi_token=req.metaapi_token,
            symbol_suffix=req.symbol_suffix,
        )
        return {"ok": True, **res, "settings": db.get_all_settings()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/chat")
async def api_chat(req: ChatRequest) -> dict[str, Any]:
    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Xabar bo'sh bo'lishi mumkin emas")
    acc = await broker.get_account_summary()
    reply = await answer_trader_question(
        question=msg,
        quotes=market_feed.get_all_quotes(),
        open_positions=db.list_positions("OPEN"),
        pending_signals=db.list_signals("PENDING"),
        account=acc,
    )
    return {"ok": True, "reply": reply}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    uvicorn.run("server:app", host="0.0.0.0", port=port, reload=False)
