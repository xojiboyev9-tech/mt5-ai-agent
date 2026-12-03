"""
QARA AI TRADER — Multi-User (Telegram ID asosida izolatsiyalangan) SQLite Ma'lumotlar Bazasi.
- Har bir foydalanuvchi `telegram_id` orqali alohida profilga, savdo hisobiga, tanlangan strategiyasiga,
  signallariga, ochiq/yopiq savdo tarixiga va savdo kundaligiga (Trading Journal) ega.
- Barcha maxfiy token va kalitlar `security.encrypt_secret()` (Fernet AES-128-CBC + HMAC) yordamida
  shifrlangan holda saqlanadi!
- Xavfsizlik auditi jadvali (`audit_logs`) barcha muhim amallarni qayd qilib boradi.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from security import (
    decrypt_secret,
    encrypt_secret,
    is_admin_telegram_id,
    mask_secret,
)

DB_PATH = Path(os.getenv("DB_PATH", Path(__file__).parent / "qara_trader.db"))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    default_bal = float(os.getenv("DEMO_INITIAL_BALANCE", "10000.0"))
    default_risk = float(os.getenv("DEFAULT_RISK_PERCENT", "1.0"))
    max_daily = float(os.getenv("MAX_DAILY_RISK_PERCENT", "4.0"))

    with get_conn() as conn:
        conn.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                first_name TEXT DEFAULT '',
                language TEXT DEFAULT 'uz',
                role TEXT DEFAULT 'trader', -- trader | admin
                is_blocked INTEGER DEFAULT 0,
                selected_strategy TEXT DEFAULT 'SMC_ICT',
                default_timeframe TEXT DEFAULT 'M15',
                risk_percent REAL DEFAULT {default_risk},
                max_daily_risk_percent REAL DEFAULT {max_daily},
                min_confidence INTEGER DEFAULT 74,
                auto_scan_enabled INTEGER DEFAULT 1,
                broker_mode TEXT DEFAULT 'simulator', -- simulator | metaapi | mt5_bridge
                demo_balance REAL DEFAULT {default_bal},
                initial_balance REAL DEFAULT {default_bal},
                mt5_login TEXT DEFAULT '',
                mt5_server TEXT DEFAULT '',
                mt5_account_name TEXT DEFAULT '',
                mt5_symbol_suffix TEXT DEFAULT 'm',
                metaapi_account_id TEXT DEFAULT '',
                metaapi_token_enc TEXT DEFAULT '',
                mt5_bridge_url TEXT DEFAULT '',
                mt5_bridge_secret_enc TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                last_active_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL DEFAULT 'M15',
                strategy TEXT NOT NULL DEFAULT 'SMC_ICT',
                side TEXT NOT NULL, -- BUY | SELL
                trend TEXT NOT NULL DEFAULT 'BULLISH',
                entry_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                tp1 REAL NOT NULL,
                tp2 REAL NOT NULL,
                tp3 REAL NOT NULL,
                take_profit REAL NOT NULL, -- Asosiy MT5 TP (odatda TP2)
                lot_size REAL NOT NULL DEFAULT 0.10,
                risk_reward REAL NOT NULL DEFAULT 2.2,
                confidence INTEGER NOT NULL DEFAULT 78,
                risk_level TEXT NOT NULL DEFAULT 'ORTACHA (1% Risk)',
                reasoning TEXT NOT NULL,
                confirmations_json TEXT NOT NULL DEFAULT '[]',
                indicators_json TEXT NOT NULL DEFAULT '{{}}',
                status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING | EXECUTED | REJECTED | EXPIRED
                position_ticket INTEGER,
                created_at TEXT NOT NULL,
                decided_at TEXT,
                FOREIGN KEY (user_id) REFERENCES users(telegram_id)
            );

            CREATE TABLE IF NOT EXISTS positions (
                ticket INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                external_id TEXT,
                signal_id INTEGER,
                symbol TEXT NOT NULL,
                strategy TEXT NOT NULL DEFAULT 'SMC_ICT',
                side TEXT NOT NULL,
                lot_size REAL NOT NULL,
                open_price REAL NOT NULL,
                current_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                tp1 REAL NOT NULL DEFAULT 0.0,
                tp2 REAL NOT NULL DEFAULT 0.0,
                tp3 REAL NOT NULL DEFAULT 0.0,
                take_profit REAL NOT NULL,
                pnl REAL NOT NULL DEFAULT 0.0,
                status TEXT NOT NULL DEFAULT 'OPEN', -- OPEN | CLOSED
                close_reason TEXT,
                opened_at TEXT NOT NULL,
                closed_at TEXT,
                close_price REAL,
                FOREIGN KEY (user_id) REFERENCES users(telegram_id)
            );

            CREATE TABLE IF NOT EXISTS journal_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                symbol TEXT NOT NULL DEFAULT 'XAUUSD',
                emotion TEXT NOT NULL DEFAULT 'Intizomli',
                note TEXT NOT NULL,
                lesson TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(telegram_id)
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS mt5_nodes (
                user_id INTEGER PRIMARY KEY,
                mt5_login TEXT DEFAULT '',
                mt5_server TEXT DEFAULT '',
                currency TEXT DEFAULT 'USD',
                balance REAL DEFAULT 0.0,
                equity REAL DEFAULT 0.0,
                floating_pnl REAL DEFAULT 0.0,
                used_margin REAL DEFAULT 0.0,
                free_margin REAL DEFAULT 0.0,
                mt5_password_enc TEXT DEFAULT '',
                node_source TEXT DEFAULT 'github_actions', -- github_actions | mql5_ea
                last_heartbeat TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(telegram_id)
            );

            CREATE TABLE IF NOT EXISTS mt5_commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL, -- OPEN | CLOSE | BREAKEVEN
                position_ticket INTEGER,
                external_ticket TEXT DEFAULT '',
                symbol TEXT NOT NULL DEFAULT '',
                side TEXT NOT NULL DEFAULT '',
                lot_size REAL NOT NULL DEFAULT 0.01,
                stop_loss REAL NOT NULL DEFAULT 0.0,
                take_profit REAL NOT NULL DEFAULT 0.0,
                comment TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'QUEUED', -- QUEUED | SENT | EXECUTED | FAILED
                error_msg TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                executed_at TEXT
            );
            """
        )
        conn.commit()


