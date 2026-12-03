"""
MT5 AI Trading Agent — Telegram Bot (aiogram 3).
Foydalanuvchiga:
1. `/start` — Mobil WebApp (Terminal) ochish tugmasi + tezkor buyruqlar menyusi
2. `/scan`  — Barcha tanlangan instrumentlarni (XAUUSD, EURUSD, GBPUSD, US30, NAS100) AI tahlil qilish
3. Har bir yangi signal uchun Inline tasdiqlash kartasi:
   [ ✅ Tasdiqlash va MT5 da ochish ]  [ ❌ Bekor qilish ]
4. `/positions` — Ochiq bitimlar ro'yxati va bir tugma bilan yopish / Breakeven (BE) ga o'tkazish
5. `/account` — Balans, Equity va Win-rate hisoboti
"""

from __future__ import annotations

import os
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

import database as db
from ai_engine import analyze_symbol, answer_trader_question
from market_data import INSTRUMENTS, market_feed
from mt5_adapter import broker

router = Router()


def format_signal_message(sig: dict[str, Any]) -> str:
    from datetime import datetime, timedelta, timezone

    tz_uz = timezone(timedelta(hours=5))
    now_uz = datetime.now(tz_uz).strftime("%H:%M:%S")
    side_emoji = "🟢 BUY (XARID)" if sig["side"] == "BUY" else "🔴 SELL (SOTUV)"
    ind = sig.get("indicators", {})
    quote = market_feed.get_quote(sig["symbol"])
    src_badge = "🟢 LIVE SPOT" if quote.get("source") == "live_spot" else "🟡 DEMO"
    return (
        f"🤖 <b>MT5 AI SIGNAL #{sig['id']}</b>  |  {src_badge}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📌 <b>Instrument:</b> <code>{sig['symbol']}</code> ({sig['timeframe']})\n"
        f"🕒 <b>Jonli vaqt:</b> <code>{now_uz}</code> (Spot: <code>{quote['bid']} / {quote['ask']}</code>)\n"
        f"🎯 <b>Yo'nalish:</b> <b>{side_emoji}</b>\n"
        f"🔥 <b>AI Ishonch:</b> <b>{sig['confidence']}%</b> ({sig['strategy']})\n\n"
        f"💵 <b>Kirish (Entry):</b> <code>{sig['entry_price']}</code>\n"
        f"🛡 <b>Stop Loss:</b> <code>{sig['stop_loss']}</code>\n"
        f"💰 <b>Take Profit:</b> <code>{sig['take_profit']}</code>\n"
        f"⚖️ <b>Risk / Reward:</b> <code>1 : {sig['risk_reward']}</code>\n"
        f"📦 <b>Tavsiya Lot:</b> <code>{sig['lot_size']} lot</code>\n\n"
        f"📊 <b>Indikatorlar:</b> RSI: <code>{ind.get('rsi14', '-')}</code> | "
        f"SMC: <code>{ind.get('smc_zone', '-')}</code>\n"
        f"🧠 <b>AI Tahlil:</b> <i>{sig['reasoning']}</i>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ <i>Faqat siz tasdiqlasangizgina MT5 da bitim ochiladi:</i>"
    )


