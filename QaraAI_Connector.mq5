//+------------------------------------------------------------------+
//|                                            QaraAI_Connector.mq5  |
//|        QARA AI TRADER — MetaApi'siz o'zimizning MT5 Connector EA  |
//|                                                                  |
//|  Ishlash tartibi:                                                |
//|   1) Har InpPollSec soniyada QARA serverga balans/equity yuboradi |
//|   2) Siz Mini App / Botda TASDIQLAGAN buyruqlarni oladi           |
//|   3) OPEN / CLOSE / BREAKEVEN ni bajaradi va natijani qaytaradi   |
//|                                                                  |
//|  O'rnatish:                                                      |
//|   - Tools -> Options -> Expert Advisors -> "Allow WebRequest"    |
//|     ro'yxatiga InpServerUrl manzilini qo'shing.                  |
//|   - EA ni istalgan grafikka tashlang, token va server kiriting,  |
//|     "Algo Trading" tugmasini yoqing.                             |
//|  Eslatma: AI hech qachon o'zi savdo ochmaydi — faqat siz          |
//|  tasdiqlagan signallar bajariladi.                               |
//+------------------------------------------------------------------+
#property copyright "QARA AI TRADER"
#property version   "1.00"
#property strict

#include <Trade/Trade.mqh>

input string InpServerUrl      = "https://SIZNING-DOMEN.up.railway.app"; // QARA server manzili
input string InpConnectorToken = "qara_XXXXXXXX_XXXXXXXX";               // Shaxsiy Connector Token (/mytoken)
input int    InpPollSec        = 2;                                      // So'rov oralig'i (soniya)
input int    InpDeviation      = 30;                                     // Maks. slippage (point)
input long   InpMagic          = 202609;                                 // Magic raqam

CTrade g_trade;
string g_base = "";

//+------------------------------------------------------------------+
int OnInit()
  {
   g_base = InpServerUrl;
   while(StringLen(g_base) > 0 && StringSubstr(g_base, StringLen(g_base) - 1, 1) == "/")
      g_base = StringSubstr(g_base, 0, StringLen(g_base) - 1);

   if(StringFind(g_base, "https://") != 0 || StringFind(InpConnectorToken, "qara_") != 0)
     {
      Alert("QARA: Server manzili (https://...) va Connector Token to'g'ri kiritilmagan!");
      return(INIT_PARAMETERS_INCORRECT);
     }

   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints(InpDeviation);
   EventSetTimer(MathMax(1, InpPollSec));
   Print("QARA Connector ishga tushdi -> ", g_base);
   return(INIT_SUCCEEDED);
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   EventKillTimer();
  }

//+------------------------------------------------------------------+
void OnTimer()
  {
   string body = StringFormat(
      "{\"node_source\":\"mql5_ea\",\"login\":\"%I64d\",\"server\":\"%s\",\"currency\":\"%s\","
      "\"balance\":%.2f,\"equity\":%.2f,\"floating_pnl\":%.2f,\"used_margin\":%.2f,\"free_margin\":%.2f}",
      AccountInfoInteger(ACCOUNT_LOGIN),
      JsonEscape(AccountInfoString(ACCOUNT_SERVER)),
      AccountInfoString(ACCOUNT_CURRENCY),
      AccountInfoDouble(ACCOUNT_BALANCE),
      AccountInfoDouble(ACCOUNT_EQUITY),
      AccountInfoDouble(ACCOUNT_PROFIT),
      AccountInfoDouble(ACCOUNT_MARGIN),
      AccountInfoDouble(ACCOUNT_MARGIN_FREE));

   string resp;
   int code = HttpPost("/api/connector/poll", body, resp);
   if(code != 200)
     {
      if(code == -1)
         Print("QARA: WebRequest ruxsat etilmagan! Tools->Options->Expert Advisors ga ", g_base, " qo'shing. Xato: ", GetLastError());
      else
         Print("QARA: poll HTTP ", code, " ", StringSubstr(resp, 0, 200));
      return;
     }

   int p = StringFind(resp, "\"commands\":[");
   if(p < 0)
      return;
   p += StringLen("\"commands\":[");

   // Har bir {...} buyruq obyektini ajratib olamiz
   int len = StringLen(resp);
   int depth = 0, start = -1;
   bool in_str = false;
   for(int i = p; i < len; i++)
     {
      ushort ch = StringGetCharacter(resp, i);
      if(in_str)
        {
         if(ch == '\\') { i++; continue; }
         if(ch == '"') in_str = false;
         continue;
        }
      if(ch == '"') { in_str = true; continue; }
      if(ch == '{') { if(depth == 0) start = i; depth++; }
      else if(ch == '}')
        {
         depth--;
         if(depth == 0 && start >= 0)
           {
            ProcessCommand(StringSubstr(resp, start, i - start + 1));
            start = -1;
           }
        }
      else if(ch == ']' && depth == 0)
         break;
     }
  }

