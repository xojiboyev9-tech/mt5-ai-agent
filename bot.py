"""
QARA AI TRADER — Professional Telegram Bot (aiogram 3).
Foydalanuvchini Telegram ID orqali shaxsiy profiliga biriktiradi, Railway ADMIN_CHAT_ID
orqali Admin huquqini taniydi va quyidagi barcha maxsus buyruq hamda tugmalarni taqdim etadi:
- `/start`           — Asosiy savdo menyusi, Mini App tugmasi va ishchi klaviatura
- `/signal SYMBOL`   — Tanlangan strategiya bo'yicha rasmiy 13-qatorli Signal yaratish
- `/analyze SYMBOL`  — 4 blokli (📊 Tahlil, 📈 Setup, ⚠ Risk, 🧠 Xulosa) chuqur institutsional tahlil
- `/risk 1000`       — Kapital va Lot Size risk-menejment kalkulyatori (1% tavsiya, 2% max)
- `/journal`         — Trading kundaligi va savdo statistikasi
- `/strategy`        — Savdo strategiyasini tanlash (SMC+ICT, Price Action, Trend, Scalping, Swing/Wyckoff)
- `/learn`           — SMC, ICT, Wyckoff va Risk Management bo'yicha professional ta'lim darslari
- `/profile`         — Foydalanuvchi profili, xavfsizlik holati va ulangan MT5 hisob ma'lumoti
- `/admin`           — Faqat `ADMIN_CHAT_ID` uchun tizim va foydalanuvchilar statistikasi
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

import database as db
from ai_engine import (
    DISCLAIMER_BY_LANG,
    STRATEGIES,
    analyze_symbol,
    answer_qara_ai_chat,
    calculate_risk_plan,
)
from market_data import INSTRUMENTS, market_feed
from mt5_adapter import broker
from security import create_connector_token, create_signed_webapp_token, is_admin_telegram_id

router = Router()


def _bind_user_from_tg(tg_user: Any) -> dict[str, Any]:
    if not tg_user:
        return db.ensure_user(100000001)
    return db.ensure_user(
        telegram_id=int(tg_user.id),
        username=tg_user.username or "",
        first_name=tg_user.first_name or "Trader",
        language=tg_user.language_code or "uz",
    )


def resolve_public_webapp_url() -> str:
    """
    WEBAPP_URL yoki Railway o'zi beradigan RAILWAY_PUBLIC_DOMAIN ni avtomatik aniqlaydi.
    Placeholder ('your-app-name.up.railway.app') qolib ketgan bo'lsa ham haqiqiy Railway domeniga o'giradi!
    """
    raw = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
    rw_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip().rstrip("/")

    if (not raw or "your-app-name" in raw or "${{" in raw) and rw_domain:
        raw = f"https://{rw_domain}" if not rw_domain.startswith("http") else rw_domain
    elif raw and not raw.startswith("http") and "." in raw and "your-app-name" not in raw:
        raw = f"https://{raw}"

    if "your-app-name" in raw:
        return ""
    return raw


def _webapp_button_for_user(
    user: dict[str, Any], label: str = "🚀 QARA AI Mini App Terminal"
) -> InlineKeyboardButton | None:
    base = resolve_public_webapp_url()
    if not base.startswith("https://"):
        return None
    signed_tok = create_signed_webapp_token(
        telegram_id=user["telegram_id"],
        username=user.get("username", ""),
        first_name=user.get("first_name", ""),
    )
    sep = "&" if "?" in base else "?"
    return InlineKeyboardButton(
        text=label,
        web_app=WebAppInfo(url=f"{base}{sep}token={signed_tok}"),
    )


async def configure_bot_webapp_menu(bot: Bot) -> None:
    """
    Telegram chatning pastki chap burchagidagi ko'k 'Menyu' tugmasini avtomatik ravishda
    '🚀 Mini App' (WebApp) tugmasiga aylantiradi va maxsus buyruqlar ro'yxatini o'rnatadi!
    """
    from aiogram.types import BotCommand, MenuButtonWebApp

    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Asosiy menyu va Mini App"),
                BotCommand(command="signal", description="Signal yaratish (/signal XAUUSD)"),
                BotCommand(command="analyze", description="To'liq 4-blokli tahlil (/analyze BTCUSD)"),
                BotCommand(command="strategy", description="Savdo strategiyasini tanlash"),
                BotCommand(command="risk", description="Lot va risk hisoblash (/risk 1000)"),
                BotCommand(command="positions", description="Jonli ochiq bitimlar"),
                BotCommand(command="journal", description="Trading kundaligi va statistika"),
                BotCommand(command="learn", description="SMC, ICT va Risk darslari"),
                BotCommand(command="profile", description="Profil va MT5 hisob ulash"),
                BotCommand(command="connect", description="MT5 hisob ulash (MetaApi'siz)"),
                BotCommand(command="mytoken", description="Shaxsiy MT5 Connector token"),
            ]
        )
    except Exception:
        pass

    base = resolve_public_webapp_url()
    if base.startswith("https://"):
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="🚀 Mini App",
                    web_app=WebAppInfo(url=base),
                )
            )
        except Exception:
            pass


def build_persistent_reply_keyboard(user: dict[str, Any] | None = None) -> ReplyKeyboardMarkup:
    rows: list[list[KeyboardButton]] = []
    base = resolve_public_webapp_url()
    if base.startswith("https://"):
        url = base
        if user:
            tok = create_signed_webapp_token(
                telegram_id=user["telegram_id"],
                username=user.get("username", ""),
                first_name=user.get("first_name", ""),
            )
            sep = "&" if "?" in base else "?"
            url = f"{base}{sep}token={tok}"
        rows.append(
            [KeyboardButton(text="🚀 QARA AI MINI APP TERMINALNI OCHISH", web_app=WebAppInfo(url=url))]
        )

    rows.extend(
        [
            [
                KeyboardButton(text="⚡ Signal XAUUSD"),
                KeyboardButton(text="⚡ Signal BTCUSD"),
                KeyboardButton(text="📡 Jonli Narxlar"),
            ],
            [
                KeyboardButton(text="📂 Ochiq Bitimlar"),
                KeyboardButton(text="📜 Savdo Tarixi"),
                KeyboardButton(text="🎯 Strategiyalar"),
            ],
            [
                KeyboardButton(text="👤 Profil & MT5 Ulash"),
                KeyboardButton(text="📓 Jurnal"),
                KeyboardButton(text="🎓 Ta'lim (/learn)"),
            ],
        ]
    )
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def format_qara_signal_message(sig: dict[str, Any]) -> str:
    """Foydalanuvchi talab qilgan rasmiy QARA AI TRADER 13-bandli signal formati."""
    ind = sig.get("indicators", {})
    confs = sig.get("confirmations") or ["SMC + Multi-Indicator Confluence"]
    conf_text = ", ".join(confs[:4])
    disclaimer = ind.get("disclaimer") or DISCLAIMER_BY_LANG["uz"]
    side_icon = "🟢 BUY" if sig["side"] == "BUY" else "🔴 SELL"

    return (
        f"🤖 <b>QARA AI TRADER — SIGNAL #{sig['id']}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 <b>Instrument:</b> <code>{sig['symbol']}</code> ({sig['timeframe']} • {side_icon})\n"
        f"📈 <b>Trend:</b> {sig.get('trend', 'BULLISH')}\n"
        f"🎯 <b>Entry:</b> <code>{sig['entry_price']}</code>\n"
        f"🛑 <b>Stop Loss:</b> <code>{sig['stop_loss']}</code>\n"
        f"✅ <b>Take Profit 1:</b> <code>{sig.get('tp1', sig['take_profit'])}</code>\n"
        f"✅ <b>Take Profit 2:</b> <code>{sig.get('tp2', sig['take_profit'])}</code> <i>(Asosiy)</i>\n"
        f"✅ <b>Take Profit 3:</b> <code>{sig.get('tp3', sig['take_profit'])}</code>\n"
        f"⚖ <b>Risk/Reward:</b> <code>1 : {sig['risk_reward']}</code> (Tavsiya lot: <code>{sig['lot_size']}</code>)\n"
        f"🔥 <b>Signal Strength:</b> <b>{sig['confidence']}%</b> <i>(Strategiya: {sig.get('strategy', 'SMC_ICT')})</i>\n"
        f"📉 <b>Risk Level:</b> {sig.get('risk_level', '1% Risk')}\n"
        f"🧠 <b>Analysis:</b> {sig['reasoning']}\n"
        f"📋 <b>Confirmation:</b> {conf_text}\n"
        f"⚠ <b>Disclaimer:</b> <i>{disclaimer}</i>"
    )


def build_signal_keyboard(sig: dict[str, Any], user: dict[str, Any]) -> InlineKeyboardMarkup:
    sid = sig["id"]
    lot = sig["lot_size"]
    sym = sig["symbol"]
    rows = [
        [
            InlineKeyboardButton(
                text=f"✅ Tasdiqlash • Ochish ({lot} lot)",
                callback_data=f"sig_confirm:{sid}",
            ),
            InlineKeyboardButton(
                text="❌ Rad etish",
                callback_data=f"sig_reject:{sid}",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"🔄 Yangilash ({sym})",
                callback_data=f"sig_refresh:{sym}",
            ),
            InlineKeyboardButton(
                text="🎯 Strategiyani almashtirish",
                callback_data="menu_strategy",
            ),
        ],
    ]
    wb = _webapp_button_for_user(user, "📱 Mini App Terminalda ko'rish")
    if wb:
        rows.append([wb])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_telegram_signal_alert(bot: Bot | None, user_id: int, sig: dict[str, Any]) -> None:
    if not bot:
        return
    user = db.get_user(user_id)
    try:
        await bot.send_message(
            chat_id=int(user_id),
            text=format_qara_signal_message(sig),
            parse_mode=ParseMode.HTML,
            reply_markup=build_signal_keyboard(sig, user),
        )
    except Exception:
        pass


async def send_telegram_close_alert(bot: Bot | None, pos: dict[str, Any]) -> None:
    if not bot or not pos.get("user_id"):
        return
    pnl = pos["pnl"]
    icon = "✅ TAKE PROFIT / FOYDA" if pnl >= 0 else "🛑 STOP LOSS / ZARAR"
    try:
        await bot.send_message(
            chat_id=int(pos["user_id"]),
            text=(
                f"{icon}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"🎫 <b>Bitim #{pos['ticket']} yopildi!</b>\n"
                f"📊 Instrument: <code>{pos['symbol']}</code> ({pos['side']} • {pos['lot_size']} lot)\n"
                f"📌 Sabab: <b>{pos.get('close_reason', 'MANUAL')}</b>\n"
                f"💵 Yopilish narxi: <code>{pos.get('close_price')}</code>\n"
                f"💰 Natija: <b>{pnl:+.2f} USD</b>"
            ),
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass


def build_main_inline_menu(user: dict[str, Any]) -> InlineKeyboardMarkup:
    rows = []
    wb = _webapp_button_for_user(user, "🚀 QARA AI TRADER — Mini App Ochish")
    if wb:
        rows.append([wb])
    rows.extend(
        [
            [
                InlineKeyboardButton(text="📡 Jonli Spot Narxlar", callback_data="menu_prices"),
                InlineKeyboardButton(text="🎯 Strategiya tanlash", callback_data="menu_strategy"),
            ],
            [
                InlineKeyboardButton(text="⚡ XAUUSD Signal", callback_data="scan_sym:XAUUSD"),
                InlineKeyboardButton(text="⚡ EURUSD Signal", callback_data="scan_sym:EURUSD"),
            ],
            [
                InlineKeyboardButton(text="⚡ BTCUSD Signal", callback_data="scan_sym:BTCUSD"),
                InlineKeyboardButton(text="⚡ NAS100 Signal", callback_data="scan_sym:NAS100"),
            ],
            [
                InlineKeyboardButton(text="📂 Ochiq Bitimlar", callback_data="menu_positions"),
                InlineKeyboardButton(text="📜 Savdo Tarixi", callback_data="menu_history"),
            ],
            [
                InlineKeyboardButton(text="👤 Profil & Xavfsizlik", callback_data="menu_profile"),
                InlineKeyboardButton(text="🔗 MT5 / Exness Ulash", callback_data="menu_connect_mt5"),
            ],
        ]
    )
    if user.get("is_admin"):
        rows.append(
            [InlineKeyboardButton(text="🛡 Admin Panel (Railway Admin)", callback_data="menu_admin")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    role_badge = "🛡 ADMIN" if user["is_admin"] else "👤 TRADER"
    strat_name = STRATEGIES.get(user["selected_strategy"], STRATEGIES["SMC_ICT"])["name"]

    webapp_hint = ""
    if not resolve_public_webapp_url() and user["is_admin"]:
        webapp_hint = (
            "\n\n💡 <b>Admin eslatma (Mini App tugmasini chiqarish uchun):</b>\n"
            "Railway'da <b>Settings → Networking → Generate Domain</b> tugmasini bosing (yoki <code>WEBAPP_URL</code> ga Railway HTTPS manzilini kiriting) — Mini App tugmasi avtomatik chiqadi!"
        )

    await message.answer(
        f"🤖 <b>QARA AI TRADER</b> — Institutional Trading Agent\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Salom, <b>{user['first_name']}</b>! ({role_badge} • ID: <code>{user['telegram_id']}</code>)\n"
        f"🎯 <b>Faol strategiya:</b> <code>{strat_name}</code>\n"
        f"💼 <b>Hisob rejimi:</b> <code>{user['broker_mode'].upper()}</code>\n\n"
        f"📌 <b>Maxsus buyruqlar:</b>\n"
        f"• <code>/signal XAUUSD</code> — Rasmiy 3-TP signal yaratish\n"
        f"• <code>/analyze EURUSD</code> — To'liq SMC/ICT/Indikator tahlil\n"
        f"• <code>/risk 1000</code> — Kapital va Lot Size hisoblash\n"
        f"• <code>/strategy</code> — Strategiyani o'zgartirish\n"
        f"• <code>/journal</code> — Trading kundaligi\n"
        f"• <code>/learn</code> — Professional treyding darslari\n\n"
        f"⚠️ <i>Eslatma: Bozorlarda 100% kafolat yo'q. Barcha signallar ehtimollikka asoslanadi va faqat siz tasdiqlasangizgina bitim ochiladi!</i>"
        f"{webapp_hint}",
        parse_mode=ParseMode.HTML,
        reply_markup=build_persistent_reply_keyboard(user),
    )
    await message.answer(
        "👇 <b>Ishchi boshqaruv paneli:</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=build_main_inline_menu(user),
    )


async def _generate_and_send_signal(target_msg: Message, user: dict[str, Any], symbol: str) -> None:
    sym = symbol.upper().strip()
    if sym not in INSTRUMENTS:
        await target_msg.answer(
            f"⚠️ Noma'lum instrument: <code>{sym}</code>.\n"
            f"Mavjud aktivlar: <code>{', '.join(INSTRUMENTS.keys())}</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    wait = await target_msg.answer(
        f"⏳ <b>QARA AI TRADER</b> <code>{sym}</code> bozorini <b>{user['selected_strategy']}</b> strategiyasida tahlil qilmoqda...",
        parse_mode=ParseMode.HTML,
    )
    await market_feed.refresh_realtime_spot_quotes()
    acc = await broker.get_account_summary(user["telegram_id"])
    candles, source = await market_feed.fetch_candles(sym, user["default_timeframe"])
    quote = market_feed.get_quote(sym)
    analysis = await analyze_symbol(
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
    saved = db.create_signal(user["telegram_id"], analysis)
    try:
        await wait.delete()
    except Exception:
        pass
    await target_msg.answer(
        format_qara_signal_message(saved),
        parse_mode=ParseMode.HTML,
        reply_markup=build_signal_keyboard(saved, user),
    )


@router.message(Command("signal"))
async def cmd_signal(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    parts = (message.text or "").split()
    sym = parts[1].upper() if len(parts) >= 2 else "XAUUSD"
    await _generate_and_send_signal(message, user, sym)


@router.message(Command("analyze"))
async def cmd_analyze(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    parts = (message.text or "").split()
    sym = parts[1].upper() if len(parts) >= 2 else "XAUUSD"
    if sym not in INSTRUMENTS:
        await message.answer(f"Mavjud simvollar: <code>{', '.join(INSTRUMENTS.keys())}</code>", parse_mode=ParseMode.HTML)
        return

    await market_feed.refresh_realtime_spot_quotes()
    acc = await broker.get_account_summary(user["telegram_id"])
    candles, source = await market_feed.fetch_candles(sym, user["default_timeframe"])
    quote = market_feed.get_quote(sym)
    a = await analyze_symbol(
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
    ind = a["indicators"]
    pa_str = ", ".join(ind.get("pa_patterns") or ["Klassik shamcha muvozanati"])

    text = (
        f"📊 <b>Tahlil — {sym} ({a['timeframe']})</b>\n"
        f"• Jonli Spot: <code>{quote['bid']} / {quote['ask']}</code> ({quote['change_pct']:+.2f}%)\n"
        f"• Sessiya: <b>{ind['session']}</b> (<i>{ind['power_of_three']}</i>)\n"
        f"• SMC / Wyckoff: <code>{ind['smc_zone']}</code> | <code>{ind['wyckoff']}</code>\n"
        f"• Indikatorlar: RSI(14)=<code>{ind['rsi14']}</code>, ADX=<code>{ind['adx14']}</code>, "
        f"SuperTrend=<code>{ind['supertrend']}</code>, Ichimoku=<code>{ind['ichimoku']}</code>, "
        f"VWAP=<code>{ind['vwap']}</code>, POC=<code>{ind['poc']}</code>\n"
        f"• Price Action: <i>{pa_str}</i>\n\n"
        f"📈 <b>Setup ({a['strategy_label']})</b>\n"
        f"• Yo'nalish: <b>{a['side']}</b> ({a['confidence']}% ehtimollik)\n"
        f"• Entry: <code>{a['entry_price']}</code> | SL: <code>{a['stop_loss']}</code>\n"
        f"• TP1: <code>{a['tp1']}</code> | TP2: <code>{a['tp2']}</code> | TP3: <code>{a['tp3']}</code>\n"
        f"• Pivot S1/P/R1: <code>{ind['pivot_s1']}</code> / <code>{ind['pivot_p']}</code> / <code>{ind['pivot_r1']}</code>\n\n"
        f"⚠ <b>Risk</b>\n"
        f"• Tavsiya lot ({user['risk_percent']}% risk): <code>{a['lot_size']} lot</code> (R:R <code>1:{a['risk_reward']}</code>)\n"
        f"• Bozor 100% kafolat bermaydi — kapitalning 1%–2% qoidasiga qat'iy amal qiling.\n\n"
        f"🧠 <b>Xulosa</b>\n"
        f"• {', '.join(a['confirmations'][:3])}."
    )
    saved = db.create_signal(user["telegram_id"], a)
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=build_signal_keyboard(saved, user))


@router.message(Command("risk"))
async def cmd_risk(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    parts = (message.text or "").split()
    try:
        capital = float(parts[1]) if len(parts) >= 2 else float((await broker.get_account_summary(user["telegram_id"]))["balance"])
    except ValueError:
        capital = 1000.0

    plan = calculate_risk_plan(capital, user["risk_percent"])
    lots = plan["sample_lots"]
    await message.answer(
        f"📊 <b>Tahlil — Risk Management (${plan['balance']:,.2f})</b>\n"
        f"• Standart institutsional risk: <b>1% (${plan['recommended_risk_usd']:,.2f})</b>\n"
        f"• Maksimal ruxsat etilgan bitim riski: <b>2% (${plan['max_trade_risk_usd']:,.2f})</b>\n"
        f"• Kunlik maksimal Drawdown chegarasi (4%): <b>-${plan['max_daily_drawdown_usd']:,.2f}</b>\n\n"
        f"📈 <b>Setup — 1% Risk uchun Tavsiya Lot Hajmlari</b>\n"
        f"• <code>XAUUSD</code> (30 pip / $3 SL): <b>{lots['XAUUSD_30pips']} lot</b>\n"
        f"• <code>EURUSD</code> (20 pip SL): <b>{lots['EURUSD_20pips']} lot</b>\n"
        f"• <code>NAS100</code> (50 pt SL): <b>{lots['NAS100_50pts']} lot</b>\n"
        f"• <code>BTCUSD</code> ($400 SL): <b>{lots['BTCUSD_400pts']} lot</b>\n\n"
        f"⚠ <b>Risk</b>\n"
        f"• Ketma-ket 3 ta SL bo'lsa, shu kungi savdoni to'xtating (Revenge Trading oldini olish).\n\n"
        f"🧠 <b>Xulosa</b>\n"
        f"• Lot o'lchami — uzoq muddatli daromadning 80% asosi hisoblanadi.",
        parse_mode=ParseMode.HTML,
    )


@router.message(Command("strategy"))
async def cmd_strategy(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    await _send_strategy_selector(message, user)


async def _send_strategy_selector(target_msg: Message, user: dict[str, Any]) -> None:
    cur = user["selected_strategy"]
    rows = []
    for key, info in STRATEGIES.items():
        mark = "✅ " if key == cur else ""
        rows.append(
            [InlineKeyboardButton(text=f"{mark}{info['name']}", callback_data=f"set_strat:{key}")]
        )
    lines = ["🎯 <b>QARA AI TRADER — Strategiya Tanlash</b>\n━━━━━━━━━━━━━━━━━━━━━━"]
    for key, info in STRATEGIES.items():
        active = " <i>(Tanlangan)</i>" if key == cur else ""
        lines.append(f"• <b>{info['name']}</b>{active}\n  <i>{info['desc']}</i>")
    lines.append("\n👇 Signal qaysi strategiya asosida hisoblanishini tanlang:")
    await target_msg.answer(
        "\n".join(lines),
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("set_strat:"))
async def cb_set_strategy(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    strat = cb.data.split(":", 1)[1].upper()
    if strat not in STRATEGIES:
        await cb.answer("Noma'lum strategiya")
        return
    updated = db.update_user_settings(user["telegram_id"], {"selected_strategy": strat})
    await cb.answer(f"Strategiya o'zgardi: {STRATEGIES[strat]['name']}", show_alert=True)
    try:
        await cb.message.delete()
    except Exception:
        pass
    await _send_strategy_selector(cb.message, updated)


@router.message(Command("journal"))
async def cmd_journal(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) == 2 and parts[1].strip():
        db.add_journal_entry(user["telegram_id"], "XAUUSD", "Intizomli", parts[1].strip())
        await message.answer("✅ Kundalik qaydingiz saqlandi!")

    stats = db.get_user_performance_stats(user["telegram_id"])
    entries = db.list_journal_entries(user["telegram_id"], limit=5)
    notes_txt = (
        "\n".join(f"• [{e['created_at'][:10]}] <b>{e['symbol']}</b> ({e['emotion']}): {e['note']}" for e in entries)
        if entries
        else "• Hozircha qaydlar yo'q. Qo'shish uchun: <code>/journal London sessiyasida FVG kutdim</code>"
    )
    await message.answer(
        f"📓 <b>Trading Jurnal va Statistika</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 Yopilgan bitimlar: <b>{stats['total_closed']} ta</b> (Yutuq: {stats['wins']} / Zarar: {stats['losses']})\n"
        f"🏆 Win Rate: <b>{stats['win_rate']}%</b> | Profit Factor: <b>{stats['profit_factor']}</b>\n"
        f"💰 Umumiy PnL: <b>{stats['realized_pnl']:+.2f} USD</b> | Bugungi PnL: <b>{stats['daily_pnl']:+.2f} USD</b>\n"
        f"📉 Drawdown: <b>{stats['drawdown_pct']}%</b>\n\n"
        f"📝 <b>Oxirgi kundalik qaydlari:</b>\n{notes_txt}",
        parse_mode=ParseMode.HTML,
    )


@router.message(Command("learn"))
async def cmd_learn(message: Message) -> None:
    _bind_user_from_tg(message.from_user)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🏦 SMC (BOS, CHOCH, OB)", callback_data="learn_topic:smc"),
                InlineKeyboardButton(text="🎯 ICT (FVG, OTE, Killzone)", callback_data="learn_topic:ict"),
            ],
            [
                InlineKeyboardButton(text="🕯 Price Action & Wyckoff", callback_data="learn_topic:pa"),
                InlineKeyboardButton(text="🛡 Risk & Psixologiya", callback_data="learn_topic:risk"),
            ],
        ]
    )
    await message.answer(
        "🎓 <b>QARA AI TRADER — Akademiya</b>\n"
        "O'rganmoqchi bo'lgan professional mavzungizni tanlang:",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("learn_topic:"))
async def cb_learn_topic(cb: CallbackQuery) -> None:
    topic = cb.data.split(":", 1)[1]
    lessons = {
        "smc": (
            "🏦 <b>Smart Money Concepts (SMC) Darsi</b>\n\n"
            "📊 <b>Tahlil:</b> Yirik banklar likvidlik (retail treyderlarning Stop Loss'lari) joylashgan Equal Highs (EQH) va Equal Lows (EQL) ni ovlaydi.\n"
            "📈 <b>Setup:</b>\n"
            "1) <b>Liquidity Sweep:</b> Eski minimum/maksimum sindirilib narx tez qaytadi.\n"
            "2) <b>CHOCH / MSS:</b> Bozor strukturasi o'zgaradi.\n"
            "3) <b>Order Block (OB):</b> Impuls oldidagi oxirgi qarama-qarshi shamchadan kiriladi.\n"
            "⚠ <b>Risk:</b> OB ostiga (yoki ustiga) qat'iy SL qo'yiladi (1% risk).\n"
            "🧠 <b>Xulosa:</b> Har doim Discount (50% dan past) zonada BUY, Premium (50% dan yuqori) zonada SELL qidiring."
        ),
        "ict": (
            "🎯 <b>ICT Metodologiyasi Darsi</b>\n\n"
            "📊 <b>Tahlil:</b> Narx algoritmik ravishda likvidlikdan disbalansga (FVG) qarab harakatlanadi.\n"
            "📈 <b>Setup:</b>\n"
            "• <b>Kill Zones:</b> London Open (12:00–15:00 UZT) va NY Open (17:00–20:00 UZT).\n"
            "• <b>Power of Three (AMD):</b> Asia = Accumulation, London = Manipulation (Judas Swing), NY = Distribution.\n"
            "• <b>OTE:</b> Impulsning 61.8% – 78.6% Fibonacci qaytishida FVG ichidan kirish.\n"
            "⚠ <b>Risk:</b> Yangiliklar (CPI, NFP, FOMC) chiqishidan 15 daqiqa oldin yangi pozitsiya ochmang.\n"
            "🧠 <b>Xulosa:</b> Vaqt (Time) narxdan (Price) birlamchi."
        ),
        "pa": (
            "🕯 <b>Price Action va Wyckoff Darsi</b>\n\n"
            "📊 <b>Tahlil:</b> Wyckoff qonuniga ko'ra bozor 4 fazadan o'tadi: Accumulation -> Markup -> Distribution -> Markdown.\n"
            "📈 <b>Setup:</b> Kuchli Support/Resistance yoki Volume POC darajasida <b>Pin Bar, Bullish/Bearish Engulfing</b> yoki <b>Fakey (Inside Bar yolg'on buzilishi)</b> shakllanganda kiriladi.\n"
            "⚠ <b>Risk:</b> Trendga qarshi yolg'iz shamchaga ishonmang — Multi-Timeframe (H1 + M15) yo'nalishini birlashtiring.\n"
            "🧠 <b>Xulosa:</b> Eng toza indikator — narxning o'zi va hajm (Volume)."
        ),
        "risk": (
            "🛡 <b>Risk Management va Treyder Psixologiyasi</b>\n\n"
            "📊 <b>Tahlil:</b> Hatto 45% Win-Rate bilan ham <code>1:2.5</code> Risk/Reward orqali hisobingiz barqaror o'sadi.\n"
            "📈 <b>Setup:</b>\n"
            "• 1 bitim riski = <b>1%</b> (maksimal 2%).\n"
            "• TP1 urilganda pozitsiyani <b>Breakeven (Bez-ubitok)</b> ga ko'chiring.\n"
            "⚠ <b>Risk:</b> FOMO (kechikish qo'rquvi) va Revenge Trading (zarardan keyin lotni kattalashtirish) hisobni kuydiruvchi yagona sababdir.\n"
            "🧠 <b>Xulosa:</b> Professional treyder pul topishni emas, avvalo kapitalni yo'qotmaslikni o'ylaydi."
        ),
    }
    await cb.answer()
    await cb.message.answer(lessons.get(topic, lessons["smc"]), parse_mode=ParseMode.HTML)


@router.message(Command("profile", "account"))
async def cmd_profile(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    await _send_profile_card(message, user)


async def _send_profile_card(target_msg: Message, user: dict[str, Any]) -> None:
    await market_feed.refresh_realtime_spot_quotes()
    broker.refresh_all_open_positions()
    acc = await broker.get_account_summary(user["telegram_id"])
    strat = STRATEGIES.get(user["selected_strategy"], STRATEGIES["SMC_ICT"])["name"]
    role_str = "🛡 Railway Admin" if user["is_admin"] else "👤 Tasdiqlangan Treyder"
    sec_str = "🔐 AES-Fernet + HMAC-SHA256 Faol"

    kb_rows = [
        [
            InlineKeyboardButton(text="🔗 MT5 / Exness Ulash", callback_data="menu_connect_mt5"),
            InlineKeyboardButton(text="🎯 Strategiya", callback_data="menu_strategy"),
        ]
    ]
    wb = _webapp_button_for_user(user, "📱 Profilni Mini App'da boshqarish")
    if wb:
        kb_rows.append([wb])

    await target_msg.answer(
        f"👤 <b>FOYDALANUVCHI PROFILI</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🆔 <b>Telegram ID:</b> <code>{user['telegram_id']}</code>\n"
        f"🎖 <b>Maqom:</b> {role_str}\n"
        f"🛡 <b>Xavfsizlik:</b> {sec_str}\n"
        f"🎯 <b>Strategiya:</b> <code>{strat}</code> ({user['default_timeframe']})\n"
        f"⚖ <b>Bitim Riski:</b> <code>{user['risk_percent']}%</code> (Kunlik limit: <code>{user['max_daily_risk_percent']}%</code>)\n\n"
        f"💼 <b>SAVDO HISOBI ({acc['mode_label']})</b>\n"
        f"• Balans: <b>${acc['balance']:,.2f}</b> | Equity: <b>${acc['equity']:,.2f}</b>\n"
        f"• Jonli PnL: <b>{acc['floating_pnl']:+.2f} USD</b> | Bugun: <b>{acc['daily_pnl']:+.2f} USD</b>\n"
        f"• Win Rate: <b>{acc['win_rate']}%</b> | Profit Factor: <b>{acc['profit_factor']}</b>\n"
        f"• Drawdown: <b>{acc['drawdown_pct']}%</b> | Yopilgan: <b>{acc['total_closed']} ta</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
    )


@router.message(Command("admin"))
async def cmd_admin(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    if not user["is_admin"]:
        await message.answer("⛔ Bu bo'lim faqat Railway <code>ADMIN_CHAT_ID</code> egasi uchun ruxsat etilgan.", parse_mode=ParseMode.HTML)
        return
    await _send_admin_summary(message)


async def _send_admin_summary(target_msg: Message) -> None:
    users = db.list_all_users_for_admin()
    audits = db.list_audit_logs(limit=6)
    u_lines = [
        f"• <code>{u['telegram_id']}</code> (@{u['username'] or '-'}) — {u['broker_mode']} | PnL: ${u['stats']['realized_pnl']:+.2f}"
        for u in users[:10]
    ]
    a_lines = [f"• [{a['created_at'][11:19]}] UID <code>{a['user_id']}</code>: {a['action']}" for a in audits]
    await target_msg.answer(
        f"🛡 <b>QARA AI TRADER — ADMIN PANEL</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 Jami ro'yxatdan o'tgan foydalanuvchilar: <b>{len(users)} ta</b>\n\n"
        f"<b>Foydalanuvchilar:</b>\n" + ("\n".join(u_lines) or "Yo'q") + "\n\n"
        f"<b>Oxirgi xavfsizlik auditi:</b>\n" + ("\n".join(a_lines) or "Yo'q"),
        parse_mode=ParseMode.HTML,
    )


@router.callback_query(F.data == "menu_admin")
async def cb_menu_admin(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    if not user["is_admin"]:
        await cb.answer("Faqat Admin uchun!", show_alert=True)
        return
    await cb.answer()
    await _send_admin_summary(cb.message)


def _build_live_prices_text() -> tuple[str, InlineKeyboardMarkup]:
    tz_uz = timezone(timedelta(hours=5))
    now_uz = datetime.now(tz_uz).strftime("%H:%M:%S")
    lines = [
        f"📡 <b>JONLI SPOT KOTIROVKALAR</b> (<code>{now_uz}</code>)",
        "━━━━━━━━━━━━━━━━━━━━━━",
    ]
    for q in market_feed.get_all_quotes():
        chg = q["change_pct"]
        arrow = "🟢" if chg >= 0 else "🔴"
        lines.append(
            f"{arrow} <b>{q['symbol']}</b>: <code>{q['bid']}</code> / <code>{q['ask']}</code> ({chg:+.2f}%)"
        )
    lines.append("━━━━━━━━━━━━━━━━━━━━━━")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Real-vaqt yangilash", callback_data="refresh_prices")]
        ]
    )
    return "\n".join(lines), kb


@router.message(Command("prices"))
async def cmd_prices(message: Message) -> None:
    _bind_user_from_tg(message.from_user)
    await market_feed.refresh_realtime_spot_quotes()
    text, kb = _build_live_prices_text()
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


@router.callback_query(F.data == "menu_prices")
async def cb_menu_prices(cb: CallbackQuery) -> None:
    _bind_user_from_tg(cb.from_user)
    await cb.answer()
    await market_feed.refresh_realtime_spot_quotes()
    text, kb = _build_live_prices_text()
    await cb.message.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


@router.callback_query(F.data == "refresh_prices")
async def cb_refresh_prices(cb: CallbackQuery) -> None:
    await market_feed.refresh_realtime_spot_quotes()
    text, kb = _build_live_prices_text()
    await cb.answer("Yangilandi!")
    try:
        await cb.message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except Exception:
        pass


def _format_position_card(p: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    tz_uz = timezone(timedelta(hours=5))
    now_uz = datetime.now(tz_uz).strftime("%H:%M:%S")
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
        f"🕒 Jonli vaqt: <code>{now_uz}</code> | Strategiya: <code>{p.get('strategy', 'SMC_ICT')}</code>\n"
        f"🎯 Kirish: <code>{p['open_price']}</code> | Joriy Spot: <code>{p['current_price']}</code>\n"
        f"🛑 SL: <code>{p['stop_loss']}</code> | ✅ TP: <code>{p['take_profit']}</code>\n"
        f"💰 Jonli PnL: <b>{p['pnl']:+.2f} USD</b>"
    )
    return text, kb


@router.message(Command("positions"))
async def cmd_positions(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    await _send_open_positions(message, user["telegram_id"])


async def _send_open_positions(target_msg: Message, user_id: int) -> None:
    await market_feed.refresh_realtime_spot_quotes()
    broker.refresh_all_open_positions()
    positions = db.list_positions(user_id=user_id, status="OPEN")
    if not positions:
        await target_msg.answer("📭 Sizda hozirda ochiq bitimlar yo'q.")
        return
    for p in positions:
        text, kb = _format_position_card(p)
        await target_msg.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


@router.message(Command("history"))
async def cmd_history(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    await _send_trade_history(message, user["telegram_id"])


async def _send_trade_history(target_msg: Message, user_id: int) -> None:
    closed = db.list_positions(user_id=user_id, status="CLOSED", limit=12)
    stats = db.get_user_performance_stats(user_id)
    if not closed:
        await target_msg.answer("📜 Savdo tarixingiz hozircha bo'sh.")
        return
    lines = [
        f"📜 <b>SAVDO TARIXI (Oxirgi {len(closed)} ta bitim)</b>",
        f"Win Rate: <b>{stats['win_rate']}%</b> | Jami PnL: <b>{stats['realized_pnl']:+.2f} USD</b>",
        "━━━━━━━━━━━━━━━━━━━━━━",
    ]
    for p in closed:
        ic = "✅" if p["pnl"] >= 0 else "🛑"
        lines.append(
            f"{ic} <b>#{p['ticket']} {p['symbol']}</b> ({p['side']} {p['lot_size']}) "
            f"<code>{p['open_price']} → {p['close_price']}</code> | <b>{p['pnl']:+.2f}$</b> ({p.get('close_reason', '')})"
        )
    await target_msg.answer("\n".join(lines), parse_mode=ParseMode.HTML)


@router.callback_query(F.data == "menu_positions")
async def cb_menu_positions(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    await cb.answer()
    await _send_open_positions(cb.message, user["telegram_id"])


@router.callback_query(F.data == "menu_history")
async def cb_menu_history(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    await cb.answer()
    await _send_trade_history(cb.message, user["telegram_id"])


@router.callback_query(F.data == "menu_strategy")
async def cb_menu_strategy(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    await cb.answer()
    await _send_strategy_selector(cb.message, user)


@router.callback_query(F.data == "menu_profile")
async def cb_menu_profile(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    await cb.answer()
    await _send_profile_card(cb.message, user)


@router.callback_query(F.data.startswith("scan_sym:"))
async def cb_scan_symbol(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    symbol = cb.data.split(":", 1)[1].upper()
    await cb.answer(f"{symbol} tahlil qilinmoqda...")
    await _generate_and_send_signal(cb.message, user, symbol)


@router.callback_query(F.data.startswith("sig_refresh:"))
async def cb_refresh_signal(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    symbol = cb.data.split(":", 1)[1].upper()
    await cb.answer(f"{symbol} yangilanmoqda...")
    await market_feed.refresh_realtime_spot_quotes()
    acc = await broker.get_account_summary(user["telegram_id"])
    candles, source = await market_feed.fetch_candles(symbol, user["default_timeframe"])
    quote = market_feed.get_quote(symbol)
    a = await analyze_symbol(
        symbol=symbol,
        timeframe=user["default_timeframe"],
        candles=candles,
        quote=quote,
        balance=acc["balance"],
        risk_percent=user["risk_percent"],
        strategy=user["selected_strategy"],
        language=user.get("language", "uz"),
        data_source=source,
    )
    saved = db.create_signal(user["telegram_id"], a)
    try:
        await cb.message.edit_text(
            format_qara_signal_message(saved),
            parse_mode=ParseMode.HTML,
            reply_markup=build_signal_keyboard(saved, user),
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("sig_confirm:"))
async def cb_confirm_signal(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    sig_id = int(cb.data.split(":", 1)[1])
    try:
        res = await broker.execute_confirmed_signal(user_id=user["telegram_id"], signal_id=sig_id)
        pos = res["position"]
        await cb.answer("✅ Bitim muvaffaqiyatli ochildi!", show_alert=True)
        await cb.message.edit_text(
            cb.message.html_text
            + f"\n\n✅ <b>TASDIQLANDI VA OCHILDI!</b>\n"
            f"🎫 Ticket: <code>#{pos['ticket']}</code> | Kirish: <code>{pos['open_price']}</code> | Lot: <code>{pos['lot_size']}</code>",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await cb.answer(f"Xatolik: {exc}", show_alert=True)


@router.callback_query(F.data.startswith("sig_reject:"))
async def cb_reject_signal(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    sig_id = int(cb.data.split(":", 1)[1])
    sig = db.get_signal(sig_id, user_id=user["telegram_id"])
    if not sig or sig["status"] != "PENDING":
        await cb.answer("Bu signal allaqachon ko'rib chiqilgan.", show_alert=True)
        return
    db.mark_signal_status(sig_id, user["telegram_id"], "REJECTED")
    await cb.answer("Signal rad etildi.")
    await cb.message.edit_text(
        cb.message.html_text + "\n\n❌ <b>RAD ETILDI</b>",
        parse_mode=ParseMode.HTML,
    )


@router.callback_query(F.data.startswith("pos_refresh:"))
async def cb_refresh_position(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    ticket = int(cb.data.split(":", 1)[1])
    await market_feed.refresh_realtime_spot_quotes()
    broker.refresh_all_open_positions()
    p = db.get_position(ticket, user_id=user["telegram_id"])
    if not p or p["status"] != "OPEN":
        await cb.answer("Bitim allaqachon yopilgan!", show_alert=True)
        return
    text, kb = _format_position_card(p)
    await cb.answer(f"Jonli PnL: {p['pnl']:+.2f} USD")
    try:
        await cb.message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except Exception:
        pass


@router.callback_query(F.data.startswith("pos_close:"))
async def cb_close_position(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    ticket = int(cb.data.split(":", 1)[1])
    try:
        closed = await broker.close_position(user["telegram_id"], ticket, reason="TELEGRAM_MANUAL")
        await cb.answer("Bitim yopildi!", show_alert=True)
        await cb.message.edit_text(
            f"🔒 <b>Bitim #{ticket} ({closed['symbol']}) yopildi!</b>\n"
            f"Yopilish narxi: <code>{closed['close_price']}</code> | PnL: <b>{closed['pnl']:+.2f} USD</b>",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await cb.answer(f"Xatolik: {exc}", show_alert=True)


@router.callback_query(F.data.startswith("pos_be:"))
async def cb_breakeven_position(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    ticket = int(cb.data.split(":", 1)[1])
    try:
        updated = await broker.move_to_breakeven(user["telegram_id"], ticket)
        await cb.answer("Stop Loss kirish narxiga (Breakeven) ko'chirildi!", show_alert=True)
        await cb.message.reply(
            f"🛡 Bitim <b>#{ticket} ({updated['symbol']})</b> SL=<code>{updated['stop_loss']}</code> (Breakeven) ga o'tkazildi.",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await cb.answer(f"Xatolik: {exc}", show_alert=True)


@router.callback_query(F.data == "menu_connect_mt5")
async def cb_menu_connect_mt5(cb: CallbackQuery) -> None:
    user = _bind_user_from_tg(cb.from_user)
    await cb.answer()
    node = db.get_mt5_node_status(user["telegram_id"]) or {}
    if user.get("mt5_login"):
        online = "🟢 ONLINE" if node.get("online") else "🟡 Connector kutilmoqda"
        status_line = f"✅ Saqlangan hisob: <code>{user['mt5_login']}</code> ({user['mt5_server']}) • {online}\n\n"
    else:
        status_line = "ℹ️ Hozir shaxsiy <b>Demo Simulyator ($10,000)</b> rejimidasiz.\n\n"
    rows = []
    wb = _webapp_button_for_user(user, "🔐 Mini App ichida xavfsiz ulash")
    if wb:
        rows.append([wb])
    await cb.message.answer(
        f"🔗 <b>MT5 / Exness Savdo Hisobini Ulash</b> (MetaApi kerak emas!)\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{status_line}"
        f"1️⃣ MT5 ma'lumotlaringizni yuboring:\n"
        f"<code>/connect LOGIN PAROL Exness-MT5Trial15 m</code>\n"
        f"2️⃣ Shaxsiy Connector tokeningizni oling: <code>/mytoken</code>\n"
        f"3️⃣ <b>QaraAI_Connector.mq5</b> EA ni MT5 ga qo'ying yoki GitHub Actions bulut worker'ini ishga tushiring.\n\n"
        f"🔐 <b>Xavfsizlik:</b> Xabaringiz darhol o'chiriladi, parol AES-Fernet bilan shifrlanadi.\n"
        f"🔄 Qayta simulyatorga o'tish: <code>/simulator</code>",
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
    )


def _connector_instructions(user_id: int) -> str:
    base = resolve_public_webapp_url() or "https://SIZNING-DOMEN.up.railway.app"
    return (
        f"🛰 <b>QARA MT5 Connector</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔑 Token: <code>{create_connector_token(user_id)}</code>\n"
        f"🌐 Server: <code>{base}</code>\n\n"
        f"<b>A) MT5 terminal (PC/VPS) orqali:</b>\n"
        f"• <a href='{base}/api/connector/ea.mq5'>QaraAI_Connector.mq5</a> ni yuklab oling → MQL5/Experts ga qo'ying\n"
        f"• Tools → Options → Expert Advisors → <i>Allow WebRequest</i> ga <code>{base}</code> ni qo'shing\n"
        f"• EA ni grafikka tashlab, token va serverni kiriting\n\n"
        f"<b>B) 24/7 tekin GitHub Actions bulut:</b>\n"
        f"• Repo → Settings → Secrets → <code>QARA_SERVER_URL</code> va <code>QARA_CONNECTOR_TOKEN</code>\n"
        f"• Actions → <i>MT5 Cloud Bridge</i> → Run workflow\n\n"
        f"⚠️ Tokenni hech kimga bermang!"
    )


@router.message(Command("mytoken"))
async def cmd_my_token(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    await message.answer(
        _connector_instructions(user["telegram_id"]),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


@router.message(Command("connect"))
async def cmd_connect(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    parts = (message.text or "").split()
    if len(parts) < 4:
        await message.answer(
            "Format: <code>/connect LOGIN PAROL SERVER [SUFFIX]</code>\n"
            "Misol: <code>/connect 18549201 Parol123 Exness-MT5Trial15 m</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    login, password, server = parts[1], parts[2], parts[3]
    suffix = parts[4] if len(parts) >= 5 else "m"
    try:
        await message.delete()
    except Exception:
        pass

    try:
        db.save_direct_mt5_credentials(
            user_id=user["telegram_id"],
            login=login,
            password=password,
            server=server,
            symbol_suffix=suffix,
        )
        await message.answer(
            f"✅ <b>MT5 hisob saqlandi!</b>\n"
            f"👤 Login: <code>{login}</code> | Server: <code>{server}</code>\n\n"
            + _connector_instructions(user["telegram_id"]),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except Exception as exc:
        await message.answer(f"❌ <b>Xatolik:</b> {exc}", parse_mode=ParseMode.HTML)


@router.message(Command("simulator"))
async def cmd_simulator(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    db.update_user_settings(user["telegram_id"], {"broker_mode": "simulator"})
    await message.answer("🔄 Profilingiz shaxsiy <b>Demo Simulyator ($10,000)</b> rejimiga o'tkazildi.", parse_mode=ParseMode.HTML)


# Reply Keyboard tugmalarini ushlash
@router.message(F.text)
async def handle_keyboard_or_chat(message: Message) -> None:
    user = _bind_user_from_tg(message.from_user)
    txt = (message.text or "").strip()

    if txt == "⚡ Signal XAUUSD":
        await _generate_and_send_signal(message, user, "XAUUSD")
        return
    if txt == "⚡ Signal BTCUSD":
        await _generate_and_send_signal(message, user, "BTCUSD")
        return
    if txt == "📡 Jonli Narxlar":
        await cmd_prices(message)
        return
    if txt == "📂 Ochiq Bitimlar":
        await _send_open_positions(message, user["telegram_id"])
        return
    if txt == "📜 Savdo Tarixi":
        await _send_trade_history(message, user["telegram_id"])
        return
    if txt == "🎯 Strategiyalar":
        await _send_strategy_selector(message, user)
        return
    if txt == "👤 Profil & MT5 Ulash":
        await _send_profile_card(message, user)
        return
    if txt == "📓 Jurnal":
        await cmd_journal(message)
        return
    if txt == "🎓 Ta'lim (/learn)":
        await cmd_learn(message)
        return

    await market_feed.refresh_realtime_spot_quotes()
    acc = await broker.get_account_summary(user["telegram_id"])
    reply = await answer_qara_ai_chat(
        question=txt,
        quotes=market_feed.get_all_quotes(),
        open_positions=db.list_positions(user["telegram_id"], "OPEN"),
        pending_signals=db.list_signals(user["telegram_id"], "PENDING"),
        account=acc,
        language=user.get("language", "uz"),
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
