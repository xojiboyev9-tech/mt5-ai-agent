"""
MT5 AI Trading Agent — Broker ijro adapteri (Execution Layer).
3 xil ulanish rejimini qo'llab-quvvatlaydi:
1. `simulator`  — Hozirgi Demo/Simulyator rejimi (real kotirovkalar ustida SL/TP va PnL bilan ishlaydi).
2. `metaapi`    — MetaApi.cloud REST API (Kompyuter/Windows VPS shart emas, to'g'ridan-to'g'ri telefonda MT5 da ochiladi).
3. `mt5_bridge` — Windows VPS dagi rasmiy Python `MetaTrader5` ko'prigi (`mt5_windows_bridge.py`).

Muhim qoida: Agent O'ZI avtomatik bitim ochmaydi — faqat foydalanuvchi Telegram yoki Mini App orqali
"Tasdiqlash" tugmasini bosgandagina `execute_confirmed_signal()` chaqiriladi!
"""

from __future__ import annotations

import os
from typing import Any

import httpx

import database as db
from market_data import calculate_pnl_usd, market_feed


class BrokerAdapter:
    async def get_account_summary(self) -> dict[str, Any]:
        settings = db.get_all_settings()
        mode = settings["broker_mode"]

        if mode == "metaapi":
            remote = await self._metaapi_account_info()
            if remote:
                return remote
        elif mode == "mt5_bridge":
            remote = await self._bridge_account_info()
            if remote:
                return remote

        # Simulator hisob-kitobi
        open_positions = db.list_positions(status="OPEN")
        floating_pnl = round(sum(p["pnl"] for p in open_positions), 2)
        balance = round(settings["demo_balance"], 2)
        equity = round(balance + floating_pnl, 2)
        used_margin = round(sum(p["lot_size"] * 250.0 for p in open_positions), 2)
        free_margin = round(max(0.0, equity - used_margin), 2)
        stats = db.get_performance_stats()

        return {
            "mode": "simulator",
            "mode_label": "Demo Simulyator (MT5 tayyor)",
            "connected": True,
            "server": "MT5-AI-DemoServer",
            "currency": "USD",
            "balance": balance,
            "initial_balance": settings["initial_balance"],
            "equity": equity,
            "floating_pnl": floating_pnl,
            "used_margin": used_margin,
            "free_margin": free_margin,
            "open_positions_count": len(open_positions),
            "win_rate": stats["win_rate"],
            "realized_pnl": stats["realized_pnl"],
            "total_closed": stats["total_closed"],
        }

    async def execute_confirmed_signal(
        self,
        signal_id: int,
        custom_lot: float | None = None,
    ) -> dict[str, Any]:
        sig = db.get_signal(signal_id)
        if not sig:
            raise ValueError(f"Signal #{signal_id} topilmadi.")
        if sig["status"] != "PENDING":
            raise ValueError(
                f"Signal #{signal_id} allaqachon '{sig['status']}' holatida (qayta ochilmaydi)."
            )

        lot_size = round(float(custom_lot if custom_lot is not None else sig["lot_size"]), 2)
        if lot_size <= 0:
            raise ValueError("Lot hajmi 0 dan katta bo'lishi shart.")

        symbol = sig["symbol"]
        side = sig["side"].upper()
        quote = market_feed.get_quote(symbol)
        fill_price = quote["ask"] if side == "BUY" else quote["bid"]

        # SL va TP masofasini joriy bozor narxiga moslab saqlaymiz (agar narx biroz siljigan bo'lsa)
        orig_sl_dist = abs(sig["entry_price"] - sig["stop_loss"])
        orig_tp_dist = abs(sig["take_profit"] - sig["entry_price"])
        digits = quote["digits"]
        if side == "BUY":
            stop_loss = round(fill_price - orig_sl_dist, digits)
            take_profit = round(fill_price + orig_tp_dist, digits)
        else:
            stop_loss = round(fill_price + orig_sl_dist, digits)
            take_profit = round(fill_price - orig_tp_dist, digits)

        mode = db.get_setting("broker_mode", "simulator")
        suffix = db.get_setting("mt5_symbol_suffix", "").strip()
        broker_symbol = f"{symbol}{suffix}" if suffix and not symbol.endswith(suffix) else symbol
        external_id: str | None = None

        if mode == "metaapi":
            external_id = await self._metaapi_open_order(
                symbol=broker_symbol,
                side=side,
                lot_size=lot_size,
                stop_loss=stop_loss,
                take_profit=take_profit,
                comment=f"AI_SIG_{signal_id}",
            )
        elif mode == "mt5_bridge":
            external_id = await self._bridge_open_order(
                symbol=broker_symbol,
                side=side,
                lot_size=lot_size,
                stop_loss=stop_loss,
                take_profit=take_profit,
                comment=f"AI_SIG_{signal_id}",
            )

        pos = db.insert_position(
            {
                "external_id": external_id,
                "signal_id": signal_id,
                "symbol": symbol,
                "side": side,
                "lot_size": lot_size,
                "open_price": fill_price,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
            }
        )
        updated_sig = db.mark_signal_status(
            signal_id=signal_id,
            status="EXECUTED",
            position_ticket=pos["ticket"],
        )
        return {"position": pos, "signal": updated_sig, "broker_mode": mode}

    async def close_position(self, ticket: int, reason: str = "MANUAL") -> dict[str, Any]:
        pos = db.get_position(ticket)
        if not pos or pos["status"] != "OPEN":
            raise ValueError(f"Ochiq bitim #{ticket} topilmadi.")

        mode = db.get_setting("broker_mode", "simulator")
        if mode == "metaapi" and pos.get("external_id"):
            await self._metaapi_close_position(pos["external_id"])
        elif mode == "mt5_bridge" and pos.get("external_id"):
            await self._bridge_close_position(pos["external_id"])

        quote = market_feed.get_quote(pos["symbol"])
        close_price = quote["bid"] if pos["side"] == "BUY" else quote["ask"]
        pnl = calculate_pnl_usd(
            symbol=pos["symbol"],
            side=pos["side"],
            lot_size=pos["lot_size"],
            open_price=pos["open_price"],
            current_price=close_price,
        )
        closed = db.close_position_db(
            ticket=ticket,
            close_price=close_price,
            pnl=pnl,
            reason=reason,
        )
        if not closed:
            raise ValueError(f"Bitim #{ticket} allaqachon yopilgan.")
        return closed

    async def move_to_breakeven(self, ticket: int) -> dict[str, Any]:
        pos = db.get_position(ticket)
        if not pos or pos["status"] != "OPEN":
            raise ValueError(f"Ochiq bitim #{ticket} topilmadi.")
        updated = db.update_position_sl_tp(
            ticket=ticket,
            stop_loss=pos["open_price"],
            take_profit=pos["take_profit"],
        )
        if not updated:
            raise ValueError("Bitim yangilanmadi.")
        return updated

    def refresh_simulator_positions(self) -> list[dict[str, Any]]:
        """Har bir narx yangilanishida ochiq bitimlarning PnL va SL/TP urilishini tekshiradi."""
        closed_events: list[dict[str, Any]] = []
        open_positions = db.list_positions(status="OPEN")
        for pos in open_positions:
            quote = market_feed.get_quote(pos["symbol"])
            mark_price = quote["bid"] if pos["side"] == "BUY" else quote["ask"]
            pnl = calculate_pnl_usd(
                symbol=pos["symbol"],
                side=pos["side"],
                lot_size=pos["lot_size"],
                open_price=pos["open_price"],
                current_price=mark_price,
            )

            hit_sl = (
                mark_price <= pos["stop_loss"]
                if pos["side"] == "BUY"
                else mark_price >= pos["stop_loss"]
            )
            hit_tp = (
                mark_price >= pos["take_profit"]
                if pos["side"] == "BUY"
                else mark_price <= pos["take_profit"]
            )

            if hit_tp:
                closed = db.close_position_db(
                    ticket=pos["ticket"],
                    close_price=pos["take_profit"],
                    pnl=calculate_pnl_usd(
                        pos["symbol"],
                        pos["side"],
                        pos["lot_size"],
                        pos["open_price"],
                        pos["take_profit"],
                    ),
                    reason="TAKE_PROFIT",
                )
                if closed:
                    closed_events.append(closed)
            elif hit_sl:
                closed = db.close_position_db(
                    ticket=pos["ticket"],
                    close_price=pos["stop_loss"],
                    pnl=calculate_pnl_usd(
                        pos["symbol"],
                        pos["side"],
                        pos["lot_size"],
                        pos["open_price"],
                        pos["stop_loss"],
                    ),
                    reason="STOP_LOSS",
                )
                if closed:
                    closed_events.append(closed)
            else:
                db.update_open_position_price(pos["ticket"], mark_price, pnl)

        return closed_events

    # ------------------------------------------------------------------
    # MetaApi.cloud REST integratsiyasi (Kompyutersiz Real/Demo MT5 uchun)
    # ------------------------------------------------------------------
    def _metaapi_base(self) -> tuple[str, str, str]:
        token = db.get_setting("metaapi_token") or os.getenv("METAAPI_TOKEN", "")
        acc_id = db.get_setting("metaapi_account_id") or os.getenv("METAAPI_ACCOUNT_ID", "")
        region = os.getenv("METAAPI_REGION", "new-york")
        url = f"https://mt-client-api-v1.{region}.agiliumtrade.ai/users/current/accounts/{acc_id}"
        return url, token, acc_id

    async def provision_mt5_account_via_metaapi(
        self,
        login: str,
        password: str,
        server: str,
        account_name: str = "Exness MT5 Demo",
        metaapi_token: str | None = None,
        symbol_suffix: str = "",
    ) -> dict[str, Any]:
        """
        Exness (yoki istalgan broker) MT5 Demo/Real hisobini Login + Parol + Server orqali
        avtomatik ravishda MetaApi bulutiga qo'shadi, deploy qiladi va tizimga ulaydi.
        """
        import uuid

        token = (metaapi_token or db.get_setting("metaapi_token") or os.getenv("METAAPI_TOKEN", "")).strip()
        if not token:
            raise ValueError(
                "MetaApi API Token topilmadi! Kompyutersiz Exness MT5 ulash uchun "
                "app.metaapi.cloud saytidan bepul token olib kiriting (yoki Windows VPS Bridge ishlating)."
            )

        prov_base = "https://mt-provisioning-api-v1.agiliumtrade.agiliumtrade.ai/users/current/accounts"
        headers = {
            "auth-token": token,
            "Content-Type": "application/json",
        }

        async with httpx.AsyncClient(timeout=20.0) as client:
            # 1. Avval xuddi shu login va server allaqachon ulangan-ulanmaganini tekshiramiz
            existing_id: str | None = None
            list_resp = await client.get(prov_base, headers={"auth-token": token})
            if list_resp.status_code == 401:
                raise ValueError("MetaApi Token xato yoki muddati tugagan!")
            if list_resp.status_code == 200:
                items = list_resp.json()
                if isinstance(items, list):
                    for item in items:
                        if str(item.get("login")) == str(login).strip() and str(item.get("server")) == str(server).strip():
                            existing_id = str(item.get("_id") or item.get("id"))
                            break

            # 2. Agar yo'q bo'lsa, yangi MT5 hisob qo'shamiz
            if not existing_id:
                tx_id = uuid.uuid4().hex
                create_resp = await client.post(
                    prov_base,
                    headers={**headers, "transaction-id": tx_id},
                    json={
                        "name": account_name or f"MT5 {login}",
                        "type": "cloud",
                        "login": str(login).strip(),
                        "password": password,
                        "server": str(server).strip(),
                        "platform": "mt5",
                        "magic": 202605,
                    },
                )
                if create_resp.status_code not in (200, 201, 202):
                    err_msg = create_resp.text
                    try:
                        err_msg = create_resp.json().get("message", err_msg)
                    except Exception:
                        pass
                    raise ValueError(f"Exness/MT5 hisobni ulashda xatolik: {err_msg}")
                existing_id = str(create_resp.json().get("id"))

            # 3. Hisobni bulutda ishga tushiramiz (deploy)
            await client.post(f"{prov_base}/{existing_id}/deploy", headers={"auth-token": token})

        # 4. Sozlamalarga saqlaymiz (parolni bazada ochiq saqlamaymiz!)
        db.update_settings(
            {
                "broker_mode": "metaapi",
                "metaapi_token": token,
                "metaapi_account_id": existing_id,
                "mt5_login": str(login).strip(),
                "mt5_server": str(server).strip(),
                "mt5_account_name": account_name or f"MT5 {login}",
                "mt5_symbol_suffix": symbol_suffix.strip(),
            }
        )
        return {
            "account_id": existing_id,
            "login": str(login).strip(),
            "server": str(server).strip(),
            "account_name": account_name,
            "symbol_suffix": symbol_suffix.strip(),
        }

    async def _metaapi_account_info(self) -> dict[str, Any] | None:
        base_url, token, acc_id = self._metaapi_base()
        if not token or not acc_id:
            return None
        saved_server = db.get_setting("mt5_server", "MT5-Cloud")
        saved_login = db.get_setting("mt5_login", "")
        label_suffix = f" ({saved_login})" if saved_login else ""
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                r = await client.get(
                    f"{base_url}/account-information",
                    headers={"auth-token": token},
                )
                if r.status_code == 200:
                    info = r.json()
                    stats = db.get_performance_stats()
                    srv = info.get("server", saved_server)
                    return {
                        "mode": "metaapi",
                        "mode_label": f"{srv}{label_suffix}",
                        "connected": True,
                        "server": srv,
                        "currency": info.get("currency", "USD"),
                        "balance": round(float(info.get("balance", 0)), 2),
                        "initial_balance": round(float(info.get("balance", 0)), 2),
                        "equity": round(float(info.get("equity", 0)), 2),
                        "floating_pnl": round(
                            float(info.get("equity", 0)) - float(info.get("balance", 0)), 2
                        ),
                        "used_margin": round(float(info.get("margin", 0)), 2),
                        "free_margin": round(float(info.get("freeMargin", 0)), 2),
                        "open_positions_count": stats["open_count"],
                        "win_rate": stats["win_rate"],
                        "realized_pnl": stats["realized_pnl"],
                        "total_closed": stats["total_closed"],
                    }
        except Exception:
            return None
        return None

    async def _metaapi_open_order(
        self,
        symbol: str,
        side: str,
        lot_size: float,
        stop_loss: float,
        take_profit: float,
        comment: str,
    ) -> str:
        base_url, token, acc_id = self._metaapi_base()
        if not token or not acc_id:
            raise ValueError("MetaApi token yoki Account ID kiritilmagan! Sozlamalarni tekshiring.")
        action_type = "ORDER_TYPE_BUY" if side == "BUY" else "ORDER_TYPE_SELL"
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(
                f"{base_url}/trade",
                headers={"auth-token": token},
                json={
                    "actionType": action_type,
                    "symbol": symbol,
                    "volume": lot_size,
                    "stopLoss": stop_loss,
                    "takeProfit": take_profit,
                    "comment": comment,
                },
            )
            data = r.json()
            if r.status_code != 200 or data.get("numericCode", 10009) not in (0, 10008, 10009):
                raise ValueError(f"MT5 MetaApi xatosi: {data.get('message', r.text)}")
            return str(data.get("positionId") or data.get("orderId") or "")

    async def _metaapi_close_position(self, position_id: str) -> None:
        base_url, token, acc_id = self._metaapi_base()
        if not token or not acc_id:
            return
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"{base_url}/trade",
                headers={"auth-token": token},
                json={"actionType": "POSITION_CLOSE_ID", "positionId": str(position_id)},
            )

    # ------------------------------------------------------------------
    # Windows VPS rasmiy MetaTrader5 Bridge integratsiyasi
    # ------------------------------------------------------------------
    async def _bridge_account_info(self) -> dict[str, Any] | None:
        url = db.get_setting("mt5_bridge_url", "http://127.0.0.1:8090").rstrip("/")
        secret = db.get_setting("mt5_bridge_secret", "")
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                r = await client.get(f"{url}/account", headers={"X-Bridge-Secret": secret})
                if r.status_code == 200:
                    info = r.json()
                    stats = db.get_performance_stats()
                    return {
                        "mode": "mt5_bridge",
                        "mode_label": "MT5 Terminal (VPS Bridge)",
                        "connected": True,
                        "server": info.get("server", "MT5-VPS"),
                        "currency": info.get("currency", "USD"),
                        "balance": round(float(info.get("balance", 0)), 2),
                        "initial_balance": round(float(info.get("balance", 0)), 2),
                        "equity": round(float(info.get("equity", 0)), 2),
                        "floating_pnl": round(float(info.get("profit", 0)), 2),
                        "used_margin": round(float(info.get("margin", 0)), 2),
                        "free_margin": round(float(info.get("margin_free", 0)), 2),
                        "open_positions_count": stats["open_count"],
                        "win_rate": stats["win_rate"],
                        "realized_pnl": stats["realized_pnl"],
                        "total_closed": stats["total_closed"],
                    }
        except Exception:
            return None
        return None

    async def _bridge_open_order(
        self,
        symbol: str,
        side: str,
        lot_size: float,
        stop_loss: float,
        take_profit: float,
        comment: str,
    ) -> str:
        url = db.get_setting("mt5_bridge_url", "http://127.0.0.1:8090").rstrip("/")
        secret = db.get_setting("mt5_bridge_secret", "")
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.post(
                f"{url}/order",
                headers={"X-Bridge-Secret": secret},
                json={
                    "symbol": symbol,
                    "side": side,
                    "volume": lot_size,
                    "sl": stop_loss,
                    "tp": take_profit,
                    "comment": comment,
                },
            )
            if r.status_code != 200:
                raise ValueError(f"MT5 Bridge xatosi: {r.text}")
            return str(r.json().get("ticket", ""))

    async def _bridge_close_position(self, external_ticket: str) -> None:
        url = db.get_setting("mt5_bridge_url", "http://127.0.0.1:8090").rstrip("/")
        secret = db.get_setting("mt5_bridge_secret", "")
        async with httpx.AsyncClient(timeout=8.0) as client:
            await client.post(
                f"{url}/close/{external_ticket}",
                headers={"X-Bridge-Secret": secret},
            )


broker = BrokerAdapter()
