"""
MT5 AI Trading Agent — SQLite ma'lumotlar bazasi qatlami.
Barcha signallar, ochiq/yopiq savdo bitimlari va tizim sozlamalarini saqlaydi.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DB_PATH = Path(os.getenv("DB_PATH", Path(__file__).parent / "mt5_agent.db"))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL DEFAULT 'M15',
                side TEXT NOT NULL, -- BUY | SELL
                entry_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                take_profit REAL NOT NULL,
                lot_size REAL NOT NULL DEFAULT 0.10,
                risk_reward REAL NOT NULL DEFAULT 2.0,
                confidence INTEGER NOT NULL DEFAULT 75,
                strategy TEXT NOT NULL DEFAULT 'SMC + Trend Confluence',
                reasoning TEXT NOT NULL,
                indicators_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING | EXECUTED | REJECTED | EXPIRED
                position_ticket INTEGER,
                created_at TEXT NOT NULL,
                decided_at TEXT
            );

            CREATE TABLE IF NOT EXISTS positions (
                ticket INTEGER PRIMARY KEY AUTOINCREMENT,
                external_id TEXT,
                signal_id INTEGER,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL, -- BUY | SELL
                lot_size REAL NOT NULL,
                open_price REAL NOT NULL,
                current_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                take_profit REAL NOT NULL,
                pnl REAL NOT NULL DEFAULT 0.0,
                status TEXT NOT NULL DEFAULT 'OPEN', -- OPEN | CLOSED
                close_reason TEXT,
                opened_at TEXT NOT NULL,
                closed_at TEXT,
                close_price REAL,
                FOREIGN KEY (signal_id) REFERENCES signals(id)
            );
            """
        )

        defaults = {
            "broker_mode": os.getenv("BROKER_MODE", "simulator"),
            "demo_balance": str(float(os.getenv("DEMO_INITIAL_BALANCE", "10000.0"))),
            "initial_balance": str(float(os.getenv("DEMO_INITIAL_BALANCE", "10000.0"))),
            "risk_percent": str(float(os.getenv("DEFAULT_RISK_PERCENT", "1.0"))),
            "default_timeframe": "M15",
            "auto_scan_enabled": "true",
            "confirmation_only": "true",  # Faqat foydalanuvchi tasdiqlaganda MT5 da ochiladi
            "min_confidence": "72",
            "metaapi_token": os.getenv("METAAPI_TOKEN", ""),
            "metaapi_account_id": os.getenv("METAAPI_ACCOUNT_ID", ""),
            "mt5_login": os.getenv("MT5_LOGIN", ""),
            "mt5_server": os.getenv("MT5_SERVER", ""),
            "mt5_account_name": os.getenv("MT5_ACCOUNT_NAME", "Exness MT5 Demo"),
            "mt5_symbol_suffix": os.getenv("MT5_SYMBOL_SUFFIX", ""),
            "mt5_bridge_url": os.getenv("MT5_BRIDGE_URL", "http://127.0.0.1:8090"),
            "mt5_bridge_secret": os.getenv("MT5_BRIDGE_SECRET", ""),
            "admin_chat_id": os.getenv("ADMIN_CHAT_ID", ""),
        }
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (k, v),
            )
        conn.commit()


def get_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def get_all_settings() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        raw = {r["key"]: r["value"] for r in rows}
    return {
        "broker_mode": raw.get("broker_mode", "simulator"),
        "demo_balance": float(raw.get("demo_balance", "10000.0")),
        "initial_balance": float(raw.get("initial_balance", "10000.0")),
        "risk_percent": float(raw.get("risk_percent", "1.0")),
        "default_timeframe": raw.get("default_timeframe", "M15"),
        "auto_scan_enabled": raw.get("auto_scan_enabled", "true").lower() == "true",
        "confirmation_only": True,  # Har doim tasdiqlash orqali ishlaydi
        "min_confidence": int(raw.get("min_confidence", "72")),
        "metaapi_configured": bool(raw.get("metaapi_token") and raw.get("metaapi_account_id")),
        "metaapi_account_id": raw.get("metaapi_account_id", ""),
        "mt5_login": raw.get("mt5_login", ""),
        "mt5_server": raw.get("mt5_server", ""),
        "mt5_account_name": raw.get("mt5_account_name", "Exness MT5 Demo"),
        "mt5_symbol_suffix": raw.get("mt5_symbol_suffix", ""),
        "mt5_bridge_url": raw.get("mt5_bridge_url", "http://127.0.0.1:8090"),
        "admin_chat_id": raw.get("admin_chat_id", ""),
    }


def update_settings(updates: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "broker_mode",
        "demo_balance",
        "initial_balance",
        "risk_percent",
        "default_timeframe",
        "auto_scan_enabled",
        "min_confidence",
        "metaapi_token",
        "metaapi_account_id",
        "mt5_login",
        "mt5_server",
        "mt5_account_name",
        "mt5_symbol_suffix",
        "mt5_bridge_url",
        "mt5_bridge_secret",
        "admin_chat_id",
    }
    with get_conn() as conn:
        for k, v in updates.items():
            if k in allowed and v is not None:
                val_str = str(v).lower() if isinstance(v, bool) else str(v)
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, val_str),
                )
        conn.commit()
    return get_all_settings()


def _signal_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["indicators"] = json.loads(d.pop("indicators_json", "{}") or "{}")
    except json.JSONDecodeError:
        d["indicators"] = {}
    return d


