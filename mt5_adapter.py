"""
QARA AI TRADER — Multi-User MT5 & Broker Execution Adapter.
Har bir Telegram foydalanuvchisi (`user_id = telegram_id`) o'zining shifrlangan
MT5 / Exness hisobiga (MetaApi Cloud yoki Windows VPS Bridge) yoki o'zining
shaxsiy $10,000 Demo Simulyator hisobiga ulanadi.

Xavfsizlik qoidasi:
1. Bitta foydalanuvchi hech qachon boshqa foydalanuvchining bitimini yoki signalini tasdiqlay/yopa olmaydi.
2. Kunlik maksimal zarar limiti (`max_daily_risk_percent`) oshsa, tizim foydalanuvchini himoya qilib ogohlantiradi.
3. Hech qachon avto-savdo ruxsatsiz ochilmaydi — faqat tasdiqlanganda ochiladi!
"""

from __future__ import annotations

import os
import uuid
from typing import Any

import httpx

import database as db
from market_data import calculate_pnl_usd, market_feed


class BrokerAdapter:
    async def get_account_summary(self, user_id: int) -> dict[str, Any]:
        user = db.get_user(user_id)
        mode = user["broker_mode"]

        if mode == "mt5_direct":
            node = db.get_mt5_node_status(user_id)
            stats = db.get_user_performance_stats(user_id)
            srv = (node["mt5_server"] if node else user.get("mt5_server")) or "MT5-Direct"
            lg = (node["mt5_login"] if node else user.get("mt5_login")) or ""
            is_online = bool(node and node.get("online"))
            bal = round(float(node["balance"]) if (node and node["balance"] > 0) else float(user["demo_balance"]), 2)
            eq = round(float(node["equity"]) if (node and node["equity"] > 0) else (bal + stats["floating_pnl"]), 2)
            fpnl = round(float(node["floating_pnl"]) if (node and is_online) else stats["floating_pnl"], 2)
            status_tag = "🟢 ONLINE" if is_online else "🟡 KUTILMOQDA"
            return {
                "mode": "mt5_direct",
                "mode_label": f"{srv} ({lg}) • {status_tag}",
                "connected": is_online,
                "node_online": is_online,
                "server": srv,
                "login": lg,
                "currency": (node.get("currency") if node else "USD") or "USD",
                "balance": bal,
                "initial_balance": bal,
                "equity": eq,
                "floating_pnl": fpnl,
                "used_margin": round(float(node.get("used_margin", 0.0)) if node else 0.0, 2),
                "free_margin": round(float(node.get("free_margin", eq)) if node else eq, 2),
                "open_positions_count": stats["open_count"],
                "win_rate": stats["win_rate"],
                "profit_factor": stats["profit_factor"],
                "realized_pnl": stats["realized_pnl"],
                "daily_pnl": stats["daily_pnl"],
                "drawdown_pct": stats["drawdown_pct"],
                "total_closed": stats["total_closed"],
            }
        elif mode == "metaapi":
            remote = await self._metaapi_account_info(user_id, user)
            if remote:
                return remote
        elif mode == "mt5_bridge":
            remote = await self._bridge_account_info(user_id, user)
            if remote:
                return remote

        open_positions = db.list_positions(user_id=user_id, status="OPEN")
        floating_pnl = round(sum(p["pnl"] for p in open_positions), 2)
        balance = round(float(user["demo_balance"]), 2)
        equity = round(balance + floating_pnl, 2)
        used_margin = round(sum(p["lot_size"] * 250.0 for p in open_positions), 2)
        free_margin = round(max(0.0, equity - used_margin), 2)
        stats = db.get_user_performance_stats(user_id)

        return {
            "mode": "simulator",
            "mode_label": "Qara AI Demo ($10K)",
            "connected": True,
            "server": "QaraAI-SimServer",
            "login": str(user_id),
            "currency": "USD",
            "balance": balance,
            "initial_balance": float(user["initial_balance"]),
            "equity": equity,
            "floating_pnl": floating_pnl,
            "used_margin": used_margin,
            "free_margin": free_margin,
            "open_positions_count": len(open_positions),
            "win_rate": stats["win_rate"],
            "profit_factor": stats["profit_factor"],
            "realized_pnl": stats["realized_pnl"],
            "daily_pnl": stats["daily_pnl"],
            "drawdown_pct": stats["drawdown_pct"],
            "total_closed": stats["total_closed"],
        }

    async def execute_confirmed_signal(
        self,
        user_id: int,
        signal_id: int,
        custom_lot: float | None = None,
        tp_target: int = 2,
    ) -> dict[str, Any]:
        user = db.get_user(user_id)
        if user.get("is_blocked"):
            raise ValueError("Profilingiz bloklangan.")

        sig = db.get_signal(signal_id, user_id=user_id)
        if not sig:
            raise ValueError(f"Signal #{signal_id} topilmadi yoki sizga tegishli emas.")
        if sig["status"] != "PENDING":
            raise ValueError(f"Signal #{signal_id} allaqachon '{sig['status']}' holatida.")

        # Kunlik maksimal risk nazorati (Daily Drawdown Guard)
        stats = db.get_user_performance_stats(user_id)
        acc = await self.get_account_summary(user_id)
        max_daily_loss = acc["balance"] * (float(user.get("max_daily_risk_percent", 4.0)) / 100.0)
        if stats["daily_pnl"] <= -abs(max_daily_loss):
            raise ValueError(
                f"🛑 Kunlik maksimal zarar limiti (-${max_daily_loss:.2f}) ga yetdingiz! "
                "Kapitalingizni himoya qilish uchun bugungi savdolar to'xtatildi."
            )

        lot_size = round(float(custom_lot if custom_lot is not None else sig["lot_size"]), 2)
        if lot_size <= 0 or lot_size > 50:
            raise ValueError("Lot hajmi 0.01 va 50.0 oralig'ida bo'lishi shart.")

        symbol = sig["symbol"]
        side = sig["side"].upper()
        await market_feed.refresh_realtime_spot_quotes()
        quote = market_feed.get_quote(symbol)
        fill_price = quote["ask"] if side == "BUY" else quote["bid"]

        orig_sl_dist = abs(sig["entry_price"] - sig["stop_loss"])
        digits = quote["digits"]
        if side == "BUY":
            stop_loss = round(fill_price - orig_sl_dist, digits)
            tp1 = round(fill_price + orig_sl_dist * 1.5, digits)
            tp2 = round(fill_price + orig_sl_dist * 2.5, digits)
            tp3 = round(fill_price + orig_sl_dist * 3.8, digits)
        else:
            stop_loss = round(fill_price + orig_sl_dist, digits)
            tp1 = round(fill_price - orig_sl_dist * 1.5, digits)
            tp2 = round(fill_price - orig_sl_dist * 2.5, digits)
            tp3 = round(fill_price - orig_sl_dist * 3.8, digits)

        chosen_tp = tp1 if tp_target == 1 else (tp3 if tp_target == 3 else tp2)

        mode = user["broker_mode"]
        suffix = (user.get("mt5_symbol_suffix") or "").strip()
        broker_symbol = f"{symbol}{suffix}" if suffix and not symbol.endswith(suffix) else symbol
        external_id: str | None = None

        if mode == "metaapi":
            external_id = await self._metaapi_open_order(
                user_id=user_id,
                symbol=broker_symbol,
                side=side,
                lot_size=lot_size,
                stop_loss=stop_loss,
                take_profit=chosen_tp,
                comment=f"QARA_SIG_{signal_id}",
            )
        elif mode == "mt5_bridge":
            external_id = await self._bridge_open_order(
                user_id=user_id,
                symbol=broker_symbol,
                side=side,
                lot_size=lot_size,
                stop_loss=stop_loss,
                take_profit=chosen_tp,
                comment=f"QARA_SIG_{signal_id}",
            )

        pos = db.insert_position(
            user_id=user_id,
            data={
                "external_id": external_id,
                "signal_id": signal_id,
                "symbol": symbol,
                "strategy": sig.get("strategy", "SMC_ICT"),
                "side": side,
                "lot_size": lot_size,
                "open_price": fill_price,
                "stop_loss": stop_loss,
                "tp1": tp1,
                "tp2": tp2,
                "tp3": tp3,
                "take_profit": chosen_tp,
            },
        )

        # Agar o'zimizning Direct MT5 Connector (GitHub Actions / MQL5 EA) yoqilgan bo'lsa — buyruqni navbatga qo'yamiz!
        if mode == "mt5_direct":
            db.enqueue_mt5_command(
                user_id=user_id,
                cmd={
                    "action": "OPEN",
                    "position_ticket": pos["ticket"],
                    "symbol": broker_symbol,
                    "side": side,
                    "lot_size": lot_size,
                    "stop_loss": stop_loss,
                    "take_profit": chosen_tp,
                    "comment": f"QARA_SIG_{signal_id}",
                },
            )

        updated_sig = db.mark_signal_status(
            signal_id=signal_id,
            user_id=user_id,
            status="EXECUTED",
            position_ticket=pos["ticket"],
        )
        return {"position": pos, "signal": updated_sig, "broker_mode": mode}

    async def close_position(
        self, user_id: int, ticket: int, reason: str = "MANUAL"
    ) -> dict[str, Any]:
        pos = db.get_position(ticket, user_id=user_id)
        if not pos or pos["status"] != "OPEN":
            raise ValueError(f"Ochiq bitim #{ticket} topilmadi.")

        user = db.get_user(user_id)
        mode = user["broker_mode"]
        if mode == "mt5_direct":
            db.enqueue_mt5_command(
                user_id=user_id,
                cmd={
                    "action": "CLOSE",
                    "position_ticket": ticket,
                    "external_ticket": pos.get("external_id") or "",
                    "symbol": pos["symbol"],
                    "side": pos["side"],
                    "lot_size": pos["lot_size"],
                },
            )
        elif mode == "metaapi" and pos.get("external_id"):
            await self._metaapi_close_position(user_id, pos["external_id"])
        elif mode == "mt5_bridge" and pos.get("external_id"):
            await self._bridge_close_position(user_id, pos["external_id"])

        await market_feed.refresh_realtime_spot_quotes()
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

    async def move_to_breakeven(self, user_id: int, ticket: int) -> dict[str, Any]:
        pos = db.get_position(ticket, user_id=user_id)
        if not pos or pos["status"] != "OPEN":
            raise ValueError(f"Ochiq bitim #{ticket} topilmadi.")
        user = db.get_user(user_id)
        if user["broker_mode"] == "mt5_direct":
            db.enqueue_mt5_command(
                user_id=user_id,
                cmd={
                    "action": "BREAKEVEN",
                    "position_ticket": ticket,
                    "external_ticket": pos.get("external_id") or "",
                    "symbol": pos["symbol"],
                    "stop_loss": pos["open_price"],
                    "take_profit": pos["take_profit"],
                },
            )
        updated = db.update_position_sl_tp(
            ticket=ticket,
            user_id=user_id,
            stop_loss=pos["open_price"],
            take_profit=pos["take_profit"],
        )
        if not updated:
            raise ValueError("Bitim yangilanmadi.")
        return updated

    def refresh_all_open_positions(self) -> list[dict[str, Any]]:
        """Barcha foydalanuvchilarning ochiq pozitsiyalarini jonli Spot narxlar bo'yicha yangilaydi."""
        closed_events: list[dict[str, Any]] = []
        open_positions = db.list_positions(user_id=None, status="OPEN", limit=200)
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
    # MetaApi.cloud Shifrlangan Ulanish (Exness / MT5 Demo va Real)
    # ------------------------------------------------------------------
    def _metaapi_base(self, user_id: int) -> tuple[str, str, str]:
        sec = db.get_user_decrypted_secrets(user_id)
        token = sec["metaapi_token"]
        acc_id = sec["metaapi_account_id"]
        region = os.getenv("METAAPI_REGION", "new-york")
        url = f"https://mt-client-api-v1.{region}.agiliumtrade.ai/users/current/accounts/{acc_id}"
        return url, token, acc_id

    async def provision_mt5_account_via_metaapi(
        self,
        user_id: int,
        login: str,
        password: str,
        server: str,
        account_name: str = "Exness MT5",
        metaapi_token: str | None = None,
        symbol_suffix: str = "m",
    ) -> dict[str, Any]:
        sec = db.get_user_decrypted_secrets(user_id)
        token = (metaapi_token or sec["metaapi_token"]).strip()
        if not token:
            raise ValueError(
                "MetaApi API Token kiritilmagan! Kompyutersiz Exness/MT5 ulash uchun "
                "app.metaapi.cloud saytidan bepul token olib kiriting."
            )

        prov_base = "https://mt-provisioning-api-v1.agiliumtrade.agiliumtrade.ai/users/current/accounts"
        headers = {"auth-token": token, "Content-Type": "application/json"}

        async with httpx.AsyncClient(timeout=22.0) as client:
            existing_id: str | None = None
            list_resp = await client.get(prov_base, headers={"auth-token": token})
            if list_resp.status_code == 401:
                raise ValueError("MetaApi Token yaroqsiz yoki muddati tugagan!")
            if list_resp.status_code == 200 and isinstance(list_resp.json(), list):
                for item in list_resp.json():
                    if str(item.get("login")) == str(login).strip() and str(item.get("server")) == str(server).strip():
                        existing_id = str(item.get("_id") or item.get("id"))
                        break

            if not existing_id:
                create_resp = await client.post(
                    prov_base,
                    headers={**headers, "transaction-id": uuid.uuid4().hex},
                    json={
                        "name": account_name or f"MT5 {login}",
                        "type": "cloud",
                        "login": str(login).strip(),
                        "password": password,  # Parol bazamizda HECH QACHON saqlanmaydi, faqat TLS orqali MT5 ga uzatiladi
                        "server": str(server).strip(),
                        "platform": "mt5",
                        "magic": 202609,
                    },
                )
                if create_resp.status_code not in (200, 201, 202):
                    err = create_resp.text
                    try:
                        err = create_resp.json().get("message", err)
                    except Exception:
                        pass
                    raise ValueError(f"MT5 serverga ulanish xatosi: {err}")
                existing_id = str(create_resp.json().get("id"))

            await client.post(f"{prov_base}/{existing_id}/deploy", headers={"auth-token": token})

        db.update_user_settings(
            user_id,
            {
                "broker_mode": "metaapi",
                "metaapi_token": token,  # Fernet AES bilan shifrlanib saqlanadi!
                "metaapi_account_id": existing_id,
                "mt5_login": str(login).strip(),
                "mt5_server": str(server).strip(),
                "mt5_account_name": account_name,
                "mt5_symbol_suffix": symbol_suffix.strip(),
            },
        )
        db.log_audit(user_id, "MT5_ACCOUNT_CONNECTED", f"login={login} server={server}")
        return {
            "account_id": existing_id,
            "login": str(login).strip(),
            "server": str(server).strip(),
            "symbol_suffix": symbol_suffix.strip(),
        }

    async def _metaapi_account_info(
        self, user_id: int, user: dict[str, Any]
    ) -> dict[str, Any] | None:
        base_url, token, acc_id = self._metaapi_base(user_id)
        if not token or not acc_id:
            return None
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                r = await client.get(
                    f"{base_url}/account-information", headers={"auth-token": token}
                )
                if r.status_code == 200:
                    info = r.json()
                    stats = db.get_user_performance_stats(user_id)
                    srv = info.get("server", user.get("mt5_server") or "MT5-Cloud")
                    login_str = str(info.get("login") or user.get("mt5_login") or "")
                    bal = round(float(info.get("balance", 0)), 2)
                    eq = round(float(info.get("equity", 0)), 2)
                    return {
                        "mode": "metaapi",
                        "mode_label": f"{srv} ({login_str})",
                        "connected": True,
                        "server": srv,
                        "login": login_str,
                        "currency": info.get("currency", "USD"),
                        "balance": bal,
                        "initial_balance": bal,
                        "equity": eq,
                        "floating_pnl": round(eq - bal, 2),
                        "used_margin": round(float(info.get("margin", 0)), 2),
                        "free_margin": round(float(info.get("freeMargin", 0)), 2),
                        "open_positions_count": stats["open_count"],
                        "win_rate": stats["win_rate"],
                        "profit_factor": stats["profit_factor"],
                        "realized_pnl": stats["realized_pnl"],
                        "daily_pnl": stats["daily_pnl"],
                        "drawdown_pct": stats["drawdown_pct"],
                        "total_closed": stats["total_closed"],
                    }
        except Exception:
            return None
        return None

    async def _metaapi_open_order(
        self,
        user_id: int,
        symbol: str,
        side: str,
        lot_size: float,
        stop_loss: float,
        take_profit: float,
        comment: str,
    ) -> str:
        base_url, token, acc_id = self._metaapi_base(user_id)
        if not token or not acc_id:
            raise ValueError("MT5 Cloud (MetaApi) ulanmagan! Profil -> Hisob ulash bo'limiga kiring.")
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
                raise ValueError(f"MT5 Broker xatosi: {data.get('message', r.text)}")
            return str(data.get("positionId") or data.get("orderId") or "")

    async def _metaapi_close_position(self, user_id: int, position_id: str) -> None:
        base_url, token, acc_id = self._metaapi_base(user_id)
        if not token or not acc_id:
            return
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"{base_url}/trade",
                headers={"auth-token": token},
                json={"actionType": "POSITION_CLOSE_ID", "positionId": str(position_id)},
            )

    # ------------------------------------------------------------------
    # Windows VPS MT5 Bridge
    # ------------------------------------------------------------------
    async def _bridge_account_info(
        self, user_id: int, user: dict[str, Any]
    ) -> dict[str, Any] | None:
        sec = db.get_user_decrypted_secrets(user_id)
        url = (sec["mt5_bridge_url"] or "").rstrip("/")
        if not url:
            return None
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                r = await client.get(
                    f"{url}/account", headers={"X-Bridge-Secret": sec["mt5_bridge_secret"]}
                )
                if r.status_code == 200:
                    info = r.json()
                    stats = db.get_user_performance_stats(user_id)
                    bal = round(float(info.get("balance", 0)), 2)
                    eq = round(float(info.get("equity", 0)), 2)
                    return {
                        "mode": "mt5_bridge",
                        "mode_label": f"VPS MT5 ({info.get('login', '')})",
                        "connected": True,
                        "server": info.get("server", "MT5-VPS"),
                        "login": str(info.get("login", "")),
                        "currency": info.get("currency", "USD"),
                        "balance": bal,
                        "initial_balance": bal,
                        "equity": eq,
                        "floating_pnl": round(float(info.get("profit", 0)), 2),
                        "used_margin": round(float(info.get("margin", 0)), 2),
                        "free_margin": round(float(info.get("margin_free", 0)), 2),
                        "open_positions_count": stats["open_count"],
                        "win_rate": stats["win_rate"],
                        "profit_factor": stats["profit_factor"],
                        "realized_pnl": stats["realized_pnl"],
                        "daily_pnl": stats["daily_pnl"],
                        "drawdown_pct": stats["drawdown_pct"],
                        "total_closed": stats["total_closed"],
                    }
        except Exception:
            return None
        return None

    async def _bridge_open_order(
        self,
        user_id: int,
        symbol: str,
        side: str,
        lot_size: float,
        stop_loss: float,
        take_profit: float,
        comment: str,
    ) -> str:
        sec = db.get_user_decrypted_secrets(user_id)
        url = (sec["mt5_bridge_url"] or "").rstrip("/")
        if not url:
            raise ValueError("Windows VPS Bridge URL kiritilmagan!")
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.post(
                f"{url}/order",
                headers={"X-Bridge-Secret": sec["mt5_bridge_secret"]},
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
                raise ValueError(f"VPS Bridge xatosi: {r.text}")
            return str(r.json().get("ticket", ""))

    async def _bridge_close_position(self, user_id: int, external_ticket: str) -> None:
        sec = db.get_user_decrypted_secrets(user_id)
        url = (sec["mt5_bridge_url"] or "").rstrip("/")
        if not url:
            return
        async with httpx.AsyncClient(timeout=8.0) as client:
            await client.post(
                f"{url}/close/{external_ticket}",
                headers={"X-Bridge-Secret": sec["mt5_bridge_secret"]},
            )


broker = BrokerAdapter()