def log_audit(user_id: int, action: str, detail: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO audit_logs (user_id, action, detail, created_at) VALUES (?, ?, ?, ?)",
            (int(user_id), action, detail[:300], utc_now_iso()),
        )
        conn.commit()


def ensure_user(
    telegram_id: int,
    username: str = "",
    first_name: str = "",
    language: str = "uz",
) -> dict[str, Any]:
    now = utc_now_iso()
    role = "admin" if is_admin_telegram_id(int(telegram_id)) else "trader"
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE telegram_id = ?", (int(telegram_id),)
        ).fetchone()
        if not row:
            conn.execute(
                """
                INSERT INTO users (
                    telegram_id, username, first_name, language, role, created_at, last_active_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(telegram_id),
                    username or "",
                    first_name or "Trader",
                    language or "uz",
                    role,
                    now,
                    now,
                ),
            )
            conn.commit()
            log_audit(int(telegram_id), "USER_REGISTERED", f"role={role} username={username}")
        else:
            # Admin roli Railway ADMIN_CHAT_ID ga qarab har doim sinxronlanadi
            effective_role = "admin" if is_admin_telegram_id(int(telegram_id)) else row["role"]
            conn.execute(
                """
                UPDATE users
                SET username = COALESCE(NULLIF(?, ''), username),
                    first_name = COALESCE(NULLIF(?, ''), first_name),
                    role = ?,
                    last_active_at = ?
                WHERE telegram_id = ?
                """,
                (username or "", first_name or "", effective_role, now, int(telegram_id)),
            )
            conn.commit()
        updated = conn.execute(
            "SELECT * FROM users WHERE telegram_id = ?", (int(telegram_id),)
        ).fetchone()
        return _sanitize_user_row(updated)


def _sanitize_user_row(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    tok_plain = decrypt_secret(d.pop("metaapi_token_enc", "")) or os.getenv("METAAPI_TOKEN", "")
    bridge_sec_plain = decrypt_secret(d.pop("mt5_bridge_secret_enc", ""))
    d["is_admin"] = d.get("role") == "admin" or is_admin_telegram_id(int(d["telegram_id"]))
    d["is_blocked"] = bool(d.get("is_blocked", 0))
    d["auto_scan_enabled"] = bool(d.get("auto_scan_enabled", 1))
    d["metaapi_configured"] = bool(tok_plain and d.get("metaapi_account_id"))
    d["metaapi_token_masked"] = mask_secret(tok_plain)
    d["bridge_secret_configured"] = bool(bridge_sec_plain)
    return d


def get_user_decrypted_secrets(telegram_id: int) -> dict[str, str]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT metaapi_token_enc, metaapi_account_id, mt5_bridge_url, mt5_bridge_secret_enc "
            "FROM users WHERE telegram_id = ?",
            (int(telegram_id),),
        ).fetchone()
        if not row:
            return {
                "metaapi_token": os.getenv("METAAPI_TOKEN", ""),
                "metaapi_account_id": "",
                "mt5_bridge_url": "",
                "mt5_bridge_secret": "",
            }
        return {
            "metaapi_token": decrypt_secret(row["metaapi_token_enc"]) or os.getenv("METAAPI_TOKEN", ""),
            "metaapi_account_id": row["metaapi_account_id"] or "",
            "mt5_bridge_url": row["mt5_bridge_url"] or "",
            "mt5_bridge_secret": decrypt_secret(row["mt5_bridge_secret_enc"]),
        }


def get_user(telegram_id: int) -> dict[str, Any]:
    return ensure_user(telegram_id)


def list_active_auto_scan_users() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM users WHERE auto_scan_enabled = 1 AND is_blocked = 0"
        ).fetchall()
        return [_sanitize_user_row(r) for r in rows]


def list_all_users_for_admin() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM users ORDER BY last_active_at DESC LIMIT 200"
        ).fetchall()
        out = []
        for r in rows:
            u = _sanitize_user_row(r)
            stats = get_user_performance_stats(u["telegram_id"])
            u["stats"] = stats
            out.append(u)
        return out


def update_user_settings(telegram_id: int, updates: dict[str, Any]) -> dict[str, Any]:
    ensure_user(telegram_id)
    direct_fields = {
        "language",
        "selected_strategy",
        "default_timeframe",
        "risk_percent",
        "max_daily_risk_percent",
        "min_confidence",
        "auto_scan_enabled",
        "broker_mode",
        "demo_balance",
        "initial_balance",
        "mt5_login",
        "mt5_server",
        "mt5_account_name",
        "mt5_symbol_suffix",
        "metaapi_account_id",
        "mt5_bridge_url",
    }
    sets: list[str] = []
    vals: list[Any] = []

    for k, v in updates.items():
        if v is None:
            continue
        if k == "metaapi_token" and str(v).strip():
            sets.append("metaapi_token_enc = ?")
            vals.append(encrypt_secret(str(v).strip()))
        elif k == "mt5_bridge_secret" and str(v).strip():
            sets.append("mt5_bridge_secret_enc = ?")
            vals.append(encrypt_secret(str(v).strip()))
        elif k in direct_fields:
            if k == "auto_scan_enabled":
                sets.append("auto_scan_enabled = ?")
                vals.append(1 if bool(v) else 0)
            elif k == "risk_percent":
                # Risk qoidasi: 0.1% dan 5.0% gacha cheklash (tavsiya 1%-2%)
                sets.append("risk_percent = ?")
                vals.append(round(max(0.1, min(float(v), 5.0)), 2))
            else:
                sets.append(f"{k} = ?")
                vals.append(v)

    if sets:
        vals.append(int(telegram_id))
        with get_conn() as conn:
            conn.execute(
                f"UPDATE users SET {', '.join(sets)} WHERE telegram_id = ?",
                tuple(vals),
            )
            conn.commit()
        log_audit(int(telegram_id), "SETTINGS_UPDATED", ",".join(updates.keys()))

    return get_user(telegram_id)


def _signal_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["indicators"] = json.loads(d.pop("indicators_json", "{}") or "{}")
    except json.JSONDecodeError:
        d["indicators"] = {}
    try:
        d["confirmations"] = json.loads(d.pop("confirmations_json", "[]") or "[]")
    except json.JSONDecodeError:
        d["confirmations"] = []
    return d


def create_signal(user_id: int, data: dict[str, Any]) -> dict[str, Any]:
    ensure_user(user_id)
    now = utc_now_iso()
    indicators_json = json.dumps(data.get("indicators", {}), ensure_ascii=False)
    confirmations_json = json.dumps(data.get("confirmations", []), ensure_ascii=False)
    with get_conn() as conn:
        conn.execute(
            "UPDATE signals SET status = 'EXPIRED', decided_at = ? "
            "WHERE user_id = ? AND symbol = ? AND status = 'PENDING'",
            (now, int(user_id), data["symbol"]),
        )
        cur = conn.execute(
            """
            INSERT INTO signals (
                user_id, symbol, timeframe, strategy, side, trend,
                entry_price, stop_loss, tp1, tp2, tp3, take_profit,
                lot_size, risk_reward, confidence, risk_level, reasoning,
                confirmations_json, indicators_json, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            (
                int(user_id),
                data["symbol"],
                data.get("timeframe", "M15"),
                data.get("strategy", "SMC_ICT"),
                data["side"],
                data.get("trend", "BULLISH"),
                float(data["entry_price"]),
                float(data["stop_loss"]),
                float(data.get("tp1", data["take_profit"])),
                float(data.get("tp2", data["take_profit"])),
                float(data.get("tp3", data["take_profit"])),
                float(data["take_profit"]),
                float(data["lot_size"]),
                float(data["risk_reward"]),
                int(data["confidence"]),
                data.get("risk_level", "ORTACHA (1% Risk)"),
                data["reasoning"],
                confirmations_json,
                indicators_json,
                now,
            ),
        )
        sig_id = cur.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM signals WHERE id = ?", (sig_id,)).fetchone()
        return _signal_row_to_dict(row)


def get_signal(signal_id: int, user_id: int | None = None) -> dict[str, Any] | None:
    with get_conn() as conn:
        if user_id is not None:
            row = conn.execute(
                "SELECT * FROM signals WHERE id = ? AND user_id = ?",
                (int(signal_id), int(user_id)),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM signals WHERE id = ?", (int(signal_id),)
            ).fetchone()
        return _signal_row_to_dict(row) if row else None


def list_signals(
    user_id: int, status: str | None = None, limit: int = 30
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM signals WHERE user_id = ? AND status = ? ORDER BY id DESC LIMIT ?",
                (int(user_id), status.upper(), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM signals WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (int(user_id), limit),
            ).fetchall()
        return [_signal_row_to_dict(r) for r in rows]


def mark_signal_status(
    signal_id: int,
    user_id: int,
    status: str,
    position_ticket: int | None = None,
) -> dict[str, Any] | None:
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE signals
            SET status = ?, position_ticket = COALESCE(?, position_ticket), decided_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (status.upper(), position_ticket, now, int(signal_id), int(user_id)),
        )
        conn.commit()
    return get_signal(signal_id, user_id=user_id)


def insert_position(user_id: int, data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO positions (
                user_id, external_id, signal_id, symbol, strategy, side, lot_size,
                open_price, current_price, stop_loss, tp1, tp2, tp3, take_profit,
                pnl, status, opened_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'OPEN', ?)
            """,
            (
                int(user_id),
                data.get("external_id"),
                data.get("signal_id"),
                data["symbol"],
                data.get("strategy", "SMC_ICT"),
                data["side"],
                float(data["lot_size"]),
                float(data["open_price"]),
                float(data["open_price"]),
                float(data["stop_loss"]),
                float(data.get("tp1", data["take_profit"])),
                float(data.get("tp2", data["take_profit"])),
                float(data.get("tp3", data["take_profit"])),
                float(data["take_profit"]),
                now,
            ),
        )
        ticket = cur.lastrowid
        conn.commit()
        log_audit(
            int(user_id),
            "ORDER_OPENED",
            f"ticket={ticket} {data['symbol']} {data['side']} lot={data['lot_size']}",
        )
        row = conn.execute("SELECT * FROM positions WHERE ticket = ?", (ticket,)).fetchone()
        return dict(row)


def list_positions(
    user_id: int | None = None, status: str = "OPEN", limit: int = 50
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if user_id is None:
            rows = conn.execute(
                "SELECT * FROM positions WHERE status = ? ORDER BY ticket DESC LIMIT ?",
                (status.upper(), limit),
            ).fetchall()
        elif status.upper() == "ALL":
            rows = conn.execute(
                "SELECT * FROM positions WHERE user_id = ? ORDER BY ticket DESC LIMIT ?",
                (int(user_id), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM positions WHERE user_id = ? AND status = ? ORDER BY ticket DESC LIMIT ?",
                (int(user_id), status.upper(), limit),
            ).fetchall()
        return [dict(r) for r in rows]


def get_position(ticket: int, user_id: int | None = None) -> dict[str, Any] | None:
    with get_conn() as conn:
        if user_id is not None:
            row = conn.execute(
                "SELECT * FROM positions WHERE ticket = ? AND user_id = ?",
                (int(ticket), int(user_id)),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM positions WHERE ticket = ?", (int(ticket),)
            ).fetchone()
        return dict(row) if row else None


def update_open_position_price(ticket: int, current_price: float, pnl: float) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE positions SET current_price = ?, pnl = ? WHERE ticket = ? AND status = 'OPEN'",
            (round(current_price, 5), round(pnl, 2), int(ticket)),
        )
        conn.commit()


def update_position_sl_tp(
    ticket: int, user_id: int, stop_loss: float, take_profit: float
) -> dict[str, Any] | None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE positions SET stop_loss = ?, take_profit = ? "
            "WHERE ticket = ? AND user_id = ? AND status = 'OPEN'",
            (float(stop_loss), float(take_profit), int(ticket), int(user_id)),
        )
        conn.commit()
    log_audit(int(user_id), "POSITION_SL_TP_UPDATED", f"ticket={ticket} sl={stop_loss}")
    return get_position(ticket, user_id=user_id)


def close_position_db(
    ticket: int,
    close_price: float,
    pnl: float,
    reason: str = "MANUAL",
) -> dict[str, Any] | None:
    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM positions WHERE ticket = ? AND status = 'OPEN'",
            (int(ticket),),
        ).fetchone()
        if not row:
            return None
        uid = int(row["user_id"])
        conn.execute(
            """
            UPDATE positions
            SET status = 'CLOSED', close_price = ?, current_price = ?, pnl = ?,
                close_reason = ?, closed_at = ?
            WHERE ticket = ?
            """,
            (round(close_price, 5), round(close_price, 5), round(pnl, 2), reason, now, int(ticket)),
        )
        u_row = conn.execute(
            "SELECT demo_balance FROM users WHERE telegram_id = ?", (uid,)
        ).fetchone()
        cur_bal = float(u_row["demo_balance"]) if u_row else 10000.0
        new_bal = round(cur_bal + pnl, 2)
        conn.execute(
            "UPDATE users SET demo_balance = ? WHERE telegram_id = ?",
            (new_bal, uid),
        )
        conn.commit()
    log_audit(uid, "ORDER_CLOSED", f"ticket={ticket} reason={reason} pnl={pnl:+.2f}")
    return get_position(ticket)


def get_user_performance_stats(user_id: int) -> dict[str, Any]:
    today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_conn() as conn:
        closed = conn.execute(
            "SELECT pnl, closed_at FROM positions WHERE user_id = ? AND status = 'CLOSED'",
            (int(user_id),),
        ).fetchall()
        pending_count = conn.execute(
            "SELECT COUNT(*) AS c FROM signals WHERE user_id = ? AND status = 'PENDING'",
            (int(user_id),),
        ).fetchone()["c"]
        open_rows = conn.execute(
            "SELECT pnl FROM positions WHERE user_id = ? AND status = 'OPEN'",
            (int(user_id),),
        ).fetchall()
        u_row = conn.execute(
            "SELECT initial_balance, demo_balance FROM users WHERE telegram_id = ?",
            (int(user_id),),
        ).fetchone()

    total_closed = len(closed)
    wins = sum(1 for r in closed if r["pnl"] > 0)
    losses = sum(1 for r in closed if r["pnl"] <= 0)
    realized_pnl = round(sum(r["pnl"] for r in closed), 2)
    floating_pnl = round(sum(r["pnl"] for r in open_rows), 2)
    win_rate = round((wins / total_closed) * 100, 1) if total_closed > 0 else 0.0

    daily_pnl = round(
        sum(
            r["pnl"]
            for r in closed
            if (r["closed_at"] or "").startswith(today_prefix)
        )
        + floating_pnl,
        2,
    )
    init_bal = float(u_row["initial_balance"]) if u_row else 10000.0
    cur_eq = (float(u_row["demo_balance"]) if u_row else 10000.0) + floating_pnl
    drawdown_pct = round(max(0.0, ((init_bal - cur_eq) / init_bal) * 100.0), 2) if init_bal > 0 else 0.0

    gross_profit = sum(r["pnl"] for r in closed if r["pnl"] > 0)
    gross_loss = abs(sum(r["pnl"] for r in closed if r["pnl"] < 0))
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (round(gross_profit, 2) if gross_profit > 0 else 0.0)

    return {
        "total_closed": total_closed,
        "wins": wins,
        "losses": losses,
        "win_rate": win_rate,
        "profit_factor": profit_factor,
        "realized_pnl": realized_pnl,
        "floating_pnl": floating_pnl,
        "daily_pnl": daily_pnl,
        "drawdown_pct": drawdown_pct,
        "open_count": len(open_rows),
        "pending_signals": pending_count,
    }


def add_journal_entry(
    user_id: int, symbol: str, emotion: str, note: str, lesson: str = ""
) -> dict[str, Any]:
    ensure_user(user_id)
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO journal_entries (user_id, symbol, emotion, note, lesson, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (int(user_id), symbol.upper(), emotion, note, lesson, now),
        )
        jid = cur.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM journal_entries WHERE id = ?", (jid,)).fetchone()
        return dict(row)


def list_journal_entries(user_id: int, limit: int = 30) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM journal_entries WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (int(user_id), limit),
        ).fetchall()
        return [dict(r) for r in rows]


def list_audit_logs(user_id: int | None = None, limit: int = 40) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if user_id is not None:
            rows = conn.execute(
                "SELECT * FROM audit_logs WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (int(user_id), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


# =====================================================================
# O'ZIMIZNING MT5 DIRECT CONNECTOR (GITHUB ACTIONS WORKER & MQL5 EA)
# =====================================================================

def save_direct_mt5_credentials(
    user_id: int,
    login: str,
    password: str,
    server: str,
    symbol_suffix: str = "m",
) -> dict[str, Any]:
    """
    MetaApi'siz to'g'ridan-to'g'ri ulanish uchun foydalanuvchining MT5 Login/Server va
    AES-Fernet bilan shifrlangan parolini saqlaydi (faqat foydalanuvchining o'z GitHub Worker'i o'qiy oladi).
    """
    ensure_user(user_id)
    now = utc_now_iso()
    enc_pass = encrypt_secret(password)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO mt5_nodes (user_id, mt5_login, mt5_server, mt5_password_enc, last_heartbeat)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                mt5_login = excluded.mt5_login,
                mt5_server = excluded.mt5_server,
                mt5_password_enc = excluded.mt5_password_enc
            """,
            (int(user_id), str(login).strip(), str(server).strip(), enc_pass, "1970-01-01T00:00:00+00:00"),
        )
        conn.execute(
            """
            UPDATE users
            SET broker_mode = 'mt5_direct',
                mt5_login = ?,
                mt5_server = ?,
                mt5_symbol_suffix = ?
            WHERE telegram_id = ?
            """,
            (str(login).strip(), str(server).strip(), symbol_suffix.strip(), int(user_id)),
        )
        conn.commit()
    log_audit(int(user_id), "MT5_DIRECT_SAVED", f"login={login} server={server}")
    return get_user(user_id)


def get_mt5_node_credentials_for_worker(user_id: int) -> dict[str, str]:
    u = get_user(user_id)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT mt5_login, mt5_server, mt5_password_enc FROM mt5_nodes WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
        return {
            "login": (row["mt5_login"] if row else u.get("mt5_login", "")) or "",
            "server": (row["mt5_server"] if row else u.get("mt5_server", "")) or "",
            "password": decrypt_secret(row["mt5_password_enc"]) if row else "",
            "symbol_suffix": u.get("mt5_symbol_suffix", "m"),
        }


def update_mt5_node_heartbeat(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    ensure_user(user_id)
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO mt5_nodes (
                user_id, mt5_login, mt5_server, currency, balance, equity,
                floating_pnl, used_margin, free_margin, node_source, last_heartbeat
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                mt5_login = COALESCE(NULLIF(excluded.mt5_login, ''), mt5_nodes.mt5_login),
                mt5_server = COALESCE(NULLIF(excluded.mt5_server, ''), mt5_nodes.mt5_server),
                currency = excluded.currency,
                balance = excluded.balance,
                equity = excluded.equity,
                floating_pnl = excluded.floating_pnl,
                used_margin = excluded.used_margin,
                free_margin = excluded.free_margin,
                node_source = excluded.node_source,
                last_heartbeat = excluded.last_heartbeat
            """,
            (
                int(user_id),
                str(payload.get("login", "")),
                str(payload.get("server", "")),
                str(payload.get("currency", "USD")),
                float(payload.get("balance", 0.0)),
                float(payload.get("equity", 0.0)),
                float(payload.get("floating_pnl", 0.0)),
                float(payload.get("used_margin", 0.0)),
                float(payload.get("free_margin", 0.0)),
                str(payload.get("node_source", "github_actions")),
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM mt5_nodes WHERE user_id = ?", (int(user_id),)).fetchone()
        return dict(row)


def get_mt5_node_status(user_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM mt5_nodes WHERE user_id = ?", (int(user_id),)).fetchone()
        if not row:
            return None
        d = dict(row)
        d.pop("mt5_password_enc", None)
        try:
            hb = datetime.fromisoformat(d["last_heartbeat"])
            age_sec = (datetime.now(timezone.utc) - hb).total_seconds()
            d["online"] = age_sec < 45
            d["age_seconds"] = int(max(0, age_sec))
        except Exception:
            d["online"] = False
            d["age_seconds"] = 999999
        return d


def enqueue_mt5_command(user_id: int, cmd: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO mt5_commands (
                user_id, action, position_ticket, external_ticket,
                symbol, side, lot_size, stop_loss, take_profit, comment, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', ?)
            """,
            (
                int(user_id),
                cmd["action"].upper(),
                cmd.get("position_ticket"),
                str(cmd.get("external_ticket") or ""),
                str(cmd.get("symbol") or ""),
                str(cmd.get("side") or ""),
                float(cmd.get("lot_size") or 0.01),
                float(cmd.get("stop_loss") or 0.0),
                float(cmd.get("take_profit") or 0.0),
                str(cmd.get("comment") or "QARA_AI"),
                now,
            ),
        )
        cid = cur.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM mt5_commands WHERE id = ?", (cid,)).fetchone()
        return dict(row)


def pop_queued_mt5_commands(user_id: int, limit: int = 10) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM mt5_commands WHERE user_id = ? AND status = 'QUEUED' ORDER BY id ASC LIMIT ?",
            (int(user_id), limit),
        ).fetchall()
        ids = [r["id"] for r in rows]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE mt5_commands SET status = 'SENT' WHERE id IN ({placeholders})",
                tuple(ids),
            )
            conn.commit()
        return [dict(r) for r in rows]


def complete_mt5_command(
    cmd_id: int,
    user_id: int,
    success: bool,
    external_ticket: str = "",
    fill_price: float | None = None,
    error_msg: str = "",
) -> dict[str, Any] | None:
    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM mt5_commands WHERE id = ? AND user_id = ?",
            (int(cmd_id), int(user_id)),
        ).fetchone()
        if not row:
            return None
        new_status = "EXECUTED" if success else "FAILED"
        conn.execute(
            """
            UPDATE mt5_commands
            SET status = ?, external_ticket = COALESCE(NULLIF(?, ''), external_ticket),
                error_msg = ?, executed_at = ?
            WHERE id = ?
            """,
            (new_status, str(external_ticket), error_msg[:250], now, int(cmd_id)),
        )
        if success and row["position_ticket"]:
            if row["action"] == "OPEN" and external_ticket:
                if fill_price and fill_price > 0:
                    conn.execute(
                        "UPDATE positions SET external_id = ?, open_price = ? WHERE ticket = ? AND user_id = ?",
                        (str(external_ticket), float(fill_price), int(row["position_ticket"]), int(user_id)),
                    )
                else:
                    conn.execute(
                        "UPDATE positions SET external_id = ? WHERE ticket = ? AND user_id = ?",
                        (str(external_ticket), int(row["position_ticket"]), int(user_id)),
                    )
        conn.commit()
        updated = conn.execute("SELECT * FROM mt5_commands WHERE id = ?", (int(cmd_id),)).fetchone()
        return dict(updated)