def create_signal(data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    indicators_json = json.dumps(data.get("indicators", {}), ensure_ascii=False)
    with get_conn() as conn:
        # Shu simvol bo'yicha eski PENDING signallarni EXPIRED qilish (tartib saqlash uchun)
        conn.execute(
            "UPDATE signals SET status = 'EXPIRED', decided_at = ? "
            "WHERE symbol = ? AND status = 'PENDING'",
            (now, data["symbol"]),
        )
        cur = conn.execute(
            """
            INSERT INTO signals (
                symbol, timeframe, side, entry_price, stop_loss, take_profit,
                lot_size, risk_reward, confidence, strategy, reasoning,
                indicators_json, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            (
                data["symbol"],
                data.get("timeframe", "M15"),
                data["side"],
                float(data["entry_price"]),
                float(data["stop_loss"]),
                float(data["take_profit"]),
                float(data["lot_size"]),
                float(data["risk_reward"]),
                int(data["confidence"]),
                data.get("strategy", "SMC + EMA + RSI Confluence"),
                data["reasoning"],
                indicators_json,
                now,
            ),
        )
        sig_id = cur.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM signals WHERE id = ?", (sig_id,)).fetchone()
        return _signal_row_to_dict(row)


def get_signal(signal_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM signals WHERE id = ?", (signal_id,)).fetchone()
        return _signal_row_to_dict(row) if row else None


def list_signals(status: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM signals WHERE status = ? ORDER BY id DESC LIMIT ?",
                (status.upper(), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM signals ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_signal_row_to_dict(r) for r in rows]


def mark_signal_status(
    signal_id: int,
    status: str,
    position_ticket: int | None = None,
) -> dict[str, Any] | None:
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE signals
            SET status = ?, position_ticket = COALESCE(?, position_ticket), decided_at = ?
            WHERE id = ?
            """,
            (status.upper(), position_ticket, now, signal_id),
        )
        conn.commit()
    return get_signal(signal_id)


def insert_position(data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO positions (
                external_id, signal_id, symbol, side, lot_size,
                open_price, current_price, stop_loss, take_profit,
                pnl, status, opened_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'OPEN', ?)
            """,
            (
                data.get("external_id"),
                data.get("signal_id"),
                data["symbol"],
                data["side"],
                float(data["lot_size"]),
                float(data["open_price"]),
                float(data["open_price"]),
                float(data["stop_loss"]),
                float(data["take_profit"]),
                now,
            ),
        )
        ticket = cur.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM positions WHERE ticket = ?", (ticket,)).fetchone()
        return dict(row)


def list_positions(status: str = "OPEN", limit: int = 50) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if status.upper() == "ALL":
            rows = conn.execute(
                "SELECT * FROM positions ORDER BY ticket DESC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM positions WHERE status = ? ORDER BY ticket DESC LIMIT ?",
                (status.upper(), limit),
            ).fetchall()
        return [dict(r) for r in rows]


def get_position(ticket: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM positions WHERE ticket = ?", (ticket,)).fetchone()
        return dict(row) if row else None


def update_open_position_price(ticket: int, current_price: float, pnl: float) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE positions SET current_price = ?, pnl = ? WHERE ticket = ? AND status = 'OPEN'",
            (round(current_price, 5), round(pnl, 2), ticket),
        )
        conn.commit()


def update_position_sl_tp(ticket: int, stop_loss: float, take_profit: float) -> dict[str, Any] | None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE positions SET stop_loss = ?, take_profit = ? WHERE ticket = ? AND status = 'OPEN'",
            (float(stop_loss), float(take_profit), ticket),
        )
        conn.commit()
    return get_position(ticket)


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
            (ticket,),
        ).fetchone()
        if not row:
            return None
        conn.execute(
            """
            UPDATE positions
            SET status = 'CLOSED', close_price = ?, current_price = ?, pnl = ?,
                close_reason = ?, closed_at = ?
            WHERE ticket = ?
            """,
            (round(close_price, 5), round(close_price, 5), round(pnl, 2), reason, now, ticket),
        )
        cur_bal = float(
            (conn.execute("SELECT value FROM settings WHERE key = 'demo_balance'").fetchone() or {"value": "10000.0"})["value"]
        )
        new_bal = round(cur_bal + pnl, 2)
        conn.execute(
            "UPDATE settings SET value = ? WHERE key = 'demo_balance'",
            (str(new_bal),),
        )
        conn.commit()
    return get_position(ticket)


def get_performance_stats() -> dict[str, Any]:
    with get_conn() as conn:
        closed = conn.execute("SELECT pnl FROM positions WHERE status = 'CLOSED'").fetchall()
        pending_count = conn.execute("SELECT COUNT(*) AS c FROM signals WHERE status = 'PENDING'").fetchone()["c"]
        open_rows = conn.execute("SELECT pnl FROM positions WHERE status = 'OPEN'").fetchall()

    total_closed = len(closed)
    wins = sum(1 for r in closed if r["pnl"] > 0)
    losses = sum(1 for r in closed if r["pnl"] <= 0)
    realized_pnl = round(sum(r["pnl"] for r in closed), 2)
    floating_pnl = round(sum(r["pnl"] for r in open_rows), 2)
    win_rate = round((wins / total_closed) * 100, 1) if total_closed > 0 else 0.0

    return {
        "total_closed": total_closed,
        "wins": wins,
        "losses": losses,
        "win_rate": win_rate,
        "realized_pnl": realized_pnl,
        "floating_pnl": floating_pnl,
        "open_count": len(open_rows),
        "pending_signals": pending_count,
    }