def build_signal_keyboard(signal_id: int, lot_size: float, symbol: str = "XAUUSD") -> InlineKeyboardMarkup:
    webapp_url = os.getenv("WEBAPP_URL", "").strip()
    rows = [
        [
            InlineKeyboardButton(
                text=f"✅ Tasdiqlash ({lot_size} lot)",
                callback_data=f"sig_confirm:{signal_id}",
            ),
            InlineKeyboardButton(
                text="❌ Rad etish",
                callback_data=f"sig_reject:{signal_id}",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"🔄 Jonli narxda qayta tahlil ({symbol})",
                callback_data=f"sig_refresh:{symbol}",
            )
        ],
    ]
    if webapp_url.startswith("https://"):
        rows.append(
            [
                InlineKeyboardButton(
                    text="📱 Grafik va Lotni o'zgartirish (Mini App)",
                    web_app=WebAppInfo(url=webapp_url),
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _resolve_admin_chat_id() -> str:
    return (
        os.getenv("ADMIN_CHAT_ID", "").strip()
        or db.get_setting("admin_chat_id", "").strip()
    )


async def send_telegram_signal_alert(bot: Bot | None, sig: dict[str, Any]) -> None:
    admin_chat = _resolve_admin_chat_id()
    if not bot or not admin_chat:
        return
    try:
        await bot.send_message(
            chat_id=int(admin_chat),
            text=format_signal_message(sig),
            parse_mode=ParseMode.HTML,
            reply_markup=build_signal_keyboard(sig["id"], sig["lot_size"], sig["symbol"]),
        )
    except Exception:
        pass


async def send_telegram_close_alert(bot: Bot | None, pos: dict[str, Any]) -> None:
    admin_chat = _resolve_admin_chat_id()
    if not bot or not admin_chat:
        return
    pnl = pos["pnl"]
    icon = "✅ FOYDA" if pnl >= 0 else "🛑 ZARAR"
    try:
        await bot.send_message(
            chat_id=int(admin_chat),
            text=(
                f"{icon} — <b>MT5 Bitim #{pos['ticket']} yopildi!</b>\n"
                f"Instrument: <code>{pos['symbol']}</code> ({pos['side']} {pos['lot_size']} lot)\n"
                f"Sabab: <b>{pos.get('close_reason', 'MANUAL')}</b>\n"
                f"Yopilish narxi: <code>{pos.get('close_price')}</code>\n"
                f"Natija: <b>{pnl:+.2f} USD</b>"
            ),
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass


def _build_live_prices_text() -> tuple[str, InlineKeyboardMarkup]:
    from datetime import datetime, timedelta, timezone

    tz_uz = timezone(timedelta(hours=5))
    now_uz = datetime.now(tz_uz).strftime("%H:%M:%S")
    lines = [
        f"📡 <b>JONLI SPOT KOTIROVKALAR</b> (<code>{now_uz}</code>)",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    for q in market_feed.get_all_quotes():
        chg = q["change_pct"]
        arrow = "🟢" if chg >= 0 else "🔴"
        lines.append(
            f"{arrow} <b>{q['symbol']}</b>: <code>{q['bid']}</code> / <code>{q['ask']}</code> "
            f"({chg:+.2f}%)"
        )
    lines.append("━━━━━━━━━━━━━━━━━━━━")
    lines.append("<i>Manba: Real-vaqt Interbank Spot oqimi</i>")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Narxlarni yangilash (Real-vaqt)", callback_data="refresh_prices")]
        ]
    )
    return "\n".join(lines), kb


@router.message(Command("prices"))
async def cmd_prices(message: Message) -> None:
    await market_feed.refresh_realtime_spot_quotes()
    text, kb = _build_live_prices_text()
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


@router.callback_query(F.data == "refresh_prices")
async def cb_refresh_prices(cb: CallbackQuery) -> None:
    await market_feed.refresh_realtime_spot_quotes()
    text, kb = _build_live_prices_text()
    await cb.answer("Jonli narxlar yangilandi!")
    try:
        await cb.message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except Exception:
        pass


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    if not _resolve_admin_chat_id() and message.chat:
        db.update_settings({"admin_chat_id": str(message.chat.id)})
    webapp_url = os.getenv("WEBAPP_URL", "").strip()
    buttons = []
    if webapp_url.startswith("https://"):
        buttons.append(
            [
                InlineKeyboardButton(
                    text="🚀 MT5 AI Terminalni ochish (Mini App)",
                    web_app=WebAppInfo(url=webapp_url),
                )
            ]
        )
    buttons.extend(
        [
            [
                InlineKeyboardButton(text="📡 Jonli Spot Narxlar (Real-vaqt)", callback_data="menu_prices"),
            ],
            [
                InlineKeyboardButton(text="🔍 XAUUSD AI Signal", callback_data="scan_sym:XAUUSD"),
                InlineKeyboardButton(text="🔍 EURUSD AI Signal", callback_data="scan_sym:EURUSD"),
            ],
            [
                InlineKeyboardButton(text="🔍 NAS100 AI Signal", callback_data="scan_sym:NAS100"),
                InlineKeyboardButton(text="🔍 US30 AI Signal", callback_data="scan_sym:US30"),
            ],
            [
                InlineKeyboardButton(text="📂 Ochiq bitimlar", callback_data="menu_positions"),
                InlineKeyboardButton(text="💼 Hisob holati", callback_data="menu_account"),
            ],
            [
                InlineKeyboardButton(
                    text="🔗 Exness / MT5 Demo hisob ulash",
                    callback_data="menu_connect_mt5",
                )
            ],
        ]
    )
    await message.answer(
        "🤖 <b>MT5 AI Trading Agent</b> ga xush kelibsiz!\n\n"
        "Men <b>XAUUSD (Oltin Spot)</b>, <b>EURUSD / GBPUSD</b> va <b>US30 / NAS100</b> bozorlarini "
        "real-vaqtda tahlil qilib, aniq Entry, Stop Loss va Take Profit signallarini yuboraman.\n\n"
        "🔒 <b>Xavfsiz rejim:</b> Hech qanday bitim sizning ruxsatingizsiz ochilmaydi — "
        "faqat <b>«✅ Tasdiqlash»</b> tugmasini bosganingizdagina MT5 ga yuboriladi!",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


@router.callback_query(F.data == "menu_prices")
async def cb_menu_prices(cb: CallbackQuery) -> None:
    await cb.answer()
    await cmd_prices(cb.message)


@router.message(Command("account"))
async def cmd_account(message: Message) -> None:
    await market_feed.refresh_realtime_spot_quotes()
    broker.refresh_simulator_positions()
    acc = await broker.get_account_summary()
    await message.answer(
        f"💼 <b>MT5 Hisob ma'lumotlari ({acc['mode_label']})</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 Balans: <b>${acc['balance']:,.2f}</b>\n"
        f"📈 Equity: <b>${acc['equity']:,.2f}</b>\n"
        f"📊 Suzuvchi PnL: <b>{acc['floating_pnl']:+.2f} USD</b>\n"
        f"🏆 Win Rate: <b>{acc['win_rate']}%</b> ({acc['total_closed']} ta yopilgan bitim)\n"
        f"📂 Ochiq pozitsiyalar: <b>{acc['open_positions_count']} ta</b>",
        parse_mode=ParseMode.HTML,
    )


def _format_position_card(p: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    from datetime import datetime, timedelta, timezone

    tz_uz = timezone(timedelta(hours=5))
    now_uz = datetime.now(tz_uz).strftime("%H:%M:%S")
    pnl_str = f"{p['pnl']:+.2f} USD"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Jonli PnL yangilash",
                    callback_data=f"pos_refresh:{p['ticket']}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🛡 Breakeven (SL=Entry)",
                    callback_data=f"pos_be:{p['ticket']}",
                ),
                InlineKeyboardButton(
                    text="🔴 Bitimni yopish",
                    callback_data=f"pos_close:{p['ticket']}",
                ),
            ],
        ]
    )
    text = (
        f"📌 <b>#{p['ticket']} {p['symbol']}</b> — <b>{p['side']}</b> ({p['lot_size']} lot)\n"
        f"🕒 Vaqt: <code>{now_uz}</code>\n"
        f"Kirish: <code>{p['open_price']}</code> | Joriy Spot: <code>{p['current_price']}</code>\n"
        f"SL: <code>{p['stop_loss']}</code> | TP: <code>{p['take_profit']}</code>\n"
        f"Jonli Natija: <b>{pnl_str}</b>"
    )
    return text, kb


@router.message(Command("positions"))
async def cmd_positions(message: Message) -> None:
    await market_feed.refresh_realtime_spot_quotes()
    broker.refresh_simulator_positions()
    positions = db.list_positions(status="OPEN")
    if not positions:
        await message.answer("📭 Hozirda ochiq MT5 bitimlari yo'q.")
        return

    for p in positions:
        text, kb = _format_position_card(p)
        await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


@router.callback_query(F.data.startswith("pos_refresh:"))
async def cb_refresh_position(cb: CallbackQuery) -> None:
    ticket = int(cb.data.split(":", 1)[1])
    await market_feed.refresh_realtime_spot_quotes()
    broker.refresh_simulator_positions()
    p = db.get_position(ticket)
    if not p or p["status"] != "OPEN":
        await cb.answer("Bu bitim allaqachon yopilgan!", show_alert=True)
        return
    text, kb = _format_position_card(p)
    await cb.answer(f"Joriy PnL: {p['pnl']:+.2f} USD")
    try:
        await cb.message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except Exception:
        pass


@router.message(Command("scan"))
async def cmd_scan(message: Message) -> None:
    wait_msg = await message.answer("⏳ AI barcha bozorlarni jonli Spot narxlarda tahlil qilmoqda...")
    await market_feed.refresh_realtime_spot_quotes()
    settings = db.get_all_settings()
    acc = await broker.get_account_summary()
    best_sig: dict[str, Any] | None = None

    for sym in INSTRUMENTS:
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
        if best_sig is None or analysis["confidence"] > best_sig["confidence"]:
            best_sig = analysis

    await wait_msg.delete()
    if best_sig:
        saved = db.create_signal(best_sig)
        await message.answer(
            format_signal_message(saved),
            parse_mode=ParseMode.HTML,
            reply_markup=build_signal_keyboard(saved["id"], saved["lot_size"], saved["symbol"]),
        )


@router.callback_query(F.data.startswith("scan_sym:"))
async def cb_scan_symbol(cb: CallbackQuery) -> None:
    symbol = cb.data.split(":", 1)[1].upper()
    await cb.answer(f"{symbol} jonli Spot narxi olinmoqda...")
    await market_feed.refresh_realtime_spot_quotes()
    settings = db.get_all_settings()
    acc = await broker.get_account_summary()
    candles, source = await market_feed.fetch_candles(symbol, settings["default_timeframe"])
    quote = market_feed.get_quote(symbol)
    analysis = await analyze_symbol(
        symbol=symbol,
        timeframe=settings["default_timeframe"],
        candles=candles,
        quote=quote,
        balance=acc["balance"],
        risk_percent=settings["risk_percent"],
        data_source=source,
    )
    saved = db.create_signal(analysis)
    await cb.message.answer(
        format_signal_message(saved),
        parse_mode=ParseMode.HTML,
        reply_markup=build_signal_keyboard(saved["id"], saved["lot_size"], saved["symbol"]),
    )


@router.callback_query(F.data.startswith("sig_refresh:"))
async def cb_refresh_signal_live(cb: CallbackQuery) -> None:
    symbol = cb.data.split(":", 1)[1].upper()
    await cb.answer(f"{symbol} jonli narxda yangilanmoqda...")
    await market_feed.refresh_realtime_spot_quotes()
    settings = db.get_all_settings()
    acc = await broker.get_account_summary()
    candles, source = await market_feed.fetch_candles(symbol, settings["default_timeframe"])
    quote = market_feed.get_quote(symbol)
    analysis = await analyze_symbol(
        symbol=symbol,
        timeframe=settings["default_timeframe"],
        candles=candles,
        quote=quote,
        balance=acc["balance"],
        risk_percent=settings["risk_percent"],
        data_source=source,
    )
    saved = db.create_signal(analysis)
    try:
        await cb.message.edit_text(
            format_signal_message(saved),
            parse_mode=ParseMode.HTML,
            reply_markup=build_signal_keyboard(saved["id"], saved["lot_size"], saved["symbol"]),
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("sig_confirm:"))
async def cb_confirm_signal(cb: CallbackQuery) -> None:
    sig_id = int(cb.data.split(":", 1)[1])
    try:
        res = await broker.execute_confirmed_signal(sig_id)
        pos = res["position"]
        await cb.answer("✅ MT5 bitim muvaffaqiyatli ochildi!", show_alert=True)
        await cb.message.edit_text(
            cb.message.html_text
            + f"\n\n✅ <b>TASDIQLANDI VA OCHILDI!</b>\n"
            f"🎫 Ticket: <code>#{pos['ticket']}</code> | Narx: <code>{pos['open_price']}</code> | Lot: <code>{pos['lot_size']}</code>",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await cb.answer(f"Xatolik: {exc}", show_alert=True)


@router.callback_query(F.data.startswith("sig_reject:"))
async def cb_reject_signal(cb: CallbackQuery) -> None:
    sig_id = int(cb.data.split(":", 1)[1])
    sig = db.get_signal(sig_id)
    if not sig or sig["status"] != "PENDING":
        await cb.answer("Bu signal allaqachon ko'rib chiqilgan.", show_alert=True)
        return
    db.mark_signal_status(sig_id, "REJECTED")
    await cb.answer("Signal bekor qilindi.")
    await cb.message.edit_text(
        cb.message.html_text + "\n\n❌ <b>FOYDALANUVCHI TOMONIDAN RAD ETILDI</b>",
        parse_mode=ParseMode.HTML,
    )


@router.callback_query(F.data.startswith("pos_close:"))
async def cb_close_position(cb: CallbackQuery) -> None:
    ticket = int(cb.data.split(":", 1)[1])
    try:
        closed = await broker.close_position(ticket, reason="TELEGRAM_MANUAL")
        await cb.answer("Bitim yopildi!", show_alert=True)
        await cb.message.edit_text(
            f"🔒 <b>Bitim #{ticket} ({closed['symbol']}) yopildi!</b>\n"
            f"Yopilish narxi: <code>{closed['close_price']}</code>\n"
            f"Yakuniy PnL: <b>{closed['pnl']:+.2f} USD</b>",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await cb.answer(f"Xatolik: {exc}", show_alert=True)


@router.callback_query(F.data.startswith("pos_be:"))
async def cb_breakeven_position(cb: CallbackQuery) -> None:
    ticket = int(cb.data.split(":", 1)[1])
    try:
        updated = await broker.move_to_breakeven(ticket)
        await cb.answer("Stop Loss kirish narxiga (Breakeven) ko'chirildi!", show_alert=True)
        await cb.message.reply(
            f"🛡 Bitim <b>#{ticket} ({updated['symbol']})</b> Stop Loss narxi "
            f"<code>{updated['stop_loss']}</code> (Bez-ubitok) ga ko'chirildi.",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await cb.answer(f"Xatolik: {exc}", show_alert=True)


@router.callback_query(F.data == "menu_account")
async def cb_menu_account(cb: CallbackQuery) -> None:
    await cb.answer()
    await cmd_account(cb.message)


@router.callback_query(F.data == "menu_positions")
async def cb_menu_positions(cb: CallbackQuery) -> None:
    await cb.answer()
    await cmd_positions(cb.message)


@router.callback_query(F.data == "menu_connect_mt5")
async def cb_menu_connect_mt5(cb: CallbackQuery) -> None:
    await cb.answer()
    saved_login = db.get_setting("mt5_login", "")
    saved_srv = db.get_setting("mt5_server", "")
    status_line = (
        f"✅ Hozir ulangan hisob: <code>{saved_login}</code> ({saved_srv})\n\n"
        if saved_login
        else "ℹ️ Hozir <b>Ichki Demo Simulyator ($10,000)</b> ishlamoqda.\n\n"
    )
    await cb.message.answer(
        f"🔗 <b>Exness / MT5 Demo yoki Real hisobni ulash</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{status_line}"
        f"Telefoningizdagi <b>Exness MT5 Demo</b> hisobingizni kompyutersiz ulash uchun:\n"
        f"1️⃣ <a href='https://app.metaapi.cloud/'>app.metaapi.cloud</a> saytidan bepul API Token oling va <code>/token TOKENINGIZ</code> deb yuboring.\n"
        f"2️⃣ So'ng Exness MT5 ma'lumotlaringizni quyidagicha yuboring:\n\n"
        f"<code>/connect LOGIN PAROL SERVER SUFFIX</code>\n\n"
        f"📌 <b>Exness Demo misoli</b> (Exness'da simvollar oxirida <code>m</code> harfi bo'lsa oxiriga <code>m</code> yozing):\n"
        f"<code>/connect 18549201 MyPass123 Exness-MT5Trial8 m</code>\n\n"
        f"🔒 <i>Xavfsizlik uchun parol yozilgan xabaringizni bot darhol chatdan o'chirib tashlaydi!</i>\n"
        f"🔄 Qayta ichki simulyatorga o'tish uchun: <code>/simulator</code>",
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


@router.message(Command("token"))
async def cmd_set_metaapi_token(message: Message) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Foydalanish: <code>/token METAAPI_TOKENINGIZ</code>", parse_mode=ParseMode.HTML)
        return
    token = parts[1].strip()
    try:
        await message.delete()
    except Exception:
        pass
    db.update_settings({"metaapi_token": token})
    await message.answer(
        "✅ <b>MetaApi Token xavfsiz saqlandi!</b>\n"
        "Endi Exness Demo hisobingizni ulash uchun yuboring:\n"
        "<code>/connect LOGIN PAROL Exness-MT5Trial8 m</code>",
        parse_mode=ParseMode.HTML,
    )


@router.message(Command("connect"))
async def cmd_connect_mt5(message: Message) -> None:
    parts = (message.text or "").split()
    if len(parts) < 4:
        await message.answer(
            "⚠️ Format: <code>/connect LOGIN PAROL SERVER [SUFFIX]</code>\n"
            "Misol (Exness Demo): <code>/connect 18549201 Parol123 Exness-MT5Trial8 m</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    login, password, server = parts[1], parts[2], parts[3]
    suffix = parts[4] if len(parts) >= 5 else ""

    # Parol chat tarixida qolmasligi uchun foydalanuvchi xabarini darhol o'chiramiz
    try:
        await message.delete()
    except Exception:
        pass

    wait_msg = await message.answer(f"⏳ <b>{server}</b> ({login}) hisobiga ulanilmoqda...", parse_mode=ParseMode.HTML)
    try:
        res = await broker.provision_mt5_account_via_metaapi(
            login=login,
            password=password,
            server=server,
            account_name=f"MT5 {login}",
            symbol_suffix=suffix,
        )
        await wait_msg.edit_text(
            f"✅ <b>Exness / MT5 hisob muvaffaqiyatli ulandi!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Login: <code>{res['login']}</code>\n"
            f"🖥 Server: <code>{res['server']}</code>\n"
            f"🔤 Simvol suffiksi: <code>{res['symbol_suffix'] or 'yo`q (standart)'}</code>\n\n"
            f"🎯 Endi <b>«✅ Tasdiqlash»</b> tugmasini bosgan har bir signalingiz to'g'ridan-to'g'ri "
            f"telefoningizdagi <b>MetaTrader 5</b> ilovasida ochiladi!",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await wait_msg.edit_text(f"❌ <b>Ulashda xatolik:</b> {exc}", parse_mode=ParseMode.HTML)


@router.message(Command("simulator"))
async def cmd_switch_simulator(message: Message) -> None:
    db.update_settings({"broker_mode": "simulator"})
    await message.answer("🔄 Tizim <b>Ichki Demo Simulyator ($10,000)</b> rejimiga o'tkazildi.", parse_mode=ParseMode.HTML)


@router.message(F.text)
async def handle_free_question(message: Message) -> None:
    acc = await broker.get_account_summary()
    reply = await answer_trader_question(
        question=message.text,
        quotes=market_feed.get_all_quotes(),
        open_positions=db.list_positions("OPEN"),
        pending_signals=db.list_signals("PENDING"),
        account=acc,
    )
    await message.answer(reply, parse_mode=ParseMode.MARKDOWN)


def create_telegram_bot() -> tuple[Bot | None, Dispatcher | None]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return None, None
    bot = Bot(token=token)
    dp = Dispatcher()
    dp.include_router(router)
    return bot, dp
