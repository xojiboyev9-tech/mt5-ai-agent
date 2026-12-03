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
os.environ["TELEGRAM_BOT_TOKEN"] = ""  # Testlarda hech qachon haqiqiy botni polling qilmaymiz

from fastapi.testclient import TestClient
from security import (
    create_connector_token,
    create_signed_webapp_token,
    decrypt_secret,
    encrypt_secret,
    verify_connector_token,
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


def test_mt5_direct_connect_without_metaapi_and_connector_flow():
    """MetaApi'siz ulanish + Connector poll/ack + boshqa foydalanuvchi izolatsiyasi."""
    uid = 555666777
    tok_user = create_signed_webapp_token(uid, "vali_mt5", "Vali")
    conn_tok = create_connector_token(uid)
    assert verify_connector_token(conn_tok) == uid
    assert verify_connector_token(conn_tok[:-1] + ("0" if conn_tok[-1] != "0" else "1")) is None
    assert verify_connector_token("qara_123_forged") is None

    with TestClient(app) as client:
        # 1. MetaApi token YO'Q holda ulanish 200 qaytaradi (oldin 500 Internal Server Error edi)
        r = client.post(
            "/api/mt5/connect",
            headers={"X-Webapp-Token": tok_user},
            json={"login": "474212703", "password": "P@ss#word!", "server": "Exness-MT5Trial15", "symbol_suffix": "m"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["mode"] == "mt5_direct"
        assert body["connector_token"] == conn_tok
        assert "P@ss#word!" not in r.text  # parol hech qachon javobda qaytmaydi

        # 2. Validatsiya xatosi ham JSON bo'lishi shart
        r_bad = client.post("/api/mt5/connect", headers={"X-Webapp-Token": tok_user}, json={"login": "1"})
        assert r_bad.status_code == 422
        assert "detail" in r_bad.json()

        # 3. Soxta connector token rad etiladi
        r_forged = client.post("/api/connector/poll", headers={"X-Connector-Token": "qara_555666777_bad"}, json={})
        assert r_forged.status_code == 401

        # 4. GitHub worker shifrlangan parolni faqat o'z tokeni bilan oladi
        r_poll = client.post(
            "/api/connector/poll",
            headers={"X-Connector-Token": conn_tok},
            json={"node_source": "github_actions"},
        )
        assert r_poll.status_code == 200
        assert r_poll.json()["credentials"]["login"] == "474212703"

        # 5. MQL5 EA poll'ida parol umuman uzatilmaydi
        r_ea = client.post(
            "/api/connector/poll",
            headers={"X-Connector-Token": conn_tok},
            json={"node_source": "mql5_ea", "login": "474212703", "balance": 10000, "equity": 10000},
        )
        assert r_ea.status_code == 200
        assert r_ea.json()["credentials"] == {}

        # 6. Dashboard: node ONLINE va connector token ko'rinadi
        dash = client.get("/api/dashboard", headers={"X-Webapp-Token": tok_user}).json()
        assert dash["profile"]["broker_mode"] == "mt5_direct"
        assert dash["profile"]["connector_token"] == conn_tok
        assert dash["profile"]["mt5_node"]["online"] is True

        # 7. Signal tasdiqlanganda buyruq navbatga tushadi va EA uni oladi
        sig = client.post(
            "/api/signals/scan",
            headers={"X-Webapp-Token": tok_user},
            json={"symbol": "XAUUSD", "timeframe": "M15"},
        ).json()["signals"][0]
        r_conf = client.post(
            f"/api/signals/{sig['id']}/confirm",
            headers={"X-Webapp-Token": tok_user},
            json={"lot_size": 0.01, "tp_target": 1},
        )
        assert r_conf.status_code == 200, r_conf.text
        cmds = client.post(
            "/api/connector/poll",
            headers={"X-Connector-Token": conn_tok},
            json={"node_source": "mql5_ea"},
        ).json()["commands"]
        assert len(cmds) == 1 and cmds[0]["action"] == "OPEN"
        assert cmds[0]["symbol"].endswith("m")

        # 8. Boshqa foydalanuvchi tokeni bu buyruqni tasdiqlay olmaydi
        other_tok = create_connector_token(111222333)
        r_other = client.post(
            "/api/connector/ack",
            headers={"X-Connector-Token": other_tok},
            json={"command_id": cmds[0]["id"], "success": True, "external_ticket": "999"},
        )
        assert r_other.json().get("command") is None

        r_ack = client.post(
            "/api/connector/ack",
            headers={"X-Connector-Token": conn_tok},
            json={"command_id": cmds[0]["id"], "success": True, "external_ticket": "123456", "fill_price": 3740.1},
        )
        assert r_ack.status_code == 200
        assert r_ack.json()["command"]["status"] == "EXECUTED"

        # 9. EA faylini yuklab olish
        r_ea_file = client.get("/api/connector/ea.mq5")
        assert r_ea_file.status_code == 200
        assert "WebRequest" in r_ea_file.text