//+------------------------------------------------------------------+
void ProcessCommand(const string obj)
  {
   long   cmd_id   = (long)StringToInteger(JsonGet(obj, "id"));
   string action   = JsonGet(obj, "action");
   string symbol   = JsonGet(obj, "symbol");
   string side     = JsonGet(obj, "side");
   double lot      = StringToDouble(JsonGet(obj, "lot_size"));
   double sl       = StringToDouble(JsonGet(obj, "stop_loss"));
   double tp       = StringToDouble(JsonGet(obj, "take_profit"));
   string ext      = JsonGet(obj, "external_ticket");
   string comment  = JsonGet(obj, "comment");
   if(comment == "") comment = "QARA_AI";

   bool   ok = false;
   string out_ticket = "";
   double fill = 0.0;
   string err = "";

   if(symbol != "")
     {
      SymbolSelect(symbol, true);
      g_trade.SetTypeFillingBySymbol(symbol);
     }

   if(action == "OPEN")
     {
      int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
      sl = NormalizeDouble(sl, digits);
      tp = NormalizeDouble(tp, digits);
      double vmin  = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
      double vstep = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);
      if(vstep > 0) lot = MathFloor(lot / vstep) * vstep;
      if(lot < vmin) lot = vmin;

      if(side == "BUY")
         ok = g_trade.Buy(lot, symbol, 0.0, sl, tp, comment);
      else
         ok = g_trade.Sell(lot, symbol, 0.0, sl, tp, comment);

      if(ok && (g_trade.ResultRetcode() == TRADE_RETCODE_DONE || g_trade.ResultRetcode() == TRADE_RETCODE_PLACED))
        {
         out_ticket = IntegerToString((long)g_trade.ResultOrder());
         fill = g_trade.ResultPrice();
        }
      else
        {
         ok = false;
         err = IntegerToString(g_trade.ResultRetcode()) + ": " + g_trade.ResultRetcodeDescription();
        }
     }
   else if(action == "CLOSE")
     {
      ulong tk = FindPosition(ext, symbol);
      if(tk == 0)
        {
         ok = true; // allaqachon yopilgan
         err = "Allaqachon yopilgan";
        }
      else
        {
         ok = g_trade.PositionClose(tk, InpDeviation);
         out_ticket = IntegerToString((long)tk);
         fill = g_trade.ResultPrice();
         if(!ok) err = g_trade.ResultRetcodeDescription();
        }
     }
   else if(action == "BREAKEVEN")
     {
      ulong tk = FindPosition(ext, symbol);
      if(tk == 0)
         err = "Pozitsiya topilmadi";
      else
        {
         double open_p = PositionGetDouble(POSITION_PRICE_OPEN);
         double cur_tp = PositionGetDouble(POSITION_TP);
         ok = g_trade.PositionModify(tk, open_p, cur_tp);
         out_ticket = IntegerToString((long)tk);
         if(!ok) err = g_trade.ResultRetcodeDescription();
        }
     }
   else
      err = "Noma'lum amal: " + action;

   string ack = StringFormat(
      "{\"command_id\":%I64d,\"success\":%s,\"external_ticket\":\"%s\",\"fill_price\":%s,\"error_msg\":\"%s\"}",
      cmd_id, ok ? "true" : "false", out_ticket,
      fill > 0 ? DoubleToString(fill, 8) : "null", JsonEscape(err));
   string r;
   HttpPost("/api/connector/ack", ack, r);
   Print("QARA: #", cmd_id, " ", action, " ", symbol, " -> ", ok ? "OK" : ("XATO " + err));
  }

//+------------------------------------------------------------------+
//| Pozitsiyani ticket yoki simvol + magic bo'yicha topadi va tanlaydi |
//+------------------------------------------------------------------+
ulong FindPosition(const string ext, const string symbol)
  {
   if(ext != "" && PositionSelectByTicket((ulong)StringToInteger(ext)))
      return (ulong)StringToInteger(ext);
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) == symbol && PositionGetInteger(POSITION_MAGIC) == InpMagic)
         return tk;
     }
   return 0;
  }

//+------------------------------------------------------------------+
int HttpPost(const string path, const string body, string &response)
  {
   char data[], result[];
   string res_headers;
   int n = StringToCharArray(body, data, 0, WHOLE_ARRAY, CP_UTF8);
   if(n > 0) ArrayResize(data, n - 1); // null terminatorni olib tashlaymiz
   string headers = "Content-Type: application/json\r\nX-Connector-Token: " + InpConnectorToken + "\r\n";
   ResetLastError();
   int code = WebRequest("POST", g_base + path, headers, 10000, data, result, res_headers);
   response = CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8);
   return code;
  }

//+------------------------------------------------------------------+
//| Oddiy JSON qiymat o'quvchi (string / number / null)               |
//+------------------------------------------------------------------+
string JsonGet(const string obj, const string key)
  {
   string pat = "\"" + key + "\":";
   int p = StringFind(obj, pat);
   if(p < 0) return "";
   p += StringLen(pat);
   while(p < StringLen(obj) && StringGetCharacter(obj, p) == ' ') p++;
   if(StringGetCharacter(obj, p) == '"')
     {
      int e = p + 1;
      while(e < StringLen(obj))
        {
         ushort c = StringGetCharacter(obj, e);
         if(c == '\\') { e += 2; continue; }
         if(c == '"') break;
         e++;
        }
      return StringSubstr(obj, p + 1, e - p - 1);
     }
   int e2 = p;
   while(e2 < StringLen(obj))
     {
      ushort c2 = StringGetCharacter(obj, e2);
      if(c2 == ',' || c2 == '}') break;
      e2++;
     }
   string v = StringSubstr(obj, p, e2 - p);
   StringTrimLeft(v);
   StringTrimRight(v);
   if(v == "null") return "";
   return v;
  }

//+------------------------------------------------------------------+
string JsonEscape(string s)
  {
   StringReplace(s, "\\", "\\\\");
   StringReplace(s, "\"", "\\\"");
   StringReplace(s, "\n", " ");
   StringReplace(s, "\r", " ");
   return s;
  }
//+------------------------------------------------------------------+
