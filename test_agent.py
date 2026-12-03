"""
QARA AI TRADER — Kengaytirilgan Xavfsizlik, Multi-User Izolatsiyasi va Savdo Oqimi Testlari.
"""

from __future__ import annotations

import os
import tempfile

_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ["DB_PATH"] = _tmp_db.name
os.environ["ADMIN_CHAT_ID"] = "999000111"
os.environ["APP_SECRET_KEY"] = "unit-test-super-secret-2026"
os.environ["ENCRYPTION_SECRET"] = "unit-test-fernet-secret-2026"

from fastapi.testclient import TestClient
from security import (
    create_signed_webapp_token,
    decrypt_secret,
    encrypt_secret,
)
from server import app


def test_encryption_and_security():
    cipher = encrypt_secret("my-metaapi-jwt-secret")
    assert cipher != "my-metaapi-jwt-secret"
    assert decrypt_secret(cipher) == "my-metaapi-jwt-secret"


def test_multi_user_isolation_admin_and_trading_flow():
    tok_admin = create_signed_webapp_token(999000111, "boss_admin", "Admin")
    tok_trader = create_signed_webapp_token(777888999, "ali_trader", "Ali")

    with TestClient(app) as client:
        # 1. Soxta / buzilgan token 401 qaytarishi shart!
        r_bad = client.get("/api/dashboard", headers={"X-Webapp-Token": "invalid.forgedtoken"})
        assert r_bad.status_code == 401

        # 2. Soxta Telegram initData 401 qaytarishi shart!
        r_bad_tg = client.get(
            "/api/dashboard",
            headers={"X-Telegram-Init-Data": "user=%7B%22id%22%3A1%7D&hash=deadbeef"},
        )
        assert r_bad_tg.status_code == 401

        # 3. Oddiy treyder Admin endpointiga kira olmasligi shart (403)!
        r_forbid = client.get("/api/admin/overview", headers={"X-Webapp-Token": tok_trader})
        assert r_forbid.status_code == 403

        # 4. Railway ADMIN_CHAT_ID egasi Admin endpointiga kira oladi (200)!
        r_adm = client.get("/api/admin/overview", headers={"X-Webapp-Token": tok_admin})
        assert r_adm.status_code == 200
        assert r_adm.json()["ok"] is True

        # 5. Treyder o'z strategiyasini (ICT/SMC -> SCALPING) tanlab signal yaratadi
        r_scan = client.post(
            "/api/signals/scan",
            headers={"X-Webapp-Token": tok_trader},
            json={"symbol": "XAUUSD", "timeframe": "M15", "strategy": "SCALPING"},
        )
        assert r_scan.status_code == 200
        sig = r_scan.json()["signals"][0]
        sig_id = sig["id"]
        assert sig["strategy"] == "SCALPING"
        assert "tp1" in sig and "tp2" in sig and "tp3" in sig
        assert sig["confidence"] <= 92  # Qoida #1: hech qachon 100% kafolat yo'q!

        # 6. Boshqa foydalanuvchi (hatto Admin ham) Ali'ning signalini o'z nomidan ocha olmasligi shart!
        r_cross = client.post(
            f"/api/signals/{sig_id}/confirm",
            headers={"X-Webapp-Token": tok_admin},
            json={"lot_size": 0.1, "tp_target": 2},
        )
        assert r_cross.status_code == 400

        # 7. Ali o'zi tasdiqlaganda bitim ochiladi (TP1 tanlab)
        r_conf = client.post(
            f"/api/signals/{sig_id}/confirm",
            headers={"X-Webapp-Token": tok_trader},
            json={"lot_size": 0.12, "tp_target": 1},
        )
        assert r_conf.status_code == 200
        ticket = r_conf.json()["position"]["ticket"]

        # 8. Breakeven va Yopish + Savdo tarixi + Jurnal
        assert (
            client.post(
                f"/api/positions/{ticket}/be",
                headers={"X-Webapp-Token": tok_trader},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/positions/{ticket}/close",
                headers={"X-Webapp-Token": tok_trader},
            ).status_code
            == 200
        )

        r_j = client.post(
            "/api/journal",
            headers={"X-Webapp-Token": tok_trader},
            json={"symbol": "XAUUSD", "emotion": "Intizomli", "note": "London FVG + OTE setup ishladi"},
        )
        assert r_j.status_code == 200

        # 9. 4-blokli AI Chat tekshiruvi
        r_chat = client.post(
            "/api/chat",
            headers={"X-Webapp-Token": tok_trader},
            json={"message": "XAUUSD tahlil"},
        )
        assert r_chat.status_code == 200
        reply = r_chat.json()["reply"]
        assert "Tahlil" in reply and "Setup" in reply and "Risk" in reply and "Xulosa" in reply
