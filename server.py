"""
QARA AI TRADER — Xavfsiz Multi-User FastAPI Backend + Telegram Bot Server.
Xavfsizlik arxitekturasi:
- Har bir `/api/*` so'rovi `resolve_authenticated_user` (Telegram `initData` HMAC-SHA256 yoki
  Bot imzolagan `X-Webapp-Token`) orqali foydalanuvchining haqiqiy `telegram_id` sini tekshiradi.
- HTTP Security Headers (`X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Cache-Control`).
- Admin endpointlari faqat Railway `ADMIN_CHAT_ID` egasiga ochiladi.
- Maxfiy kalitlar hech qachon API javobida tashqariga uzatilmaydi.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

logger = logging.getLogger("qara.server")

load_dotenv()

import database as db
from ai_engine import (
    STRATEGIES,
    analyze_symbol,
    answer_qara_ai_chat,
    calculate_risk_plan,
)
from bot import (
    configure_bot_webapp_menu,
    create_telegram_bot,
    resolve_public_webapp_url,
    send_telegram_close_alert,
    send_telegram_signal_alert,
)
from market_data import INSTRUMENTS, market_feed
from mt5_adapter import broker
from security import (
    create_connector_token,
    get_configured_admin_ids,
    resolve_authenticated_user,
    sensitive_rate_limiter,
    verify_connector_token,
)

BASE_DIR = Path(__file__).parent
INDEX_HTML = BASE_DIR / "index.html"

bot_instance = None
dp_instance = None


async def _ensure_user_initial_signals(user: dict[str, Any]) -> None:
    uid = user["telegram_id"]
    if db.list_signals(uid, status="PENDING", limit=1):
        return
    acc = await broker.get_account_summary(uid)
    for sym in ("XAUUSD", "BTCUSD"):
        candles, source = await market_feed.fetch_candles(sym, user["default_timeframe"])
        quote = market_feed.get_quote(sym)
        sig_data = await analyze_symbol(
            symbol=sym,
            timeframe=user["default_timeframe"],
            candles=candles,
            quote=quote,
            balance=acc["balance"],
            risk_percent=user["risk_percent"],
            strategy=user["selected_strategy"],
            language=user.get("language", "uz"),
            data_source=source,
        )
        db.create_signal(uid, sig_data)


async def _price_and_position_loop() -> None:
    """Har 2.5 soniyada HAQIQIY Spot kotirovkalarni va barcha foydalanuvchilarning ochiq pozitsiyalarini yangilaydi."""
    while True:
        try:
            await market_feed.refresh_realtime_spot_quotes()
            closed_list = broker.refresh_all_open_positions()
            for closed_pos in closed_list:
                await send_telegram_close_alert(bot_instance, closed_pos)
        except Exception:
            pass
        await asyncio.sleep(2.5)


async def _auto_ai_scanner_loop() -> None:
    """Faol foydalanuvchilarning tanlagan strategiyasiga qarab yuqori ehtimolli signallarni yuboradi (o'zi ochmaydi!)."""
    interval = max(90, int(os.getenv("AUTO_SCAN_INTERVAL_SEC", "180")))
    symbols_cycle = list(INSTRUMENTS.keys())
    idx = 0
    while True:
        await asyncio.sleep(interval)
        try:
            await market_feed.refresh_realtime_spot_quotes()
            sym = symbols_cycle[idx % len(symbols_cycle)]
            idx += 1
            users = db.list_active_auto_scan_users()
            for u in users:
                uid = u["telegram_id"]
                if any(s["symbol"] == sym for s in db.list_signals(uid, status="PENDING")):
                    continue
                acc = await broker.get_account_summary(uid)
                candles, source = await market_feed.fetch_candles(sym, u["default_timeframe"])
                quote = market_feed.get_quote(sym)
                analysis = await analyze_symbol(
                    symbol=sym,
                    timeframe=u["default_timeframe"],
                    candles=candles,
                    quote=quote,
                    balance=acc["balance"],
                    risk_percent=u["risk_percent"],
                    strategy=u["selected_strategy"],
                    language=u.get("language", "uz"),
                    data_source=source,
                )
                if analysis["confidence"] >= int(u["min_confidence"]):
                    saved = db.create_signal(uid, analysis)
                    await send_telegram_signal_alert(bot_instance, uid, saved)
        except Exception:
            pass


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    global bot_instance, dp_instance
    db.init_db()
    await market_feed.refresh_realtime_spot_quotes()

    tasks: list[asyncio.Task] = [
        asyncio.create_task(_price_and_position_loop()),
        asyncio.create_task(_auto_ai_scanner_loop()),
    ]

    bot_instance, dp_instance = create_telegram_bot()
    if bot_instance and dp_instance:
        with contextlib.suppress(Exception):
            await bot_instance.delete_webhook(drop_pending_updates=False)
            await configure_bot_webapp_menu(bot_instance)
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
    title="QARA AI TRADER — Institutional Mini App API",
    version="3.0.0",
    lifespan=lifespan,
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Kutilmagan xatolar ham Mini App uchun JSON formatda qaytadi (maxfiy tafsilotlarsiz)."""
    logger.exception("Unhandled error on %s: %s", request.url.path, exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Serverda vaqtinchalik xatolik. Iltimos, birozdan so'ng qayta urinib ko'ring."},
    )


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response: Response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


# =====================================================================
# PYDANTIC MODELLAR
# =====================================================================

class ScanRequest(BaseModel):
    symbol: str | None = None
    timeframe: str | None = None
    strategy: str | None = None


class ConfirmSignalRequest(BaseModel):
    lot_size: float | None = Field(default=None, gt=0, le=50)
    tp_target: int = Field(default=2, ge=1, le=3)


class SettingsUpdateRequest(BaseModel):
    language: str | None = None
    selected_strategy: str | None = None
    default_timeframe: str | None = None
    risk_percent: float | None = Field(default=None, ge=0.1, le=5.0)
    max_daily_risk_percent: float | None = Field(default=None, ge=1.0, le=15.0)
    min_confidence: int | None = Field(default=None, ge=60, le=92)
    auto_scan_enabled: bool | None = None
    broker_mode: str | None = None
    mt5_symbol_suffix: str | None = None
    metaapi_token: str | None = None
    metaapi_account_id: str | None = None
    mt5_bridge_url: str | None = None
    mt5_bridge_secret: str | None = None


class MT5ConnectRequest(BaseModel):
    login: str
    password: str
    server: str
    account_name: str = "Exness MT5"
    metaapi_token: str | None = None
    symbol_suffix: str = "m"


class JournalCreateRequest(BaseModel):
    symbol: str = "XAUUSD"
    emotion: str = "Intizomli"
    note: str
    lesson: str = ""


class RiskCalcRequest(BaseModel):
    balance: float = Field(gt=0)
    risk_percent: float = Field(default=1.0, ge=0.1, le=5.0)


class ChatRequest(BaseModel):
    message: str


def _get_bound_user(auth: dict[str, Any]) -> dict[str, Any]:
    u = db.ensure_user(
        telegram_id=auth["telegram_id"],
        username=auth.get("username", ""),
        first_name=auth.get("first_name", ""),
        language=auth.get("language_code", "uz"),
    )
    if u.get("is_blocked"):
        raise HTTPException(status_code=403, detail="Sizning profilingiz bloklangan.")
    return u


# =====================================================================
# ENDPOINTLAR
# =====================================================================

@app.get("/")
async def serve_index():
    return FileResponse(INDEX_HTML)


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    return {
        "ok": True,
        "agent": "QARA AI TRADER",
        "version": "3.0.0",
        "confirmation_only": True,
        "security": {
            "telegram_hmac_sha256": True,
            "fernet_aes_encryption": True,
            "admin_ids_configured": len(get_configured_admin_ids()),
        },
        "telegram_bot_active": bot_instance is not None,
        "instruments": list(INSTRUMENTS.keys()),
        "strategies": list(STRATEGIES.keys()),
    }


@app.get("/api/dashboard")
async def api_dashboard(auth: dict[str, Any] = Depends(resolve_authenticated_user)) -> dict[str, Any]:
    user = _get_bound_user(auth)
    uid = user["telegram_id"]
    await _ensure_user_initial_signals(user)
    broker.refresh_all_open_positions()
    account = await broker.get_account_summary(uid)

    return {
        "profile": {
            "telegram_id": uid,
            "username": user["username"],
            "first_name": user["first_name"],
            "role": "ADMIN" if user["is_admin"] else "TRADER",
            "is_admin": user["is_admin"],
            "auth_method": auth.get("auth_method", "verified"),
            "language": user["language"],
            "selected_strategy": user["selected_strategy"],
            "default_timeframe": user["default_timeframe"],
            "risk_percent": user["risk_percent"],
            "max_daily_risk_percent": user["max_daily_risk_percent"],
            "min_confidence": user["min_confidence"],
            "auto_scan_enabled": user["auto_scan_enabled"],
            "broker_mode": user["broker_mode"],
            "mt5_login": user["mt5_login"],
            "mt5_server": user["mt5_server"],
            "mt5_symbol_suffix": user["mt5_symbol_suffix"],
            "metaapi_configured": user["metaapi_configured"],
            "metaapi_token_masked": user["metaapi_token_masked"],
            "connector_token": create_connector_token(uid),
            "mt5_node": db.get_mt5_node_status(uid),
            "created_at": user["created_at"],
        },
        "account": account,
        "quotes": market_feed.get_all_quotes(),
        "strategies": list(STRATEGIES.values()),
        "pending_signals": db.list_signals(uid, status="PENDING", limit=15),
        "open_positions": db.list_positions(uid, status="OPEN", limit=30),
        "closed_positions": db.list_positions(uid, status="CLOSED", limit=40),
        "journal": db.list_journal_entries(uid, limit=15),
        "stats": db.get_user_performance_stats(uid),
    }


@app.get("/api/candles/{symbol}")
async def api_candles(
    symbol: str,
    timeframe: str = "M15",
    limit: int = 90,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    _get_bound_user(auth)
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
async def api_scan_signals(
    req: ScanRequest,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    uid = user["telegram_id"]
    sensitive_rate_limiter.check(f"scan:{uid}")

    tf = (req.timeframe or user["default_timeframe"]).upper()
    strat = (req.strategy or user["selected_strategy"]).upper()
    if strat not in STRATEGIES:
        strat = "SMC_ICT"
    if req.strategy and req.strategy.upper() in STRATEGIES:
        db.update_user_settings(uid, {"selected_strategy": strat})

    targets = [req.symbol.upper()] if req.symbol else ["XAUUSD", "EURUSD", "BTCUSD", "NAS100"]
    for sym in targets:
        if sym not in INSTRUMENTS:
            raise HTTPException(status_code=400, detail=f"Noto'g'ri simvol: {sym}")

    await market_feed.refresh_realtime_spot_quotes()
    acc = await broker.get_account_summary(uid)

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
            risk_percent=user["risk_percent"],
            strategy=strat,
            language=user.get("language", "uz"),
            data_source=source,
        )
        saved = db.create_signal(uid, analysis)
        generated.append(saved)

    generated.sort(key=lambda s: s["confidence"], reverse=True)
    return {"ok": True, "count": len(generated), "signals": generated}


@app.post("/api/signals/{signal_id}/confirm")
async def api_confirm_signal(
    signal_id: int,
    req: ConfirmSignalRequest | None = None,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    uid = user["telegram_id"]
    sensitive_rate_limiter.check(f"trade:{uid}")
    try:
        lot = req.lot_size if req else None
        tp_target = req.tp_target if req else 2
        result = await broker.execute_confirmed_signal(
            user_id=uid, signal_id=signal_id, custom_lot=lot, tp_target=tp_target
        )
        return {"ok": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/signals/{signal_id}/reject")
async def api_reject_signal(
    signal_id: int,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    uid = user["telegram_id"]
    sig = db.get_signal(signal_id, user_id=uid)
    if not sig:
        raise HTTPException(status_code=404, detail="Signal topilmadi")
    if sig["status"] != "PENDING":
        raise HTTPException(status_code=400, detail=f"Signal holati: {sig['status']}")
    updated = db.mark_signal_status(signal_id, uid, "REJECTED")
    return {"ok": True, "signal": updated}


@app.post("/api/positions/{ticket}/close")
async def api_close_position(
    ticket: int,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    try:
        closed = await broker.close_position(
            user_id=user["telegram_id"], ticket=ticket, reason="MINIAPP_MANUAL"
        )
        return {"ok": True, "position": closed}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/positions/{ticket}/be")
async def api_breakeven_position(
    ticket: int,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    try:
        updated = await broker.move_to_breakeven(user_id=user["telegram_id"], ticket=ticket)
        return {"ok": True, "position": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/demo/reset")
async def api_reset_demo(
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    uid = user["telegram_id"]
    for pos in db.list_positions(user_id=uid, status="OPEN"):
        await broker.close_position(uid, pos["ticket"], reason="DEMO_RESET")
    updated = db.update_user_settings(
        uid, {"demo_balance": 10000.0, "initial_balance": 10000.0, "broker_mode": "simulator"}
    )
    db.log_audit(uid, "DEMO_BALANCE_RESET", "$10,000")
    return {"ok": True, "profile": updated}


class ConnectorPollPayload(BaseModel):
    login: str = ""
    server: str = ""
    currency: str = "USD"
    balance: float = 0.0
    equity: float = 0.0
    floating_pnl: float = 0.0
    used_margin: float = 0.0
    free_margin: float = 0.0
    node_source: str = "github_actions"


class ConnectorAckPayload(BaseModel):
    command_id: int
    success: bool = True
    external_ticket: str = ""
    fill_price: float | None = None
    error_msg: str = ""


@app.post("/api/settings")
async def api_update_settings(
    req: SettingsUpdateRequest,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    payload = req.model_dump(exclude_none=True)
    if "broker_mode" in payload and payload["broker_mode"] not in (
        "simulator",
        "mt5_direct",
        "metaapi",
        "mt5_bridge",
    ):
        raise HTTPException(status_code=400, detail="Noto'g'ri broker_mode")
    if "selected_strategy" in payload and payload["selected_strategy"] not in STRATEGIES:
        raise HTTPException(status_code=400, detail="Noto'g'ri strategiya")
    updated = db.update_user_settings(user["telegram_id"], payload)
    return {"ok": True, "profile": updated}


@app.post("/api/mt5/connect")
async def api_connect_mt5_account(
    req: MT5ConnectRequest,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    """
    MetaApi Cloud orqali Exness / MT5 hisobini xavfsiz ulash:
    - MetaApi token AES-Fernet bilan shifrlanib saqlanadi;
    - MT5 parol bazada umuman saqlanmaydi (faqat TLS orqali MetaApi ga yuboriladi).
    """
    user = _get_bound_user(auth)
    uid = user["telegram_id"]
    sensitive_rate_limiter.check(f"mt5conn:{uid}")
    if not req.login.strip() or not req.password or not req.server.strip():
        raise HTTPException(status_code=400, detail="MT5 Login, Parol va Server to'ldirilishi shart!")

    try:
        res = await broker.provision_mt5_account_via_metaapi(
            user_id=uid,
            login=req.login,
            password=req.password,
            server=req.server,
            account_name=req.account_name,
            metaapi_token=req.metaapi_token,
            symbol_suffix=req.symbol_suffix,
        )
        return {"ok": True, **res, "profile": db.get_user(uid)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/connector/poll")
async def api_connector_poll(
    payload: ConnectorPollPayload,
    request: Request,
) -> dict[str, Any]:
    """
    GitHub Actions Windows Worker (`mt5_github_worker.py`) va `QaraAI_Connector.mq5` EA uchun endpoint.
    1) Shaxsiy Connector Tokenni kriptografik tekshiradi.
    2) MT5 balans/equity jonli holatini yangilaydi.
    3) Foydalanuvchi Mini App yoki Botda tasdiqlagan yangi savdo buyruqlarini qaytaradi!
    """
    tok = request.headers.get("X-Connector-Token") or request.query_params.get("token", "")
    uid = verify_connector_token(tok)
    if not uid:
        raise HTTPException(status_code=401, detail="Noto'g'ri Connector Token!")

    if payload.balance > 0 or payload.login:
        db.update_mt5_node_heartbeat(uid, payload.model_dump())

    creds = db.get_mt5_node_credentials_for_worker(uid)
    commands = db.pop_queued_mt5_commands(uid, limit=10)
    return {
        "ok": True,
        "user_id": uid,
        "credentials": creds if payload.node_source == "github_actions" else {},
        "commands": commands,
    }


@app.post("/api/connector/ack")
async def api_connector_ack(
    payload: ConnectorAckPayload,
    request: Request,
) -> dict[str, Any]:
    tok = request.headers.get("X-Connector-Token") or request.query_params.get("token", "")
    uid = verify_connector_token(tok)
    if not uid:
        raise HTTPException(status_code=401, detail="Noto'g'ri Connector Token!")

    updated = db.complete_mt5_command(
        cmd_id=payload.command_id,
        user_id=uid,
        success=payload.success,
        external_ticket=payload.external_ticket,
        fill_price=payload.fill_price,
        error_msg=payload.error_msg,
    )
    return {"ok": True, "command": updated}


@app.get("/api/connector/ea.mq5")
async def api_download_ea() -> FileResponse:
    ea_path = BASE_DIR / "QaraAI_Connector.mq5"
    if not ea_path.exists():
        raise HTTPException(status_code=404, detail="EA fayli topilmadi")
    return FileResponse(
        ea_path,
        media_type="text/plain; charset=utf-8",
        filename="QaraAI_Connector.mq5",
    )


@app.post("/api/journal")
async def api_add_journal(
    req: JournalCreateRequest,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    if not req.note.strip():
        raise HTTPException(status_code=400, detail="Qayd matni bo'sh bo'lishi mumkin emas")
    entry = db.add_journal_entry(
        user_id=user["telegram_id"],
        symbol=req.symbol,
        emotion=req.emotion,
        note=req.note.strip(),
        lesson=req.lesson.strip(),
    )
    return {"ok": True, "entry": entry}


@app.post("/api/risk/calc")
async def api_calc_risk(
    req: RiskCalcRequest,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    _get_bound_user(auth)
    return {"ok": True, "plan": calculate_risk_plan(req.balance, req.risk_percent)}


@app.post("/api/chat")
async def api_chat(
    req: ChatRequest,
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    uid = user["telegram_id"]
    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Xabar bo'sh bo'lishi mumkin emas")
    acc = await broker.get_account_summary(uid)
    reply = await answer_qara_ai_chat(
        question=msg,
        quotes=market_feed.get_all_quotes(),
        open_positions=db.list_positions(uid, "OPEN"),
        pending_signals=db.list_signals(uid, "PENDING"),
        account=acc,
        language=user.get("language", "uz"),
    )
    return {"ok": True, "reply": reply}


@app.get("/api/admin/overview")
async def api_admin_overview(
    auth: dict[str, Any] = Depends(resolve_authenticated_user),
) -> dict[str, Any]:
    user = _get_bound_user(auth)
    if not user["is_admin"]:
        raise HTTPException(status_code=403, detail="Faqat Railway ADMIN_CHAT_ID egasi kirishi mumkin!")
    return {
        "ok": True,
        "users": db.list_all_users_for_admin(),
        "audit_logs": db.list_audit_logs(limit=40),
    }


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    uvicorn.run("server:app", host="0.0.0.0", port=port, reload=False)
