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


def test_metaapi_connect_resilience_and_json_errors(monkeypatch):
    """
    MetaApi ulanish tekshiruvi:
    - Token bo'sh yoki Unicode xato bo'lsa 400 JSON qaytaradi (500 Internal Server Error emas!)
    - MetaApi birinchi so'rovda HTTP 202 (broker settings detection) qaytarganda avtomatik qayta urinib 201 oladi
    - Region ('london') avtomatik saqlanadi va parol javobda hech qachon qaytmaydi
    """
    import asyncio
    import httpx
    import mt5_adapter

    uid = 555666777
    tok_user = create_signed_webapp_token(uid, "vali_mt5", "Vali")

    with TestClient(app) as client:
        # 1. Token kiritilmagan bo'lsa 400 JSON
        r_no_tok = client.post(
            "/api/mt5/connect",
            headers={"X-Webapp-Token": tok_user},
            json={"login": "474212703", "password": "P@ss#word!", "server": "Exness-MT5Trial15", "symbol_suffix": "m"},
        )
        assert r_no_tok.status_code == 400
        assert "MetaApi" in r_no_tok.json()["detail"]

        # 2. Noto'g'ri Unicode belgi aralashgan token 500 emas, 400 JSON qaytaradi!
        r_uni = client.post(
            "/api/mt5/connect",
            headers={"X-Webapp-Token": tok_user},
            json={
                "login": "474212703",
                "password": "P@ss#word!",
                "server": "Exness-MT5Trial15",
                "metaapi_token": "eyJhbGciOi—noto'g'ri—belgi",
                "symbol_suffix": "m",
            },
        )
        assert r_uni.status_code == 400
        assert "detail" in r_uni.json()

        # 3. MetaApi HTTP 202 -> 201 DEPLOYED + region='london' simulyatsiyasi
        post_calls = {"create": 0}

        async def fast_sleep(_sec: float):
            return None

        monkeypatch.setattr(asyncio, "sleep", fast_sleep)

        class MockMetaApiClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url: str, headers: dict | None = None):
                req = httpx.Request("GET", url)
                if url.endswith("/servers/mt-client-api"):
                    return httpx.Response(
                        200,
                        json={
                            "hostname": "mt-client-api-v1-ws-dedicated-99",
                            "domain": "54b51da.agiliumtrade.co.uk",
                        },
                        request=req,
                    )
                if url.endswith("/accounts"):
                    return httpx.Response(200, json=[], request=req)
                if url.endswith("/accounts/acc-exness-15"):
                    return httpx.Response(
                        200,
                        json={
                            "id": "acc-exness-15",
                            "state": "DEPLOYED",
                            "connectionStatus": "CONNECTED",
                            "region": "vint-hill",
                        },
                        request=req,
                    )
                if "/account-information" in url and "mt-client-api-v1.vint-hill.54b51da.agiliumtrade.co.uk" in url:
                    return httpx.Response(
                        200,
                        json={
                            "login": "474212703",
                            "server": "Exness-MT5Trial15",
                            "currency": "USD",
                            "balance": 10000.0,
                            "equity": 10025.5,
                            "margin": 20.0,
                            "freeMargin": 10005.5,
                        },
                        request=req,
                    )
                return httpx.Response(404, json={"message": "Not found"}, request=req)

            async def post(self, url: str, headers: dict | None = None, json: dict | None = None):
                req = httpx.Request("POST", url)
                if url.endswith("/accounts"):
                    post_calls["create"] += 1
                    assert json.get("keywords") == ["Exness Technologies Ltd", "Exness"]
                    if post_calls["create"] == 1:
                        return httpx.Response(
                            202,
                            json={"message": "Automatic broker settings detection is in progress"},
                            request=req,
                        )
                    return httpx.Response(
                        201,
                        json={"id": "acc-exness-15", "state": "DEPLOYED", "region": "vint-hill"},
                        request=req,
                    )
                if url.endswith("/deploy"):
                    return httpx.Response(204, request=req)
                if "/trade" in url and "vint-hill.54b51da.agiliumtrade.co.uk" in url:
                    return httpx.Response(
                        200,
                        json={"numericCode": 10009, "positionId": "pos-998877"},
                        request=req,
                    )
                return httpx.Response(404, json={"message": "Region mismatch"}, request=req)

        monkeypatch.setattr(mt5_adapter.httpx, "AsyncClient", MockMetaApiClient)

        r_ok = client.post(
            "/api/mt5/connect",
            headers={"X-Webapp-Token": tok_user},
            json={
                "login": "474212703",
                "password": "P@ss#word!",
                "server": "Exness-MT5Trial15",
                "metaapi_token": "Bearer eyJhbGciOiJSUzUxMiIsInR5cCI6IkpXVCJ9.validtoken\n",
                "symbol_suffix": "m",
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        data = r_ok.json()
        assert data["mode"] == "metaapi"
        assert data["region"] == "vint-hill"
        assert data["account_id"] == "acc-exness-15"
        assert post_calls["create"] == 2
        assert "P@ss#word!" not in r_ok.text

        # 4. Dashboard dinamik shaxsiy domendan (vint-hill.54b51da.agiliumtrade.co.uk) balansni oladi
        dash = client.get("/api/dashboard", headers={"X-Webapp-Token": tok_user}).json()
        assert dash["profile"]["broker_mode"] == "metaapi"
        assert dash["profile"]["metaapi_configured"] is True
        assert dash["account"]["mode"] == "metaapi"
        assert dash["account"]["equity"] == 10025.5

        # 5. Signal tasdiqlash dinamik MetaApi URL orqali savdo ochadi!
        sig = client.post(
            "/api/signals/scan",
            headers={"X-Webapp-Token": tok_user},
            json={"symbol": "XAUUSD", "timeframe": "M15"},
        ).json()["signals"][0]
        r_trade = client.post(
            f"/api/signals/{sig['id']}/confirm",
            headers={"X-Webapp-Token": tok_user},
            json={"lot_size": 0.01, "tp_target": 1},
        )
        assert r_trade.status_code == 200, r_trade.text
        assert r_trade.json()["position"]["external_id"] == "pos-998877"

