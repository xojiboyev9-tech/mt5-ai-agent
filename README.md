# 🤖 MT5 AI Trading Agent (Mobile WebApp + Telegram Bot)

Telefondagi **MetaTrader 5 (MT5)** foydalanuvchilari uchun maxsus ishlab chiqilgan **tasdiqlash asosida ishlovchi (Confirmation-Only)** AI savdo agenti va mobil terminali.

## ✨ Asosiy imkoniyatlar
- **Qo'llab-quvvatlanadigan instrumentlar:**
  - `XAUUSD` (Oltin / Gold Spot)
  - `EURUSD`, `GBPUSD` (Asosiy Forex juftliklari)
  - `US30`, `NAS100` (AQSh fond indekslari)
- **AI Tahlil Dvigateli (`ai_engine.py`):**
  - **Smart Money Concepts (SMC):** Fair Value Gap (FVG), Break of Structure (BOS), Premium / Discount likvidlik zonalari.
  - **Texnik indikatorlar:** EMA 20 / EMA 50, RSI (14), MACD (12, 26, 9), ATR (14) asosida dinamik **Stop Loss** va **Take Profit** (`~1:2.1 Risk/Reward`).
  - Balans va risk foiziga (`1%` standart) qarab **avtomatik Lot hajmini hisoblash**.
  - Ixtiyoriy `AI_API_KEY` (OpenAI / Gemini) ulansa, chuqur LLM tahlil bilan boyitiladi.
- **🔒 100% Tasdiqlash rejimi:**
  - AI o'zboshimchalik bilan bitim ochmaydi! Signal Telegram Botga va Mobil Terminalga yuboriladi — faqat siz **«✅ Tasdiqlash (MT5 da ochish)»** tugmasini bosganingizdagina order ochiladi.
- **3 xil Broker rejimi (`mt5_adapter.py`):**
  1. `simulator` *(Hozir yoqilgan)* — `$10,000` virtual balans, jonli kotirovkalar, real vaqtda PnL va SL/TP hisob-kitobi.
  2. `metaapi` — **Kompyuter va Windows VPS shart emas!** [MetaApi.cloud](https://app.metaapi.cloud) orqali MT5 login/parolingizni ulaysiz va telefoningizdagi MT5 ilovasida barcha tasdiqlangan bitimlar darhol ochiladi.
  3. `mt5_bridge` — Windows VPS dagi rasmiy `MetaTrader5` Python kutubxonasi uchun tayyor ko'prik (`mt5_windows_bridge.py`).

---

## 📂 Loyiha fayllari
| Fayl | Vazifasi |
|---|---|
| `server.py` | FastAPI backend, jonli narx yangilovchi sikl, avto-skaner va API endpointlar |
| `ai_engine.py` | SMC + EMA/RSI/MACD/ATR kvant va LLM tahlil dvigateli |
| `market_data.py` | Jonli bozor kotirovkalari (Yahoo Finance OHLCV) + uzluksiz Simulator fallback |
| `mt5_adapter.py` | Demo Simulyator, MetaApi Cloud va Windows MT5 Bridge ijro adapteri |
| `bot.py` | `aiogram 3` Telegram bot (inline Tasdiqlash/Rad etish, `/scan`, `/positions`, `/account`) |
| `index.html` | Mobil **Liquid Glass** Telegram Mini App va Web savdo terminali (jonli shamchalar grafigi bilan) |
| `mt5_windows_bridge.py` | Keyinchalik Windows VPS dagi MT5 terminalga ulash uchun tayyor mikro-server |

---

## 🚀 Ishga tushirish

```bash
pip install -r requirements.txt
cp .env.example .env
python server.py
```

Server `http://localhost:8080` manzilida ishga tushadi.

### Telegram Botni ulash
1. Telegramda `@BotFather` orqali yangi bot ochib, tokenni `.env` dagi `TELEGRAM_BOT_TOKEN` ga yozing.
2. O'zingizning Telegram ID raqamingizni `ADMIN_CHAT_ID` ga yozing.
3. Server HTTPS manzilini (masalan, Railway deploy URL) `WEBAPP_URL` ga kiriting.

### Keyinchalik Real yoki Demo MT5 hisobni ulash (Kompyutersiz)
1. Mobil terminalning **«⚙️ MT5 Sozlama»** bo'limiga kiring.
2. Ulanish rejimini **MetaApi.cloud** ga o'zgartiring.
3. `MetaApi Token` va `Account ID` ni kiriting va **Saqlash** tugmasini bosing — endi har bir tasdiqlagan signalingiz telefoningizdagi **MetaTrader 5** ilovasida real vaqtda ochiladi!
