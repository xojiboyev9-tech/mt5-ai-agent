# 🤖 QARA AI TRADER — Institutional Trading Agent & Telegram Mini App

**Forex (`EURUSD`, `GBPUSD`), Commodities (`XAUUSD`), Crypto (`BTCUSD`, `ETHUSD`), Indices (`US30`, `NAS100`) va MetaTrader 5 (MT5)** uchun qurilgan professional **Telegram Bot + Binance/Bybit uslubidagi Mini App** savdo tizimi.

---

## 🔐 1. Xavfsizlik Arxitekturasi (`security.py`)
1. **Telegram Mini App Kriptografik Tekshiruvi (`HMAC-SHA256`):** Har bir `/api/*` so'rovida `window.Telegram.WebApp.initData` imzosi tekshiriladi — boshqa birovning Telegram ID'sini soxtalashtirish **100% bloklanadi**.
2. **Imzolangan Sessiya Tokeni (`Signed WebApp Token`):** Bot ichidan ochilganda foydalanuvchiga kriptografik imzolangan kirish tokeni beriladi.
3. **AES-128 Fernet Shifrlash:** Foydalanuvchilarning `MetaApi` tokenlari va `VPS Bridge` kalitlari SQLite bazasida ochiq matnda emas, **Fernet (AES-128-CBC + HMAC)** shifrlangan ko'rinishda saqlanadi.
4. **Zero-Storage MT5 Password:** MT5 savdo paroli bazada **umuman saqlanmaydi** (Telegram chatdan ham 1 soniyada o'chiriladi) — faqat bir martalik TLS ulanish orqali broker serveriga uzatiladi.
5. **Multi-User Izolatsiya & Railway Admin:** Har bir treyder faqat o'z profili, hisobi va bitimlarini ko'radi. Railway `Variables` bo'limidagi `ADMIN_CHAT_ID` egasiga avtomatik **Admin Panel** ochiladi.
6. **Daily Drawdown Guard & Rate Limiting:** Kunlik maksimal zarar limitiga yetganda tizim kapitalni himoya qiladi; API suiste'molidan Sliding-Window Rate Limiter himoyalaydi.

---

## 🧠 2. QARA AI Tahlil Dvigateli (`ai_engine.py`)
- **5 ta Tanlanuvchi Strategiya:**
  1. `SMC_ICT` — BOS, CHOCH, MSS, Liquidity Sweep, EQH/EQL, Order Block, FVG/IFVG, OTE (`0.618–0.786`), Kill Zones va Power of Three.
  2. `PRICE_ACTION` — Pin Bar, Hammer, Shooting Star, Bullish/Bearish Engulfing, Doji, Inside/Outside Bar, Morning/Evening Star.
  3. `TREND_FOLLOW` — EMA `20/50/200`, SuperTrend, Ichimoku Kumo Cloud va ADX kuchlanishi.
  4. `SCALPING` — London / New York Open, VWAP, Bollinger Bands va Stochastic impuls.
  5. `SWING_WYCKOFF` — Wyckoff Accumulation/Distribution, Fibonacci Golden Zone, Pivot Points va OBV Volume Flow.
- **Qat'iy Qoidalar:** Hech qachon 100% kafolat berilmaydi; har bir signal `TP1`, `TP2`, `TP3`, `1%` tavsiya risk va ehtimollik izohi bilan chiqadi. O'zbek, Rus va Ingliz tillarida ishlaydi.

---

## 🤖 3. Maxsus Telegram Bot Buyruqlari (`bot.py`)
- `/start` — Ishchi klaviatura va Mini App savdo terminali
- `/signal XAUUSD` (`EURUSD`, `BTCUSD`, `NAS100`...) — 13-qatorli rasmiy signal + **Tasdiqlash** tugmasi
- `/analyze SYMBOL` — 4 blokli (`📊 Tahlil`, `📈 Setup`, `⚠ Risk`, `🧠 Xulosa`) to'liq tahlil
- `/risk 1000` — Kapital va Lot Size hisoblagichi
- `/strategy` — Strategiya tanlash menyusi
- `/journal` — Trading kundaligi va Win-Rate / Profit Factor / Drawdown statistikasi
- `/learn` — SMC, ICT, Price Action/Wyckoff va Psixologiya akademiyasi
- `/profile` — Foydalanuvchi profili va ulangan MT5 hisob holati
- `/admin` — Railway `ADMIN_CHAT_ID` egasi uchun Admin nazorat paneli

---

## 🚀 Railway'ga Deploy Qilish
1. GitHub repozitoriyani Railway'ga ulang (`Dockerfile` va `railway.json` tayyor).
2. Railway **Variables** bo'limiga quyidagilarni kiriting:
   - `TELEGRAM_BOT_TOKEN` — `@BotFather` tokeni
   - `ADMIN_CHAT_ID` — Sizning Telegram ID raqamingiz (masalan: `7253679614`)
   - `WEBAPP_URL` — Railway bergan HTTPS domen (`https://...up.railway.app`)
   - `ALLOW_LOCAL_PREVIEW` — Production'da `false` qilib qo'ysangiz, faqat Telegram orqali tasdiqlangan foydalanuvchilargina Mini App'ga kira oladi!
