"""
QARA AI TRADER — O'zimizning GitHub Actions Windows MT5 Worker Dvigateli (100% Bepul, MetaApi'siz!).
Ushbu skript GitHub'ning rasmiy bepul `windows-latest` (16 GB RAM) virtual mashinasida ishlaydi:
1) Railway'dagi Qara AI serveringizga `CONNECTOR_TOKEN` orqali xavfsiz TLS bilan ulanadi.
2) Mini App / Botda kiritgan Exness (yoki istalgan broker) MT5 Login, Parol va Serveringizni oladi.
3) Rasmiy `MetaTrader5` Python kutubxonasi yordamida Exness MT5 hisobingizga kiradi.
4) Har 2 soniyada MT5 balans/equity holatini Mini App'ga yuboradi va siz «✅ Tasdiqlash» bosgan
   bitimlarni (OPEN / CLOSE / BREAKEVEN) bir zumda telefoningizdagi MT5 ilovasida bajaradi!
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any

import httpx

try:
    import MetaTrader5 as mt5
except ImportError:
    mt5 = None


SERVER_URL = os.getenv("QARA_SERVER_URL", "").strip().rstrip("/")
CONNECTOR_TOKEN = os.getenv("QARA_CONNECTOR_TOKEN", "").strip()
MT5_TERMINAL_PATH = os.getenv("MT5_TERMINAL_PATH", "").strip()
MAX_RUNTIME_SEC = int(os.getenv("MAX_RUNTIME_SEC", str(5 * 3600 + 40 * 60)))  # ~5s 40m per job


def _connect_mt5_account(login: str, password: str, server: str) -> bool:
    if mt5 is None:
        print("[ERROR] MetaTrader5 paketi topilmadi (faqat Windows muhitida ishlaydi).")
        return False

    init_kwargs: dict[str, Any] = {}
    if MT5_TERMINAL_PATH and os.path.exists(MT5_TERMINAL_PATH):
        init_kwargs["path"] = MT5_TERMINAL_PATH

    if login and password and server and login.isdigit():
        ok = mt5.initialize(
            login=int(login),
            password=password,
            server=server,
            timeout=30000,
            **init_kwargs,
        )
        if ok:
            print(f"[OK] MT5 ulandi: Login={login}, Server={server}")
            return True
        print(f"[WARN] MT5 ulanish xatosi: {mt5.last_error()}")
    return False


def _execute_command(cmd: dict[str, Any]) -> tuple[bool, str, float | None, str]:
    action = cmd["action"].upper()
    symbol = cmd["symbol"]
    side = cmd["side"].upper()
    volume = float(cmd["lot_size"])
    sl = float(cmd["stop_loss"])
    tp = float(cmd["take_profit"])

    if action == "OPEN":
        if not mt5.symbol_select(symbol, True):
            return False, "", None, f"Simvol topilmadi: {symbol}"
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            return False, "", None, f"Kotirovka yo'q: {symbol}"

        is_buy = side == "BUY"
        price = tick.ask if is_buy else tick.bid
        order_type = mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL

        req = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "sl": sl,
            "tp": tp,
            "deviation": 30,
            "magic": 202609,
            "comment": cmd.get("comment") or "QARA_AI",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        res = mt5.order_send(req)
        if res and res.retcode == mt5.TRADE_RETCODE_DONE:
            return True, str(res.order), float(res.price or price), ""
        # Ba'zi brokerlar FOK filling talab qiladi
        req["type_filling"] = mt5.ORDER_FILLING_FOK
        res2 = mt5.order_send(req)
        if res2 and res2.retcode == mt5.TRADE_RETCODE_DONE:
            return True, str(res2.order), float(res2.price or price), ""
        err = f"{res2.retcode}: {res2.comment}" if res2 else str(mt5.last_error())
        return False, "", None, err

    if action == "CLOSE":
        ext_ticket = str(cmd.get("external_ticket") or "").strip()
        positions = mt5.positions_get(ticket=int(ext_ticket)) if ext_ticket.isdigit() else mt5.positions_get(symbol=symbol)
        if not positions:
            return True, ext_ticket, None, "Allaqachon yopilgan"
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
            "deviation": 30,
            "magic": 202609,
            "comment": "QARA_CLOSE",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        res = mt5.order_send(req)
        if res and res.retcode == mt5.TRADE_RETCODE_DONE:
            return True, str(pos.ticket), float(res.price or price), ""
        return False, "", None, "Close xatosi"

    if action == "BREAKEVEN":
        ext_ticket = str(cmd.get("external_ticket") or "").strip()
        positions = mt5.positions_get(ticket=int(ext_ticket)) if ext_ticket.isdigit() else mt5.positions_get(symbol=symbol)
        if not positions:
            return False, "", None, "Pozitsiya topilmadi"
        pos = positions[0]
        req = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": pos.ticket,
            "symbol": pos.symbol,
            "sl": float(pos.price_open),
            "tp": float(pos.tp),
        }
        res = mt5.order_send(req)
        if res and res.retcode == mt5.TRADE_RETCODE_DONE:
            return True, str(pos.ticket), None, ""
        return False, "", None, "SLTP xatosi"

    return False, "", None, f"Noma'lum amal: {action}"


def main() -> int:
    if not SERVER_URL or not CONNECTOR_TOKEN:
        print("QARA_SERVER_URL va QARA_CONNECTOR_TOKEN muhit o'zgaruvchilari kerak!")
        return 1

    start_ts = time.time()
    connected_login = ""
    headers = {"X-Connector-Token": CONNECTOR_TOKEN, "Content-Type": "application/json"}

    print(f"[START] QARA AI MT5 Worker -> {SERVER_URL}")
    with httpx.Client(timeout=12.0, headers=headers) as client:
        while (time.time() - start_ts) < MAX_RUNTIME_SEC:
            try:
                hb_payload: dict[str, Any] = {"node_source": "github_actions"}
                if connected_login and mt5 is not None:
                    info = mt5.account_info()
                    if info is not None:
                        hb_payload.update(
                            {
                                "login": str(info.login),
                                "server": str(info.server),
                                "currency": str(info.currency),
                                "balance": float(info.balance),
                                "equity": float(info.equity),
                                "floating_pnl": float(info.profit),
                                "used_margin": float(info.margin),
                                "free_margin": float(info.margin_free),
                            }
                        )

                resp = client.post(f"{SERVER_URL}/api/connector/poll", json=hb_payload)
                if resp.status_code == 200:
                    data = resp.json()
                    creds = data.get("credentials") or {}
                    target_login = str(creds.get("login") or "").strip()
                    target_pass = str(creds.get("password") or "")
                    target_srv = str(creds.get("server") or "").strip()

                    # Agar foydalanuvchi Mini App'da yangi MT5 hisob kiritgan bo'lsa, avtomatik ulanamiz!
                    if target_login and target_pass and target_srv and target_login != connected_login:
                        if _connect_mt5_account(target_login, target_pass, target_srv):
                            connected_login = target_login

                    for cmd in data.get("commands") or []:
                        if not connected_login:
                            client.post(
                                f"{SERVER_URL}/api/connector/ack",
                                json={
                                    "command_id": cmd["id"],
                                    "success": False,
                                    "error_msg": "MT5 hisob hali ulanmagan (Login/Parol/Server tekshiring)",
                                },
                            )
                            continue

                        ok, ext_id, fill_p, err = _execute_command(cmd)
                        client.post(
                            f"{SERVER_URL}/api/connector/ack",
                            json={
                                "command_id": cmd["id"],
                                "success": ok,
                                "external_ticket": ext_id,
                                "fill_price": fill_p,
                                "error_msg": err,
                            },
                        )
            except Exception as exc:
                print(f"[LOOP WARN] {exc}")

            time.sleep(2.0)

    if mt5 is not None:
        mt5.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
