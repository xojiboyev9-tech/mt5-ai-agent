"""
Windows VPS uchun ixtiyoriy MT5 Terminal ko'prigi (Bridge).
Agar keyinchalik MetaApi o'rniga o'z Windows VPS serveringizda rasmiy MetaTrader 5
terminalini ishga tushirsangiz, ushbu faylni Windows serverda ishga tushiring:

    pip install MetaTrader5 fastapi uvicorn
    python mt5_windows_bridge.py

So'ng asosiy AI Agent sozlamasida:
    BROKER_MODE=mt5_bridge
    MT5_BRIDGE_URL=http://<WINDOWS_VPS_IP>:8090
    MT5_BRIDGE_SECRET=change-me-secret
qilib qo'yasiz — telefon va Telegram orqali tasdiqlangan bitimlar to'g'ridan-to'g'ri MT5 da ochiladi!
"""

from __future__ import annotations

import os
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

try:
    import MetaTrader5 as mt5  # Faqat Windows da mavjud
except ImportError:
    mt5 = None

BRIDGE_SECRET = os.getenv("MT5_BRIDGE_SECRET", "change-me-secret")
app = FastAPI(title="MT5 Windows Terminal Bridge")


def verify_secret(x_bridge_secret: str = Header(default="")) -> None:
    if BRIDGE_SECRET and x_bridge_secret != BRIDGE_SECRET:
        raise HTTPException(status_code=401, detail="Noto'g'ri Bridge Secret")
    if mt5 is None:
        raise HTTPException(
            status_code=503,
            detail="MetaTrader5 Python paketi faqat Windows muhitida ishlaydi.",
        )
    if not mt5.initialize():
        raise HTTPException(status_code=500, detail=f"MT5 initialize xatosi: {mt5.last_error()}")


class OrderPayload(BaseModel):
    symbol: str
    side: str  # BUY | SELL
    volume: float
    sl: float
    tp: float
    comment: str = "AI_AGENT"


@app.get("/account")
def get_account(x_bridge_secret: str = Header(default="")):
    verify_secret(x_bridge_secret)
    info = mt5.account_info()
    if info is None:
        raise HTTPException(status_code=500, detail="MT5 hisob ma'lumotlari olinmadi")
    return {
        "login": info.login,
        "server": info.server,
        "currency": info.currency,
        "balance": info.balance,
        "equity": info.equity,
        "profit": info.profit,
        "margin": info.margin,
        "margin_free": info.margin_free,
    }


@app.post("/order")
def open_order(payload: OrderPayload, x_bridge_secret: str = Header(default="")):
    verify_secret(x_bridge_secret)
    mt5.symbol_select(payload.symbol, True)
    tick = mt5.symbol_info_tick(payload.symbol)
    if tick is None:
        raise HTTPException(status_code=404, detail=f"Simvol topilmadi: {payload.symbol}")

    is_buy = payload.side.upper() == "BUY"
    price = tick.ask if is_buy else tick.bid
    order_type = mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL

    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": payload.symbol,
        "volume": float(payload.volume),
        "type": order_type,
        "price": price,
        "sl": float(payload.sl),
        "tp": float(payload.tp),
        "deviation": 25,
        "magic": 202605,
        "comment": payload.comment,
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }
    res = mt5.order_send(request)
    if res is None or res.retcode != mt5.TRADE_RETCODE_DONE:
        code = res.retcode if res else -1
        comment = res.comment if res else str(mt5.last_error())
        raise HTTPException(status_code=400, detail=f"Order xatosi ({code}): {comment}")

    return {"ok": True, "ticket": res.order, "price": res.price}


@app.post("/close/{ticket}")
def close_order(ticket: int, x_bridge_secret: str = Header(default="")):
    verify_secret(x_bridge_secret)
    positions = mt5.positions_get(ticket=ticket)
    if not positions:
        raise HTTPException(status_code=404, detail=f"Pozitsiya #{ticket} topilmadi")

    pos = positions[0]
    tick = mt5.symbol_info_tick(pos.symbol)
    close_type = mt5.ORDER_TYPE_SELL if pos.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY
    price = tick.bid if pos.type == mt5.ORDER_TYPE_BUY else tick.ask

    req = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": pos.symbol,
        "volume": pos.volume,
        "type": close_type,
        "position": pos.ticket,
        "price": price,
        "deviation": 25,
        "magic": 202605,
        "comment": "AI_CLOSE",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }
    res = mt5.order_send(req)
    if res is None or res.retcode != mt5.TRADE_RETCODE_DONE:
        raise HTTPException(status_code=400, detail="Yopishda xatolik yuz berdi")
    return {"ok": True, "closed_ticket": ticket}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("BRIDGE_PORT", "8090")))
