"""
MT5 AI Trading Agent — Avtomatlashtirilgan testlar (pytest).
Tasdiqlashsiz bitim ochilmasligini, signal generatsiyasini, lot hisoblashni
va bitimni tasdiqlab ochish/yopish siklini tekshiradi.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Test uchun alohida vaqtinchalik SQLite baza ishlatamiz
_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ["DB_PATH"] = _tmp_db.name

from fastapi.testclient import TestClient
from server import app


def test_health_and_confirmation_flow():
    with TestClient(app) as client:
        # 1. Health tekshiruvi
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        h = r_health.json()
        assert h["ok"] is True
        assert h["confirmation_only"] is True
        assert "XAUUSD" in h["instruments"]
        assert "NAS100" in h["instruments"]

        # 2. Dashboard tekshiruvi: avto-ochilgan bitim bo'lmasligi shart!
        r_dash = client.get("/api/dashboard")
        assert r_dash.status_code == 200
        dash = r_dash.json()
        assert dash["account"]["balance"] == 10000.0
        assert len(dash["open_positions"]) == 0
        assert len(dash["pending_signals"]) >= 1

        # 3. XAUUSD bo'yicha yangi AI signal generatsiya qilish
        r_scan = client.post("/api/signals/scan", json={"symbol": "XAUUSD", "timeframe": "M15"})
        assert r_scan.status_code == 200
        scan_data = r_scan.json()
        assert scan_data["count"] == 1
        sig = scan_data["signals"][0]
        sig_id = sig["id"]
        assert sig["symbol"] == "XAUUSD"
        assert sig["status"] == "PENDING"

        # Tasdiqlanmaguncha ochiq pozitsiyalar 0 bo'lib qolishi kerak
        assert len(client.get("/api/dashboard").json()["open_positions"]) == 0

        # 4. Foydalanuvchi "Tasdiqlash" tugmasini bosganda bitim ochiladi
        r_conf = client.post(f"/api/signals/{sig_id}/confirm", json={"lot_size": 0.15})
        assert r_conf.status_code == 200
        conf_data = r_conf.json()
        assert conf_data["ok"] is True
        ticket = conf_data["position"]["ticket"]
        assert conf_data["position"]["lot_size"] == 0.15
        assert conf_data["signal"]["status"] == "EXECUTED"

        # Ikkinchi marta xuddi shu signalni qayta tasdiqlash rad etilishi shart
        r_dup = client.post(f"/api/signals/{sig_id}/confirm")
        assert r_dup.status_code == 400

        # 5. Breakeven (Bez-ubitok) va Yopish
        r_be = client.post(f"/api/positions/{ticket}/be")
        assert r_be.status_code == 200
        assert r_be.json()["position"]["stop_loss"] == r_be.json()["position"]["open_price"]

        r_close = client.post(f"/api/positions/{ticket}/close")
        assert r_close.status_code == 200
        assert r_close.json()["position"]["status"] == "CLOSED"

        # 6. AI Chat tekshiruvi
        r_chat = client.post("/api/chat", json={"message": "XAUUSD holati qanday?"})
        assert r_chat.status_code == 200
        assert "XAUUSD" in r_chat.json()["reply"]
