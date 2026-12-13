//+------------------------------------------------------------------+
//| RR13_EA.mq5  v3.0                                                |
//| Multi-strategy 1:3 RR EA: SMC, London Breakout, Trend Pullback,  |
//| EMA Cross. Interactive Telegram menus, toggleable filters, and   |
//| an interactive HTML dashboard you can open from Telegram.        |
//+------------------------------------------------------------------+
#property version   "3.30"
#property description "Multi-strategy 1:3 RR EA with Telegram control panel and dashboard."
#include <Trade/Trade.mqh>

//=== Inputs (defaults - most can be changed live from Telegram) =====
input group "General"
input ENUM_TIMEFRAMES TF          = PERIOD_M15; // RR13 SMC backtest and execution timeframe
input ulong           MagicNumber = 130013;
input bool            StartEnabled = false;    // Start trading as soon as EA loads?

input group "Strategies (toggle in Telegram)"
input bool UseSMC            = true;   // Smart Money: BOS + order-block retest
input bool UseLondonBreakout = false;  // Asian range breakout in London open
input bool UseTrendPullback  = false;  // EMA200 trend + RSI pullback
input bool UseEMACross       = false;  // Fast/slow EMA crossover
input bool UseSMCLimit       = true;   // SMC: rest a limit order at the order block instead of market entry

input group "SMC settings"
input int    SMC_SwingLen     = 3;     // Bars each side to confirm a swing high/low
input int    SMC_Lookback     = 120;   // Bars scanned for structure
input int    SMC_OBMaxAgeBars = 30;    // Order block expires after this many bars
input double SMC_SLBufferATR  = 0.2;   // SL buffer beyond the order block (x ATR)
input double SMC_MaxSLATR     = 3.0;   // Skip if SL would be wider than this (x ATR)

input group "London breakout settings"
input int    LB_AsiaStartGMT  = 0;     // Asian range start (GMT hour)
input int    LB_AsiaEndGMT    = 7;     // Asian range end / London open (GMT hour)
input int    LB_TradeUntilGMT = 10;    // No breakout entries after this GMT hour
input double LB_MaxRangeATR   = 4.0;   // Skip if Asian range is wider than this (x ATR)

input group "Trend pullback settings"
input int    TPB_EMAPeriod = 200;
input int    TPB_RSIPeriod = 14;
input double TPB_BuyLevel  = 40;       // Buy when RSI climbs back above this in an uptrend
input double TPB_SellLevel = 60;       // Sell when RSI drops back below this in a downtrend

input group "EMA cross settings"
input int    FastEMA = 20;
input int    SlowEMA = 50;

input group "Scalper: M1-M15 trend scalping (toggle in Telegram)"
input bool            UseScalper           = false;
input ENUM_TIMEFRAMES ScalpTF              = PERIOD_M5;  // M1, M5 or M15 (changeable in Telegram)
input ENUM_TIMEFRAMES ScalpTrendTF         = PERIOD_M15; // Trend filter timeframe
input int             ScalpTrendEMA        = 50;
input int             ScalpFastEMA         = 9;
input int             ScalpSlowEMA         = 21;
input double          ScalpRiskPercent     = 0.5;        // % of balance per scalp
input double          ScalpRR              = 3.0;        // Scalp TP = SL x this
input double          ScalpATRMult         = 1.0;        // Minimum SL (x ATR of scalp TF)
input int             ScalpSwingBars       = 5;          // SL also clears the low/high of these bars
input double          ScalpMaxSLATR        = 3.0;        // Skip if SL wider than this (x ATR)
input int             ScalpMaxOpen         = 2;          // Max scalps open at once
input int             ScalpMaxTradesDay    = 20;
input int             ScalpCooldownBars    = 2;          // Bars to wait between scalps
input int             ScalpMaxSpreadPoints = 20;
input double          ScalpTargetPercent   = 20.0;       // Pause scalping once this profit % is reached
input int             ScalpTargetPeriod    = 2;          // 0 = daily, 1 = weekly, 2 = monthly

input group "AI gate (needs: python rr13_learn.py live ...)"
input bool            UseAIGate           = true;       // Require an approved, fresh Ubuntu SMC validation score
input double          AIThresholdOverride = 0.0;        // 0 = use the threshold the model found
input int             AIMaxAgeBars        = 3;          // Model output older than this many bars = gate closed
input ENUM_TIMEFRAMES AIBaseTF            = PERIOD_M15; // Must match --base used in rr13_learn.py
input string          ScoreAPIUrl         = "https://169-58-149-237.sslip.io/api/scores";
input string          ScoreAPIToken       = "";        // Private score token; keep in local terminal settings
input string          ChartAPIUrl          = "https://169-58-149-237.sslip.io/api/charts/attach";
input string          ChartAPIToken        = "";        // RR13 chart registration token; keep private

input group "Risk"
input double RiskPercent   = 1.0;      // % of balance per trade (0.5 / 1 / 2 selectable in Telegram)
input double RewardRatio   = 3.0;      // TP = SL distance x this (1:3)
input int    ATRPeriod     = 14;
input double ATRMultiplier = 1.5;      // SL for EMA Cross / Trend Pullback (x ATR)

input group "Breakeven & trailing (toggle in Telegram)"
input bool   UseBreakeven    = true;
input double BE_TriggerR     = 1.0;
input int    BE_LockPoints   = 20;
input bool   UseTrailing     = true;
input double TrailStartR     = 2.0;
input double TrailDistanceR  = 1.0;
input int    TrailStepPoints = 20;

input group "Session filter, GMT hours (toggle in Telegram)"
input bool   UseSessionFilter      = true;
input bool   TradeLondon           = true;
input int    LondonStartGMT        = 7;
input int    LondonEndGMT          = 16;
input bool   TradeNewYork          = true;
input int    NYStartGMT            = 12;
input int    NYEndGMT              = 21;
input int    TesterServerGMTOffset = 2;  // Broker server GMT offset (backtests only)

input group "News filter (live only, toggle in Telegram)"
input bool   UseNewsFilter = true;
input int    NewsBeforeMin = 30;
input int    NewsAfterMin  = 30;

input group "Daily limits"
input double DailyLossPercent = 3.0;   // Close all + stop for the day at this % loss (0 = off)
input int    MaxTradesPerDay  = 3;     // 0 = unlimited
input int    MaxSpreadPoints  = 30;
input bool   OnePositionOnly  = true;

input group "Telegram"
input string TgToken       = "";       // Bot token from @BotFather
input long   TgChatID      = 0;        // Your chat ID (leave 0 and the bot will tell you)
input int    TgPollSeconds = 2;

input group "Dashboard"
input bool   UseDashboard      = true;
input int    DashboardSeconds  = 10;
input int    RecentTradesShown = 50;
input string DashboardURL      = "";   // Optional public link if you host the file (adds a Telegram button)

//=== Types & globals ================================================
#define NSTRAT 5
#define NMAIN  4   // 0-3 run on the main timeframe; 4 is the scalper
struct NewsItem   { datetime t; string cur; string name; };
struct OrderBlock { int dir; double hi; double lo; datetime born; bool active; };
struct Stats
{
   int    total, wins;
   double net, grossWin, grossLoss;
   int    sTotal[NSTRAT], sWins[NSTRAT];
   double sNet[NSTRAT];
};

string g_name[NSTRAT] = {"SMC", "London Breakout", "Trend Pullback", "EMA Cross", "Scalper"};
string g_code[NSTRAT] = {"smc", "lb", "tpb", "ema", "scalp"};

CTrade     trade;
int        hFast = INVALID_HANDLE, hSlow = INVALID_HANDLE, hATR = INVALID_HANDLE;
int        hEMA200 = INVALID_HANDLE, hRSI = INVALID_HANDLE;
datetime   lastBar = 0, g_lockDay = 0, g_lbDay = 0, g_newsUpdated = 0;
long       g_offset = 0, g_timerTicks = 0;
bool       g_primed = false;
NewsItem   g_news[];
OrderBlock g_ob;
int        hS_Fast = INVALID_HANDLE, hS_Slow = INVALID_HANDLE, hS_ATR = INVALID_HANDLE, hS_Trend = INVALID_HANDLE;
datetime   g_lastScalpBar = 0, g_lastScalpEntry = 0, g_scalpNotified = 0;
datetime   g_lastChartPingLocal = 0;
int        g_smcSwingLen = 3, g_smcLookback = 120, g_smcMaxAgeBars = 30;
double     g_smcSLBufferATR = 0.2, g_smcMaxSLATR = 3.0;
ENUM_TIMEFRAMES S_scalpTF;
double     S_scalpTarget, S_scalpRisk;
int        S_scalpPeriod;

// Live settings (changed from Telegram, saved across restarts)
bool   g_trading, S_aiGate, S_smcLimit, S_strat[NSTRAT], S_sess, S_lon, S_ny, S_news, S_be, S_trail;
double S_risk;

// Explicit declaration keeps MetaEditor aware of this helper at every call site.
string ScalpBlockReason();

//=== Settings persistence ===========================================
bool IsTester() { return (bool)MQLInfoInteger(MQL_TESTER); }
string GVKey(const string k) { return "RR13_" + _Symbol + "_" + IntegerToString((long)MagicNumber) + "_" + k; }

bool LoadB(const string k, bool def)
{
   if(IsTester() || !GlobalVariableCheck(GVKey(k))) return def;
   return GlobalVariableGet(GVKey(k)) > 0.5;
}
void SaveB(const string k, bool v) { if(!IsTester()) GlobalVariableSet(GVKey(k), v ? 1.0 : 0.0); }

double LoadD(const string k, double def)
{
   if(IsTester() || !GlobalVariableCheck(GVKey(k))) return def;
   return GlobalVariableGet(GVKey(k));
}
void SaveD(const string k, double v) { if(!IsTester()) GlobalVariableSet(GVKey(k), v); }

void LoadSettings()
{
   g_trading  = IsTester() ? true : StartEnabled;
   if(!IsTester()) SaveB("on", StartEnabled);
   // RR13 chart-learning mode is SMC-only: ignore any old saved strategy toggles.
   S_strat[0] = true;
   S_strat[1] = false;
   S_strat[2] = false;
   S_strat[3] = false;
   S_strat[4] = false;
   SaveB("smc", true); SaveB("lb", false); SaveB("tpb", false);
   SaveB("ema", false); SaveB("scalp", false);
   S_smcLimit = true;
   SaveB("smclim", true);
   S_aiGate = true;
   SaveB("ai", true);
   S_sess  = LoadB("sess",  UseSessionFilter);
   S_lon   = LoadB("lon",   TradeLondon);
   S_ny    = LoadB("ny",    TradeNewYork);
   S_news  = LoadB("news",  UseNewsFilter);
   S_be    = LoadB("be",    UseBreakeven);
   S_trail = LoadB("trail", UseTrailing);
   S_risk  = RiskPercent;
   if(!IsTester() && GlobalVariableCheck(GVKey("risk"))) S_risk = GlobalVariableGet(GVKey("risk"));
   S_scalpTF     = (ENUM_TIMEFRAMES)(int)LoadD("stf", (double)ScalpTF);
   S_scalpTarget = LoadD("stgt", ScalpTargetPercent);
   S_scalpPeriod = (int)LoadD("sper", ScalpTargetPeriod);
   S_scalpRisk   = LoadD("srisk", ScalpRiskPercent);
}

void SetTrading(bool on) { g_trading = on; SaveB("on", on); if(!on) CancelPending(); }

//=== Chart registration: request history only while this EA is attached ===
bool RegisterChart(const bool detach=false)
{
   if(IsTester()) return true;
   if(ChartAPIUrl == "" || ChartAPIToken == "")
   {
      Print("Chart history sync is not registered: set ChartAPIUrl and ChartAPIToken.");
      return false;
   }
   string url = ChartAPIUrl;
   if(detach)
   {
      StringReplace(url, "/attach", "/detach");
   }
   string body = StringFormat("{\"symbol\":\"%s\",\"base_tf\":\"M15\"}", _Symbol);
   char request[];
   int bytes = StringToCharArray(body, request, 0, WHOLE_ARRAY, CP_UTF8);
   if(bytes > 0) ArrayResize(request, bytes - 1);
   char response[];
   string responseHeaders;
   string headers = "Authorization: Bearer " + ChartAPIToken + "\r\nContent-Type: application/json\r\n";
   ResetLastError();
   int status = WebRequest("POST", url, headers, 5000, request, response, responseHeaders);
   if(status != 200)
   {
      if(!detach) Print("RR13 chart registration failed: HTTP ", status, ", MT5 error ", GetLastError());
      return false;
   }
   return true;
}

bool RefreshSMCConfig()
{
   if(IsTester() || ScoreAPIUrl == "" || ScoreAPIToken == "") return false;
   string symbol = _Symbol;
   StringReplace(symbol, "/", "");
   string url = ScoreAPIUrl + (StringFind(ScoreAPIUrl, "?") >= 0 ? "&" : "?")
              + "symbol=" + symbol + "&base_tf=M15";
   string headers = "Authorization: Bearer " + ScoreAPIToken + "\r\nAccept: application/json\r\n";
   char request[], response[];
   string responseHeaders;
   ResetLastError();
   int status = WebRequest("GET", url, headers, 5000, request, response, responseHeaders);
   if(status != 200) return false;
   string json = CharArrayToString(response, 0, -1, CP_UTF8);
   if(JsonStr(json, "symbol") != symbol || JsonStr(json, "base_tf") != "M15") return false;
   if(JsonStr(json, "smc_ready") != "true") return false;
   int swing = (int)StringToInteger(JsonStr(json, "smc_swing_len"));
   int lookback = (int)StringToInteger(JsonStr(json, "smc_lookback"));
   int age = (int)StringToInteger(JsonStr(json, "smc_ob_max_age_bars"));
   double buffer = StringToDouble(JsonStr(json, "smc_sl_buffer_atr"));
   double maxSL = StringToDouble(JsonStr(json, "smc_max_sl_atr"));
   if(swing < 1 || lookback < 20 || age < 1 || buffer < 0 || maxSL <= 0) return false;
   g_smcSwingLen = swing;
   g_smcLookback = lookback;
   g_smcMaxAgeBars = age;
   g_smcSLBufferATR = buffer;
   g_smcMaxSLATR = maxSL;
   return true;
}

//=== Init / deinit ==================================================
int OnInit()
{
   if(TF != PERIOD_M15 || AIBaseTF != PERIOD_M15)
   {
      Print("RR13 chart-learning mode is fixed to M15. Set TF and AIBaseTF to PERIOD_M15.");
      return INIT_PARAMETERS_INCORRECT;
   }
   if(FastEMA >= SlowEMA) { Print("FastEMA must be smaller than SlowEMA"); return INIT_PARAMETERS_INCORRECT; }
   if(RiskPercent <= 0 || RewardRatio <= 0) { Print("Risk and reward must be > 0"); return INIT_PARAMETERS_INCORRECT; }

   hFast   = iMA(_Symbol, TF, FastEMA, 0, MODE_EMA, PRICE_CLOSE);
   hSlow   = iMA(_Symbol, TF, SlowEMA, 0, MODE_EMA, PRICE_CLOSE);
   hATR    = iATR(_Symbol, TF, ATRPeriod);
   hEMA200 = iMA(_Symbol, TF, TPB_EMAPeriod, 0, MODE_EMA, PRICE_CLOSE);
   hRSI    = iRSI(_Symbol, TF, TPB_RSIPeriod, PRICE_CLOSE);
   if(hFast == INVALID_HANDLE || hSlow == INVALID_HANDLE || hATR == INVALID_HANDLE ||
      hEMA200 == INVALID_HANDLE || hRSI == INVALID_HANDLE)
      return INIT_FAILED;

   trade.SetExpertMagicNumber(MagicNumber);
   trade.SetDeviationInPoints(20);
   g_ob.active = false;
   LoadSettings();
   g_smcSwingLen = SMC_SwingLen;
   g_smcLookback = SMC_Lookback;
   g_smcMaxAgeBars = SMC_OBMaxAgeBars;
   g_smcSLBufferATR = SMC_SLBufferATR;
   g_smcMaxSLATR = SMC_MaxSLATR;
   RefreshSMCConfig();
   if(!ScalpHandles()) return INIT_FAILED;

   if(!IsTester())
   {
      EventSetTimer(1);
      RegisterChart(false);
      g_lastChartPingLocal = TimeLocal();
      UpdateNews();
      if(UseDashboard) WriteDashboard();
      ShowMenu(TgChatID, 0, "main", "RR13 EA loaded.");
   }
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   RegisterChart(true);
   EventKillTimer();
   IndicatorRelease(hFast);  IndicatorRelease(hSlow); IndicatorRelease(hATR);
   IndicatorRelease(hEMA200); IndicatorRelease(hRSI);
   ScalpRelease();
}

void OnTimer()
{
   g_timerTicks++;
   if(!IsTester() && TimeLocal() - g_lastChartPingLocal >= 30)
   {
      RegisterChart(false);
      g_lastChartPingLocal = TimeLocal();
   }
   if(!IsTester() && g_timerTicks % 30 == 0) RefreshSMCConfig();
   if(TgToken != "" && g_timerTicks % (long)MathMax(1, TgPollSeconds) == 0) PollTelegram();
   UpdateNews();
   RiskGuard();
   if(g_timerTicks % 30 == 0) CheckScalpTarget();
   if(UseDashboard && g_timerTicks % (long)MathMax(1, DashboardSeconds) == 0) WriteDashboard();
}

//=== Position helpers ===============================================
bool IsMine()
{
   return PositionGetString(POSITION_SYMBOL) == _Symbol &&
          PositionGetInteger(POSITION_MAGIC) == (long)MagicNumber;
}

bool IsMyOrder()   // call after a pending order is selected
{
   return OrderGetString(ORDER_SYMBOL) == _Symbol && OrderGetInteger(ORDER_MAGIC) == (long)MagicNumber;
}

void CancelPending()
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong t = OrderGetTicket(i);
      if(t == 0 || !IsMyOrder()) continue;
      if(!trade.OrderDelete(t)) Print("Cancel pending failed: ", trade.ResultRetcodeDescription());
   }
}

// Cancel resting SMC orders once price closes through their stop (setup invalidated)
void CheckPendingSMC()
{
   double c1 = iClose(_Symbol, TF, 1);
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong t = OrderGetTicket(i);
      if(t == 0 || !IsMyOrder()) continue;
      long type = OrderGetInteger(ORDER_TYPE);
      double sl = OrderGetDouble(ORDER_SL);
      if((type == ORDER_TYPE_BUY_LIMIT && c1 < sl) || (type == ORDER_TYPE_SELL_LIMIT && c1 > sl))
         trade.OrderDelete(t);
   }
}

string PendingText()
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong t = OrderGetTicket(i);
      if(t == 0 || !IsMyOrder()) continue;
      return "<p>Pending " + (OrderGetInteger(ORDER_TYPE) == ORDER_TYPE_BUY_LIMIT ? "buy" : "sell") + " limit at "
           + DoubleToString(OrderGetDouble(ORDER_PRICE_OPEN), _Digits) + " (SL " + DoubleToString(OrderGetDouble(ORDER_SL), _Digits)
           + ", TP " + DoubleToString(OrderGetDouble(ORDER_TP), _Digits) + ")</p>";
   }
   return "";
}

bool IsScalpPos() { return StringFind(PositionGetString(POSITION_COMMENT), "RR13 scalp") == 0; }

bool HasOpenPosition()   // main-strategy positions only; scalps are limited separately
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
      if(PositionGetTicket(i) != 0 && IsMine() && !IsScalpPos()) return true;
   return false;
}

int OpenScalps()
{
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
      if(PositionGetTicket(i) != 0 && IsMine() && IsScalpPos()) n++;
   return n;
}

double FloatingPL(int &count)
{
   double pl = 0; count = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) == 0 || !IsMine()) continue;
      count++;
      pl += PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
   }
   return pl;
}

int CloseAll()
{
   CancelPending();
   int closed = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0 || !IsMine()) continue;
      if(trade.PositionClose(t)) closed++;
      else Print("Close failed: ", trade.ResultRetcodeDescription());
   }
   return closed;
}

double CalcLots(double slDistance, double riskPct)
{
   double tickSize  = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   double tickValue = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double step      = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double minLot    = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxLot    = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(tickSize <= 0 || tickValue <= 0 || step <= 0 || slDistance <= 0) return 0;

   double riskMoney  = AccountInfoDouble(ACCOUNT_BALANCE) * riskPct / 100.0;
   double lossPerLot = (slDistance / tickSize) * tickValue;
   double lots       = MathFloor((riskMoney / lossPerLot) / step) * step;
   if(lots < minLot) { Print("Lot below broker minimum - trade skipped to avoid over-risking"); return 0; }
   lots = MathMin(lots, maxLot);
   int volDigits = (int)MathMax(0, MathCeil(-MathLog10(step)));
   return NormalizeDouble(lots, volDigits);
}

int StratFromComment(const string c)
{
   string tag = StringSubstr(c, 5);   // comment format "RR13 <code>"
   for(int k = 0; k < NSTRAT; k++) if(tag == g_code[k]) return k;
   return 3;                          // older versions = EMA Cross
}

//=== Breakeven + trailing ===========================================
void ManagePositions()
{
   if(!S_be && !S_trail) return;
   double minStops = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0 || !IsMine()) continue;
      double open  = PositionGetDouble(POSITION_PRICE_OPEN);
      double sl    = PositionGetDouble(POSITION_SL);
      double tp    = PositionGetDouble(POSITION_TP);
      bool   isBuy = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY);
      if(tp <= 0) continue;
      double R = MathAbs(tp - open) / (IsScalpPos() ? ScalpRR : RewardRatio);   // original risk, recovered from the fixed TP
      if(R <= 0) continue;

      double price  = isBuy ? SymbolInfoDouble(_Symbol, SYMBOL_BID) : SymbolInfoDouble(_Symbol, SYMBOL_ASK);
      double profit = isBuy ? price - open : open - price;
      double newSL  = sl;

      if(S_be && profit >= BE_TriggerR * R)
      {
         double be = isBuy ? open + BE_LockPoints * _Point : open - BE_LockPoints * _Point;
         if(isBuy ? (newSL < be) : (newSL > be || newSL == 0)) newSL = be;
      }
      if(S_trail && profit >= TrailStartR * R)
      {
         double tr = isBuy ? price - TrailDistanceR * R : price + TrailDistanceR * R;
         if(isBuy ? (tr > newSL) : (tr < newSL || newSL == 0)) newSL = tr;
      }
      newSL = NormalizeDouble(newSL, _Digits);
      if(MathAbs(newSL - sl) < TrailStepPoints * _Point) continue;
      if(isBuy ? (price - newSL <= minStops) : (newSL - price <= minStops)) continue;
      if(!trade.PositionModify(t, newSL, tp))
         Print("SL modify failed: ", trade.ResultRetcodeDescription());
   }
}

//=== Time helpers ===================================================
datetime ServerNow() { return IsTester() ? TimeCurrent() : TimeTradeServer(); }

int ServerOffset()
{
   if(IsTester()) return TesterServerGMTOffset * 3600;
   long diff = (long)(TimeTradeServer() - TimeGMT());
   return (int)(MathRound(diff / 1800.0) * 1800);
}

datetime GMTNow() { return ServerNow() - ServerOffset(); }

datetime DayStart()
{
   MqlDateTime d;
   TimeToStruct(TimeCurrent(), d);
   d.hour = 0; d.min = 0; d.sec = 0;
   return StructToTime(d);
}

//=== Strategies =====================================================
// Each returns 1 = buy, -1 = sell, 0 = nothing, and sets the SL distance.

int SignalEMA(const double &f[], const double &s[], double atr, double &slDist)
{
   slDist = atr * ATRMultiplier;
   if(f[1] <= s[1] && f[0] > s[0]) return 1;
   if(f[1] >= s[1] && f[0] < s[0]) return -1;
   return 0;
}

int SignalTPB(double atr, double &slDist)
{
   double e[], r[];
   ArraySetAsSeries(e, true); ArraySetAsSeries(r, true);
   if(CopyBuffer(hEMA200, 0, 1, 1, e) < 1 || CopyBuffer(hRSI, 0, 1, 2, r) < 2) return 0;
   double c1 = iClose(_Symbol, TF, 1);
   slDist = atr * ATRMultiplier;
   if(c1 > e[0] && r[1] < TPB_BuyLevel  && r[0] >= TPB_BuyLevel)  return 1;
   if(c1 < e[0] && r[1] > TPB_SellLevel && r[0] <= TPB_SellLevel) return -1;
   return 0;
}

int SignalLB(double atr, double &slDist)
{
   MqlDateTime d;
   TimeToStruct(GMTNow(), d);
   if(d.hour < LB_AsiaEndGMT || d.hour >= LB_TradeUntilGMT) return 0;
   d.hour = 0; d.min = 0; d.sec = 0;
   datetime dayGMT = StructToTime(d);
   if(g_lbDay == dayGMT) return 0;                     // one breakout per day

   int off = ServerOffset();
   MqlRates r[];
   int n = CopyRates(_Symbol, PERIOD_M15, dayGMT + LB_AsiaStartGMT * 3600 + off,
                     dayGMT + LB_AsiaEndGMT * 3600 + off - 1, r);
   if(n < 4) return 0;
   double hi = r[0].high, lo = r[0].low;
   for(int i = 1; i < n; i++) { hi = MathMax(hi, r[i].high); lo = MathMin(lo, r[i].low); }
   if(hi - lo <= 0 || hi - lo > LB_MaxRangeATR * atr) return 0;

   double c1 = iClose(_Symbol, TF, 1), c2 = iClose(_Symbol, TF, 2);
   double mid = (hi + lo) / 2.0;
   int sig = 0;
   if(c1 > hi && c2 <= hi) { sig = 1;  slDist = SymbolInfoDouble(_Symbol, SYMBOL_ASK) - mid; }
   if(c1 < lo && c2 >= lo) { sig = -1; slDist = mid - SymbolInfoDouble(_Symbol, SYMBOL_BID); }
   if(sig == 0 || slDist <= 0) return 0;
   g_lbDay = dayGMT;
   return sig;
}

bool IsSwingHigh(const MqlRates &r[], int i, int L)
{
   for(int j = 1; j <= L; j++) if(r[i - j].high >= r[i].high || r[i + j].high > r[i].high) return false;
   return true;
}
bool IsSwingLow(const MqlRates &r[], int i, int L)
{
   for(int j = 1; j <= L; j++) if(r[i - j].low <= r[i].low || r[i + j].low < r[i].low) return false;
   return true;
}

// Detect a break of structure on the last closed bar and mark its order block
void SMCUpdate()
{
   MqlRates r[];
   ArraySetAsSeries(r, true);
   int n = CopyRates(_Symbol, TF, 0, g_smcLookback, r);
   int L = g_smcSwingLen;
   if(n < L * 2 + 6) return;

   int sh = -1, sl = -1;
   for(int i = L + 2; i < n - L && (sh < 0 || sl < 0); i++)
   {
      if(sh < 0 && IsSwingHigh(r, i, L)) sh = i;
      if(sl < 0 && IsSwingLow(r, i, L))  sl = i;
   }

   if(sh > 0 && r[1].close > r[sh].high && r[2].close <= r[sh].high)       // bullish BOS
   {
      int o = 1;
      for(int k = 1; k <= sh; k++) if(r[k].low < r[o].low) o = k;          // origin of the impulse
      int ob = o;
      for(int k = o; k <= MathMin(o + 5, n - 1); k++) if(r[k].close < r[k].open) { ob = k; break; }
      g_ob.dir = 1; g_ob.hi = r[ob].high; g_ob.lo = r[ob].low; g_ob.born = r[1].time; g_ob.active = true;
   }
   else if(sl > 0 && r[1].close < r[sl].low && r[2].close >= r[sl].low)    // bearish BOS
   {
      int o = 1;
      for(int k = 1; k <= sl; k++) if(r[k].high > r[o].high) o = k;
      int ob = o;
      for(int k = o; k <= MathMin(o + 5, n - 1); k++) if(r[k].close > r[k].open) { ob = k; break; }
      g_ob.dir = -1; g_ob.hi = r[ob].high; g_ob.lo = r[ob].low; g_ob.born = r[1].time; g_ob.active = true;
   }
}

// Rest a limit order at the near edge of the fresh order block (stop beyond the far edge)
void PlaceSMCLimit(double atr)
{
   string why = BlockReason();
   if(why == "") { string ai; if(!AIAllows(g_ob.dir == 1, ai)) why = ai; }
   if(why != "") { Print("SMC limit skipped: ", why); LogSignal("SMC", g_ob.dir == 1, false, why); return; }
   if(OnePositionOnly && HasOpenPosition()) return;
   if(SymbolInfoInteger(_Symbol, SYMBOL_SPREAD) > MaxSpreadPoints) return;
   CancelPending();   // a newer setup replaces any older resting order

   bool   isBuy = (g_ob.dir == 1);
   double entry = isBuy ? g_ob.hi : g_ob.lo;
   double buf   = atr * g_smcSLBufferATR;
   double sl    = isBuy ? g_ob.lo - buf : g_ob.hi + buf;
   double slDist = MathAbs(entry - sl);
   if(slDist <= 0 || slDist > g_smcMaxSLATR * atr) return;

   double minStops = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK), bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(isBuy ? (ask - entry <= minStops) : (entry - bid <= minStops)) return;   // price too close to the zone

   double lots = CalcLots(slDist, S_risk);
   if(lots <= 0) return;
   entry = NormalizeDouble(entry, _Digits);
   sl    = NormalizeDouble(sl, _Digits);
   double tp = NormalizeDouble(isBuy ? entry + slDist * RewardRatio : entry - slDist * RewardRatio, _Digits);
   datetime exp = (datetime)(TimeCurrent() + (long)g_smcMaxAgeBars * PeriodSeconds(TF));

   bool ok = isBuy ? trade.BuyLimit(lots, entry, _Symbol, sl, tp, ORDER_TIME_SPECIFIED, exp, "RR13 smc")
                   : trade.SellLimit(lots, entry, _Symbol, sl, tp, ORDER_TIME_SPECIFIED, exp, "RR13 smc");
   if(!ok) { Print("SMC limit order failed: ", trade.ResultRetcodeDescription()); return; }
   TgSend(TgChatID, StringFormat("SMC LIMIT %s %s %.2f lots @ %s\nSL %s | TP %s | expires in %d bars",
                    isBuy ? "BUY" : "SELL", _Symbol, lots, DoubleToString(entry, _Digits),
                    DoubleToString(sl, _Digits), DoubleToString(tp, _Digits), g_smcMaxAgeBars), "");
}

int SignalSMC(double atr, double &slDist)
{
   SMCUpdate();
   CheckPendingSMC();
   if(!g_ob.active) return 0;
   MqlRates r[];
   if(CopyRates(_Symbol, TF, 1, 1, r) < 1) return 0;
   if(S_smcLimit)   // limit mode: rest an order at the block edge instead of waiting for a retest candle
   {
      if(r[0].time == g_ob.born) { PlaceSMCLimit(atr); g_ob.active = false; }
      return 0;
   }
   if(r[0].time == g_ob.born) return 0;                                   // wait for a retest
   if(Bars(_Symbol, TF, g_ob.born, r[0].time) - 1 > g_smcMaxAgeBars) { g_ob.active = false; return 0; }

   double buf = atr * g_smcSLBufferATR;
   if(g_ob.dir == 1)
   {
      if(r[0].close < g_ob.lo) { g_ob.active = false; return 0; }          // order block broken
      if(r[0].low <= g_ob.hi && r[0].close > g_ob.lo && r[0].close > r[0].open)
      {
         g_ob.active = false;
         slDist = SymbolInfoDouble(_Symbol, SYMBOL_ASK) - (g_ob.lo - buf);
         return (slDist > 0 && slDist <= g_smcMaxSLATR * atr) ? 1 : 0;
      }
   }
   else
   {
      if(r[0].close > g_ob.hi) { g_ob.active = false; return 0; }
      if(r[0].high >= g_ob.lo && r[0].close < g_ob.hi && r[0].close < r[0].open)
      {
         g_ob.active = false;
         slDist = (g_ob.hi + buf) - SymbolInfoDouble(_Symbol, SYMBOL_BID);
         return (slDist > 0 && slDist <= g_smcMaxSLATR * atr) ? -1 : 0;
      }
   }
   return 0;
}

//=== Filters ========================================================
void GetTodayStats(double &closedPL, int &opened, int &openedScalp)
{
   closedPL = 0; opened = 0; openedScalp = 0;
   if(!HistorySelect(DayStart(), TimeCurrent() + 60)) return;
   for(int i = 0; i < HistoryDealsTotal(); i++)
   {
      ulong tk = HistoryDealGetTicket(i);
      if(tk == 0) continue;
      if(HistoryDealGetString(tk, DEAL_SYMBOL) != _Symbol ||
         HistoryDealGetInteger(tk, DEAL_MAGIC) != (long)MagicNumber) continue;
      if(HistoryDealGetInteger(tk, DEAL_ENTRY) == DEAL_ENTRY_IN)
      {
         if(StringFind(HistoryDealGetString(tk, DEAL_COMMENT), "RR13 scalp") == 0) openedScalp++;
         else opened++;
      }
      closedPL += HistoryDealGetDouble(tk, DEAL_PROFIT) + HistoryDealGetDouble(tk, DEAL_SWAP)
                + HistoryDealGetDouble(tk, DEAL_COMMISSION);
   }
}

bool InHours(int h, int start, int end)
{
   return (start <= end) ? (h >= start && h < end) : (h >= start || h < end);
}

bool InSession()
{
   if(!S_sess) return true;
   MqlDateTime d;
   TimeToStruct(GMTNow(), d);
   return (S_lon && InHours(d.hour, LondonStartGMT, LondonEndGMT)) ||
          (S_ny  && InHours(d.hour, NYStartGMT, NYEndGMT));
}

void UpdateNews()
{
   if(!S_news || IsTester()) return;
   datetime now = TimeTradeServer();
   if(g_newsUpdated > 0 && now - g_newsUpdated < 300) return;
   g_newsUpdated = now;
   ArrayResize(g_news, 0);

   string curs[2];
   curs[0] = SymbolInfoString(_Symbol, SYMBOL_CURRENCY_BASE);
   curs[1] = SymbolInfoString(_Symbol, SYMBOL_CURRENCY_PROFIT);
   for(int c = 0; c < 2; c++)
   {
      if(c == 1 && curs[1] == curs[0]) continue;
      MqlCalendarValue vals[];
      if(CalendarValueHistory(vals, now - NewsAfterMin * 60, now + 86400, NULL, curs[c]) <= 0) continue;
      for(int i = 0; i < ArraySize(vals); i++)
      {
         MqlCalendarEvent ev;
         if(!CalendarEventById(vals[i].event_id, ev) || ev.importance != CALENDAR_IMPORTANCE_HIGH) continue;
         int n = ArraySize(g_news);
         ArrayResize(g_news, n + 1);
         g_news[n].t = vals[i].time; g_news[n].cur = curs[c]; g_news[n].name = ev.name;
      }
   }
   for(int i = 1; i < ArraySize(g_news); i++)
      for(int j = i; j > 0 && g_news[j].t < g_news[j - 1].t; j--)
      { NewsItem tmp = g_news[j]; g_news[j] = g_news[j - 1]; g_news[j - 1] = tmp; }
}

bool NewsBlocked(string &what)
{
   if(!S_news || IsTester()) return false;
   datetime now = TimeTradeServer();
   for(int i = 0; i < ArraySize(g_news); i++)
      if(now >= g_news[i].t - NewsBeforeMin * 60 && now <= g_news[i].t + NewsAfterMin * 60)
      { what = g_news[i].cur + " " + g_news[i].name; return true; }
   return false;
}

string BlockReason()
{
   if(!g_trading) return "Stopped";
   if(g_lockDay == DayStart()) return "Daily loss limit reached";
   if(MaxTradesPerDay > 0)
   {
      double pl; int n, ns;
      GetTodayStats(pl, n, ns);
      if(n >= MaxTradesPerDay) return "Max trades for today reached";
   }
   if(!InSession()) return "Outside trading session";
   string ev;
   if(NewsBlocked(ev)) return "High-impact news: " + ev;
   return "";
}

void RiskGuard()
{
   if(DailyLossPercent <= 0) return;
   static datetime last = 0;
   datetime now = TimeCurrent();
   if(now - last < 5) return;
   last = now;
   datetime today = DayStart();
   if(g_lockDay == today) return;

   double closedPL; int opened, openedS, openCount;
   GetTodayStats(closedPL, opened, openedS);
   double dayPL    = closedPL + FloatingPL(openCount);
   double startBal = AccountInfoDouble(ACCOUNT_BALANCE) - closedPL;
   if(startBal <= 0) return;
   if(dayPL <= -startBal * DailyLossPercent / 100.0)
   {
      g_lockDay = today;
      int closed = CloseAll();
      string msg = StringFormat("DAILY LOSS LIMIT hit (%.2f %s). Closed %d trade(s). No new trades until tomorrow.",
                                dayPL, AccountInfoString(ACCOUNT_CURRENCY), closed);
      Print(msg);
      ShowMenu(TgChatID, 0, "main", msg);
   }
}

//=== AI gate + signal log ===========================================
string DataFile(const string suffix)
{
   string n = "RR13_" + _Symbol + "_" + suffix;
   StringReplace(n, "/", "");
   return n;
}

// Reads rr13_learn.py score contract v1:
// RR13AI1,symbol,base_tf,generated_utc,bar_utc,p_long,p_short,thr_long,thr_short
bool AIAllows(bool isBuy, string &note)
{
   if(!S_aiGate || IsTester()) return true;
   string expectedSymbol = _Symbol;
   StringReplace(expectedSymbol, "/", "");
   string version, scoreSymbol, baseTf, generatedText, barText;
   string longText, shortText, longThresholdText, shortThresholdText;
   if(ScoreAPIUrl != "")
   {
      if(ScoreAPIToken == "") { note = "AI gate: remote score token is missing"; return false; }
      string url = ScoreAPIUrl + (StringFind(ScoreAPIUrl, "?") >= 0 ? "&" : "?")
                 + "symbol=" + expectedSymbol + "&base_tf=" + TFName(AIBaseTF);
      string headers = "Authorization: Bearer " + ScoreAPIToken + "\r\nAccept: application/json\r\n";
      char requestData[];
      char response[];
      string responseHeaders;
      ResetLastError();
      int status = WebRequest("GET", url, headers, 5000, requestData, response, responseHeaders);
      if(status != 200)
      {
         note = StringFormat("AI gate: score API unavailable (HTTP %d, error %d)", status, GetLastError());
         return false;
      }
      string json = CharArrayToString(response, 0, -1, CP_UTF8);
      version = JsonStr(json, "version");
      scoreSymbol = JsonStr(json, "symbol");
      baseTf = JsonStr(json, "base_tf");
      generatedText = JsonStr(json, "generated_utc");
      barText = JsonStr(json, "bar_utc");
      longText = JsonStr(json, "p_long");
      shortText = JsonStr(json, "p_short");
      longThresholdText = JsonStr(json, "thr_long");
      shortThresholdText = JsonStr(json, "thr_short");
   }
   else
   {
      int h = FileOpen(DataFile("ai.csv"), FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
      if(h == INVALID_HANDLE) { note = "AI gate: no model file (is rr13_learn.py live running?)"; return false; }
      string line = FileReadString(h);
      FileClose(h);
      string p[];
      if(StringSplit(line, ',', p) != 9) { note = "AI gate: incompatible score file; update Python scorer"; return false; }
      version = p[0]; scoreSymbol = p[1]; baseTf = p[2];
      generatedText = p[3]; barText = p[4];
      longText = p[5]; shortText = p[6]; longThresholdText = p[7]; shortThresholdText = p[8];
   }
   if(version != "RR13AI1") { note = "AI gate: incompatible score protocol"; return false; }
   if(scoreSymbol != expectedSymbol) { note = "AI gate: score symbol mismatch"; return false; }
   if(baseTf != TFName(AIBaseTF)) { note = "AI gate: score timeframe mismatch"; return false; }
   datetime nowUtc = TimeGMT();
   datetime generated = (datetime)StringToInteger(generatedText);
   datetime barTime = (datetime)StringToInteger(barText);
   long maxAge = (long)AIMaxAgeBars * PeriodSeconds(AIBaseTF);
   long generatedAge = (long)nowUtc - (long)generated;
   long barAge = (long)nowUtc - (long)barTime;
   if(generated <= 0 || barTime <= 0 || generatedAge < -60 || generatedAge > maxAge || barAge < 0 || barAge > maxAge)
   { note = "AI gate: model output is stale or clock is out of sync"; return false; }
   double pLong = StringToDouble(longText);
   double pShort = StringToDouble(shortText);
   double tLong = StringToDouble(longThresholdText);
   double tShort = StringToDouble(shortThresholdText);
   if(pLong < 0 || pLong > 1 || pShort < 0 || pShort > 1 || tLong < 0 || tLong > 1 || tShort < 0 || tShort > 1)
   { note = "AI gate: invalid score values"; return false; }
   double prob = isBuy ? pLong : pShort;
   double thr  = (AIThresholdOverride > 0) ? AIThresholdOverride : (isBuy ? tLong : tShort);
   if(thr <= 0) { note = "AI gate: model found no edge for this direction"; return false; }
   note = StringFormat("AI p=%.2f need %.2f", prob, thr);
   return prob >= thr;
}

// Every signal (taken or skipped, and why) is appended to MQL5/Files/RR13_<symbol>_signals.csv for later learning
void LogSignal(const string strat, bool isBuy, bool taken, string note)
{
   if(IsTester()) return;
   StringReplace(note, ",", ";");
   int h = FileOpen(DataFile("signals.csv"), FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(h == INVALID_HANDLE) return;
   if(FileSize(h) == 0) FileWriteString(h, "time,strategy,direction,taken,note\r\n");
   FileSeek(h, 0, SEEK_END);
   FileWriteString(h, TimeToString(TimeCurrent(), TIME_DATE | TIME_SECONDS) + "," + strat + "," + (isBuy ? "buy" : "sell")
                      + "," + (taken ? "1" : "0") + "," + note + "\r\n");
   FileClose(h);
}

//=== Scalper (M1-M15 trend scalping) ================================
string TFName(ENUM_TIMEFRAMES tf) { return StringSubstr(EnumToString(tf), 7); }   // PERIOD_M5 -> M5
string PeriodName(int p)          { return p == 0 ? "daily" : (p == 1 ? "weekly" : "monthly"); }

void ScalpRelease()
{
   if(hS_Fast  != INVALID_HANDLE) IndicatorRelease(hS_Fast);
   if(hS_Slow  != INVALID_HANDLE) IndicatorRelease(hS_Slow);
   if(hS_ATR   != INVALID_HANDLE) IndicatorRelease(hS_ATR);
   if(hS_Trend != INVALID_HANDLE) IndicatorRelease(hS_Trend);
   hS_Fast = INVALID_HANDLE; hS_Slow = INVALID_HANDLE; hS_ATR = INVALID_HANDLE; hS_Trend = INVALID_HANDLE;
}

bool ScalpHandles()
{
   ScalpRelease();
   hS_Fast  = iMA(_Symbol, S_scalpTF, ScalpFastEMA, 0, MODE_EMA, PRICE_CLOSE);
   hS_Slow  = iMA(_Symbol, S_scalpTF, ScalpSlowEMA, 0, MODE_EMA, PRICE_CLOSE);
   hS_ATR   = iATR(_Symbol, S_scalpTF, ATRPeriod);
   hS_Trend = iMA(_Symbol, ScalpTrendTF, ScalpTrendEMA, 0, MODE_EMA, PRICE_CLOSE);
   g_lastScalpBar = 0;
   return hS_Fast != INVALID_HANDLE && hS_Slow != INVALID_HANDLE &&
          hS_ATR != INVALID_HANDLE && hS_Trend != INVALID_HANDLE;
}

datetime ScalpPeriodStart()
{
   datetime d0 = DayStart();
   if(S_scalpPeriod == 0) return d0;
   MqlDateTime d;
   TimeToStruct(d0, d);
   if(S_scalpPeriod == 1) return d0 - ((d.day_of_week + 6) % 7) * 86400;   // Monday
   d.day = 1;
   return StructToTime(d);
}

// Scalper closed P/L this period, as % of the balance at the start of the period
double ScalpProgress(double &plMoney)
{
   datetime from = ScalpPeriodStart();
   plMoney = 0;
   double allPL = 0;
   if(!HistorySelect(from - 7 * 86400, TimeCurrent() + 60)) return 0;
   long ids[];
   for(int i = 0; i < HistoryDealsTotal(); i++)
   {
      ulong tk = HistoryDealGetTicket(i);
      if(tk == 0) continue;
      if(HistoryDealGetString(tk, DEAL_SYMBOL) != _Symbol ||
         HistoryDealGetInteger(tk, DEAL_MAGIC) != (long)MagicNumber) continue;
      long pid = HistoryDealGetInteger(tk, DEAL_POSITION_ID);
      bool isScalp = false;
      if(HistoryDealGetInteger(tk, DEAL_ENTRY) == DEAL_ENTRY_IN)
      {
         if(StringFind(HistoryDealGetString(tk, DEAL_COMMENT), "RR13 scalp") == 0)
         { int m = ArraySize(ids); ArrayResize(ids, m + 1); ids[m] = pid; isScalp = true; }
      }
      else
         for(int m = 0; m < ArraySize(ids); m++) if(ids[m] == pid) { isScalp = true; break; }

      if((datetime)HistoryDealGetInteger(tk, DEAL_TIME) < from) continue;
      double pl = HistoryDealGetDouble(tk, DEAL_PROFIT) + HistoryDealGetDouble(tk, DEAL_SWAP)
                + HistoryDealGetDouble(tk, DEAL_COMMISSION);
      allPL += pl;
      if(isScalp) plMoney += pl;
   }
   double base = AccountInfoDouble(ACCOUNT_BALANCE) - allPL;
   return base > 0 ? 100.0 * plMoney / base : 0;
}

string ScalpBlockReason()
{
   if(!g_trading)   return "Stopped";
   if(!S_strat[4])  return "Scalper off";
   if(g_lockDay == DayStart()) return "Daily loss limit reached";
   double plm;
   if(S_scalpTarget > 0 && ScalpProgress(plm) >= S_scalpTarget)
      return StringFormat("%.0f%% %s target reached", S_scalpTarget, PeriodName(S_scalpPeriod));
   double pl; int n, ns;
   GetTodayStats(pl, n, ns);
   if(ScalpMaxTradesDay > 0 && ns >= ScalpMaxTradesDay) return "Max scalps for today reached";
   if(!InSession()) return "Outside trading session";
   string ev;
   if(NewsBlocked(ev)) return "High-impact news: " + ev;
   return "";
}

void CheckScalpTarget()
{
   if(!S_strat[4] || S_scalpTarget <= 0) return;
   datetime ps = ScalpPeriodStart();
   if(g_scalpNotified == ps) return;
   double plm;
   double pct = ScalpProgress(plm);
   if(pct < S_scalpTarget) return;
   g_scalpNotified = ps;
   ShowMenu(TgChatID, 0, "scalp", StringFormat("SCALP TARGET HIT: +%.2f%% (%.2f %s). No new scalps until the %s period resets.",
                                               pct, plm, AccountInfoString(ACCOUNT_CURRENCY), PeriodName(S_scalpPeriod)));
}

void ScalpTick()
{
   if(!S_strat[4]) return;
   datetime bar = iTime(_Symbol, S_scalpTF, 0);
   if(bar == 0 || bar == g_lastScalpBar) return;

   double f[], s[], a[], t[];
   ArraySetAsSeries(f, true); ArraySetAsSeries(s, true); ArraySetAsSeries(a, true); ArraySetAsSeries(t, true);
   if(CopyBuffer(hS_Fast, 0, 1, 2, f) < 2 || CopyBuffer(hS_Slow, 0, 1, 2, s) < 2 ||
      CopyBuffer(hS_ATR, 0, 1, 1, a) < 1 || CopyBuffer(hS_Trend, 0, 1, 4, t) < 4)
      return;
   MqlRates r[];
   ArraySetAsSeries(r, true);
   int nb = CopyRates(_Symbol, S_scalpTF, 1, (int)MathMax(ScalpSwingBars, 2), r);
   if(nb < 2) return;
   g_lastScalpBar = bar;

   // Trend: price on the right side of the trend EMA, EMA sloping that way, fast EMA above/below slow
   double tClose = iClose(_Symbol, ScalpTrendTF, 1);
   bool up   = tClose > t[0] && t[0] > t[3] && f[0] > s[0];
   bool down = tClose < t[0] && t[0] < t[3] && f[0] < s[0];

   // Entry: pullback into the slow EMA, then a candle closing back past the fast EMA with the trend
   int sig = 0;
   if(up   && (r[0].low  <= s[0] || r[1].low  <= s[1]) && r[0].close > f[0] && r[0].close > r[0].open) sig = 1;
   if(down && (r[0].high >= s[0] || r[1].high >= s[1]) && r[0].close < f[0] && r[0].close < r[0].open) sig = -1;
   if(sig == 0) return;

   string why = ScalpBlockReason();
   if(why == "") { string ai; if(!AIAllows(sig > 0, ai)) why = ai; }
   if(why != "") { Print("Scalp signal skipped: ", why); LogSignal("Scalper", sig > 0, false, why); return; }
   if(OpenScalps() >= ScalpMaxOpen) return;
   if(g_lastScalpEntry > 0 && Bars(_Symbol, S_scalpTF, g_lastScalpEntry, bar) - 1 < ScalpCooldownBars) return;
   if(SymbolInfoInteger(_Symbol, SYMBOL_SPREAD) > ScalpMaxSpreadPoints) { Print("Scalp skipped: spread too wide"); return; }

   bool   isBuy  = (sig > 0);
   double ask    = SymbolInfoDouble(_Symbol, SYMBOL_ASK), bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double price  = isBuy ? ask : bid;
   double atr    = a[0];
   double ext    = isBuy ? r[0].low : r[0].high;
   for(int i = 1; i < nb; i++) ext = isBuy ? MathMin(ext, r[i].low) : MathMax(ext, r[i].high);
   double slDist = MathMax(atr * ScalpATRMult, (isBuy ? price - ext : ext - price) + (ask - bid));
   if(slDist > ScalpMaxSLATR * atr) return;
   double minStops = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   if(slDist <= minStops) slDist = minStops + 10 * _Point;

   double lots = CalcLots(slDist, S_scalpRisk);
   if(lots <= 0) return;
   double sl = NormalizeDouble(isBuy ? price - slDist : price + slDist, _Digits);
   double tp = NormalizeDouble(isBuy ? price + slDist * ScalpRR : price - slDist * ScalpRR, _Digits);
   bool ok = isBuy ? trade.Buy(lots, _Symbol, price, sl, tp, "RR13 scalp")
                   : trade.Sell(lots, _Symbol, price, sl, tp, "RR13 scalp");
   if(!ok) { Print("Scalp order failed: ", trade.ResultRetcodeDescription()); return; }
   g_lastScalpEntry = bar;
   LogSignal("Scalper", isBuy, true, "filled");
   TgSend(TgChatID, StringFormat("SCALP %s %s %.2f lots @ %s  [%s]\nSL %s | TP %s | Risk %.2f%%",
                    isBuy ? "BUY" : "SELL", _Symbol, lots, DoubleToString(price, _Digits), TFName(S_scalpTF),
                    DoubleToString(sl, _Digits), DoubleToString(tp, _Digits), S_scalpRisk), "");
}

//=== Main trading loop ==============================================
void OnTick()
{
   ManagePositions();
   RiskGuard();
   ScalpTick();

   datetime bar = iTime(_Symbol, TF, 0);
   if(bar == 0 || bar == lastBar) return;

   double f[], s[], a[];
   ArraySetAsSeries(f, true); ArraySetAsSeries(s, true); ArraySetAsSeries(a, true);
   if(CopyBuffer(hFast, 0, 1, 2, f) < 2 || CopyBuffer(hSlow, 0, 1, 2, s) < 2 ||
      CopyBuffer(hATR, 0, 1, 1, a) < 1)
      return;
   lastBar = bar;
   double atr = a[0];

   // Run every enabled strategy (keeps their state current); first signal by priority wins
   int    sig[NSTRAT];
   double dist[NSTRAT];
   ArrayInitialize(sig, 0); ArrayInitialize(dist, 0);
   if(S_strat[0]) sig[0] = SignalSMC(atr, dist[0]);
   if(S_strat[1]) sig[1] = SignalLB(atr, dist[1]);
   if(S_strat[2]) sig[2] = SignalTPB(atr, dist[2]);
   if(S_strat[3]) sig[3] = SignalEMA(f, s, atr, dist[3]);

   int pick = -1;
   for(int k = 0; k < NMAIN; k++) if(sig[k] != 0) { pick = k; break; }
   if(pick < 0) return;

   string why = BlockReason();
   if(why == "") { string ai; if(!AIAllows(sig[pick] > 0, ai)) why = ai; }
   if(why != "") { Print(g_name[pick], " signal skipped: ", why); LogSignal(g_name[pick], sig[pick] > 0, false, why); return; }
   if(OnePositionOnly && HasOpenPosition()) return;
   if(SymbolInfoInteger(_Symbol, SYMBOL_SPREAD) > MaxSpreadPoints) { Print("Signal skipped: spread too wide"); return; }

   double slDist   = dist[pick];
   double minStops = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   if(slDist <= minStops) slDist = minStops + 10 * _Point;
   double tpDist = slDist * RewardRatio;
   double lots   = CalcLots(slDist, S_risk);
   if(lots <= 0) return;

   bool isBuy = (sig[pick] > 0);
   double price = isBuy ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double sl = NormalizeDouble(isBuy ? price - slDist : price + slDist, _Digits);
   double tp = NormalizeDouble(isBuy ? price + tpDist : price - tpDist, _Digits);
   string cmt = "RR13 " + g_code[pick];
   bool ok = isBuy ? trade.Buy(lots, _Symbol, price, sl, tp, cmt) : trade.Sell(lots, _Symbol, price, sl, tp, cmt);

   if(ok) LogSignal(g_name[pick], isBuy, true, "filled");
   if(!ok) Print("Order failed: ", trade.ResultRetcodeDescription());
   else TgSend(TgChatID, StringFormat("%s %s %.2f lots @ %s  [%s]\nSL %s | TP %s | Risk %.1f%%",
                         isBuy ? "BUY" : "SELL", _Symbol, lots, DoubleToString(price, _Digits), g_name[pick],
                         DoubleToString(sl, _Digits), DoubleToString(tp, _Digits), S_risk), "");
}

//=== Stats ==========================================================
string ReasonText(long r)
{
   if(r == DEAL_REASON_TP) return "Take profit";
   if(r == DEAL_REASON_SL) return "Stop loss";
   if(r == DEAL_REASON_SO) return "Stop out";
   return "Closed";
}

string HtmlEsc(string s)
{
   StringReplace(s, "&", "&amp;"); StringReplace(s, "<", "&lt;");
   StringReplace(s, ">", "&gt;");  StringReplace(s, "'", "&#39;");
   return s;
}

void ComputeStats(Stats &st, double &curve[], string &rows, int maxRows)
{
   st.total = 0; st.wins = 0; st.net = 0; st.grossWin = 0; st.grossLoss = 0;
   for(int k = 0; k < NSTRAT; k++) { st.sTotal[k] = 0; st.sWins[k] = 0; st.sNet[k] = 0; }
   ArrayResize(curve, 0);
   rows = "";
   if(!HistorySelect(0, TimeCurrent() + 86400)) return;

   long posIds[]; int posStrat[];
   int n = HistoryDealsTotal();
   double cum = 0;

   for(int i = 0; i < n; i++)
   {
      ulong tk = HistoryDealGetTicket(i);
      if(tk == 0) continue;
      if(HistoryDealGetString(tk, DEAL_SYMBOL) != _Symbol ||
         HistoryDealGetInteger(tk, DEAL_MAGIC) != (long)MagicNumber) continue;
      double pl = HistoryDealGetDouble(tk, DEAL_PROFIT) + HistoryDealGetDouble(tk, DEAL_SWAP)
                + HistoryDealGetDouble(tk, DEAL_COMMISSION);
      st.net += pl; cum += pl;
      long entry = HistoryDealGetInteger(tk, DEAL_ENTRY);
      long pid   = HistoryDealGetInteger(tk, DEAL_POSITION_ID);

      if(entry == DEAL_ENTRY_IN)
      {
         int m = ArraySize(posIds);
         ArrayResize(posIds, m + 1); ArrayResize(posStrat, m + 1);
         posIds[m] = pid; posStrat[m] = StratFromComment(HistoryDealGetString(tk, DEAL_COMMENT));
         continue;
      }
      if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY) continue;

      int sIdx = 3;
      for(int m = ArraySize(posIds) - 1; m >= 0; m--) if(posIds[m] == pid) { sIdx = posStrat[m]; break; }
      st.total++; st.sTotal[sIdx]++; st.sNet[sIdx] += pl;
      if(pl > 0) { st.wins++; st.sWins[sIdx]++; st.grossWin += pl; } else st.grossLoss += -pl;
      int sz = ArraySize(curve);
      ArrayResize(curve, sz + 1);
      curve[sz] = cum;
   }

   int shown = 0;
   for(int i = n - 1; i >= 0 && shown < maxRows; i--)
   {
      ulong tk = HistoryDealGetTicket(i);
      if(tk == 0) continue;
      if(HistoryDealGetString(tk, DEAL_SYMBOL) != _Symbol ||
         HistoryDealGetInteger(tk, DEAL_MAGIC) != (long)MagicNumber) continue;
      long entry = HistoryDealGetInteger(tk, DEAL_ENTRY);
      if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY) continue;
      long pid = HistoryDealGetInteger(tk, DEAL_POSITION_ID);
      int sIdx = 3;
      for(int m = ArraySize(posIds) - 1; m >= 0; m--) if(posIds[m] == pid) { sIdx = posStrat[m]; break; }
      double pl = HistoryDealGetDouble(tk, DEAL_PROFIT) + HistoryDealGetDouble(tk, DEAL_SWAP)
                + HistoryDealGetDouble(tk, DEAL_COMMISSION);
      datetime t = (datetime)HistoryDealGetInteger(tk, DEAL_TIME);
      string side = (HistoryDealGetInteger(tk, DEAL_TYPE) == DEAL_TYPE_SELL) ? "Buy" : "Sell";
      rows += "<tr data-s='" + g_code[sIdx] + "'><td data-v='" + IntegerToString((long)t) + "'>"
            + TimeToString(t, TIME_DATE | TIME_MINUTES) + "</td><td>" + g_name[sIdx]
            + "</td><td>" + side
            + "</td><td>" + DoubleToString(HistoryDealGetDouble(tk, DEAL_VOLUME), 2)
            + "</td><td>" + DoubleToString(HistoryDealGetDouble(tk, DEAL_PRICE), _Digits)
            + "</td><td>" + ReasonText(HistoryDealGetInteger(tk, DEAL_REASON))
            + "</td><td data-v='" + DoubleToString(pl, 2) + "' class='" + (pl >= 0 ? "pos" : "neg") + "'>"
            + DoubleToString(pl, 2) + "</td></tr>";
      shown++;
   }
}

string OnOff(bool b) { return b ? "ON" : "off"; }

string StatusText()
{
   int openN;
   double floating = FloatingPL(openN);
   string why = BlockReason();
   string strats = "";
   for(int k = 0; k < NSTRAT; k++) if(S_strat[k]) strats += (strats == "" ? "" : ", ") + g_name[k];
   if(strats == "") strats = "none";
   return StringFormat("RR13 | %s | Trading: %s\nState: %s\nStrategies: %s\nRisk: %.1f%% | Session filter: %s | News filter: %s | AI gate: %s\nOpen trades: %d | Floating P/L: %.2f %s\nBalance: %.2f | Equity: %.2f",
                       _Symbol, g_trading ? "ON" : "OFF", why == "" ? "Watching for signals" : why, strats,
                       S_risk, OnOff(S_sess), OnOff(S_news), OnOff(S_aiGate), openN, floating, AccountInfoString(ACCOUNT_CURRENCY),
                       AccountInfoDouble(ACCOUNT_BALANCE), AccountInfoDouble(ACCOUNT_EQUITY));
}

string StatsText()
{
   Stats st; double c[]; string r;
   ComputeStats(st, c, r, 0);
   double tpl; int tn, tns;
   GetTodayStats(tpl, tn, tns);
   double wr = st.total > 0 ? 100.0 * st.wins / st.total : 0;
   string pf = st.grossLoss > 0 ? DoubleToString(st.grossWin / st.grossLoss, 2) : "-";
   string out = StringFormat("STATS %s (all time)\nClosed trades: %d | Win rate: %.1f%%\nNet: %.2f %s | Profit factor: %s\nToday: %d trade(s), P/L %.2f\n\nBy strategy:",
                             _Symbol, st.total, wr, st.net, AccountInfoString(ACCOUNT_CURRENCY), pf, tn + tns, tpl);
   for(int k = 0; k < NSTRAT; k++)
   {
      double swr = st.sTotal[k] > 0 ? 100.0 * st.sWins[k] / st.sTotal[k] : 0;
      out += StringFormat("\n%s: %d trades, %.0f%% win, net %.2f", g_name[k], st.sTotal[k], swr, st.sNet[k]);
   }
   return out;
}

//=== Dashboard (interactive HTML) ===================================
string Card(const string label, const string value, const string cls)
{
   return "<div class='card'><div class='muted'>" + label + "</div><div class='v " + cls + "'>" + value + "</div></div>";
}
string Chip(const string label, bool on) { return "<span class='chip " + (on ? "c-on" : "c-off") + "'>" + label + "</span>"; }

string CurveSvg(const double &c[])
{
   int n = ArraySize(c);
   if(n < 2) return "<p class='muted'>The equity curve appears after 2 closed trades.</p>";
   double mn = 0, mx = 0;
   for(int i = 0; i < n; i++) { mn = MathMin(mn, c[i]); mx = MathMax(mx, c[i]); }
   if(mx - mn <= 0) mx = mn + 1;
   string pts = "";
   for(int i = 0; i < n; i++)
      pts += DoubleToString(i * 600.0 / (n - 1), 1) + "," + DoubleToString(145 - (c[i] - mn) / (mx - mn) * 135, 1) + " ";
   string zy = DoubleToString(145 - (0 - mn) / (mx - mn) * 135, 1);
   return "<div class='eqwrap'><div id='tip'></div><svg id='eq' viewBox='0 0 600 150' preserveAspectRatio='none' class='curve'>"
        + "<line x1='0' x2='600' y1='" + zy + "' y2='" + zy + "' class='zero'/>"
        + "<polyline points='" + pts + "' class='line'/></svg></div>";
}

string BuildHtml()
{
   Stats st; double curve[]; string recent;
   ComputeStats(st, curve, recent, RecentTradesShown);
   double todayPL; int todayN, todayS;
   GetTodayStats(todayPL, todayN, todayS);
   int openN;
   double floating = FloatingPL(openN);
   string why = BlockReason();
   string cur = AccountInfoString(ACCOUNT_CURRENCY);

   string stCls, stTxt;
   if(!g_trading)     { stCls = "off";  stTxt = "STOPPED"; }
   else if(why != "") { stCls = "wait"; stTxt = "PAUSED: " + HtmlEsc(why); }
   else               { stCls = "on";   stTxt = "ACTIVE: watching for signals"; }

   double wr = st.total > 0 ? 100.0 * st.wins / st.total : 0;
   string pf = st.grossLoss > 0 ? DoubleToString(st.grossWin / st.grossLoss, 2) : "-";
   string maxT = MaxTradesPerDay > 0 ? IntegerToString(MaxTradesPerDay) : "&infin;";

   string chips = "";
   for(int k = 0; k < NSTRAT; k++) chips += Chip(g_name[k], S_strat[k]);
   chips += Chip("Session filter", S_sess) + Chip("London", S_lon) + Chip("New York", S_ny)
          + Chip("News filter", S_news) + Chip("AI gate", S_aiGate) + Chip("Breakeven", S_be) + Chip("Trailing", S_trail)
          + "<span class='chip'>Risk " + DoubleToString(S_risk, 1) + "%</span>";

   string openRows = "";
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) == 0 || !IsMine()) continue;
      double pl = PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
      openRows += "<tr><td>" + g_name[StratFromComment(PositionGetString(POSITION_COMMENT))]
                + "</td><td>" + (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? "Buy" : "Sell")
                + "</td><td>" + DoubleToString(PositionGetDouble(POSITION_VOLUME), 2)
                + "</td><td>" + DoubleToString(PositionGetDouble(POSITION_PRICE_OPEN), _Digits)
                + "</td><td>" + DoubleToString(PositionGetDouble(POSITION_SL), _Digits)
                + "</td><td>" + DoubleToString(PositionGetDouble(POSITION_TP), _Digits)
                + "</td><td class='" + (pl >= 0 ? "pos" : "neg") + "'>" + DoubleToString(pl, 2) + "</td></tr>";
   }
   if(openRows == "") openRows = "<tr><td colspan='7' class='muted'>No open trades</td></tr>";
   if(recent == "")   recent   = "<tr><td colspan='7' class='muted'>No closed trades yet</td></tr>";

   string zone = "<p class='muted'>No active order block.</p>";
   if(S_strat[0] && g_ob.active)
      zone = "<p>" + (g_ob.dir > 0 ? "<span class='pos'>Bullish</span>" : "<span class='neg'>Bearish</span>")
           + " order block " + DoubleToString(g_ob.lo, _Digits) + " &ndash; " + DoubleToString(g_ob.hi, _Digits)
           + " <span class='muted'>(since " + TimeToString(g_ob.born, TIME_DATE | TIME_MINUTES) + ")</span></p>";

   zone += PendingText();

   string srows = "", opts = "<option value='all'>All strategies</option>";
   for(int k = 0; k < NSTRAT; k++)
   {
      double swr = st.sTotal[k] > 0 ? 100.0 * st.sWins[k] / st.sTotal[k] : 0;
      srows += "<tr><td>" + g_name[k] + "</td><td>" + (S_strat[k] ? "<span class='pos'>ON</span>" : "<span class='muted'>off</span>")
             + "</td><td>" + IntegerToString(st.sTotal[k]) + "</td><td>" + DoubleToString(swr, 1) + "%</td><td class='"
             + (st.sNet[k] >= 0 ? "pos" : "neg") + "'>" + DoubleToString(st.sNet[k], 2) + "</td></tr>";
      opts += "<option value='" + g_code[k] + "'>" + g_name[k] + "</option>";
   }

   string newsRows = "";
   if(!S_news) newsRows = "<tr><td colspan='3' class='muted'>News filter is off</td></tr>";
   else
   {
      datetime now = TimeTradeServer();
      for(int i = 0; i < ArraySize(g_news); i++)
      {
         if(g_news[i].t < now - NewsAfterMin * 60) continue;
         newsRows += "<tr><td>" + TimeToString(g_news[i].t, TIME_DATE | TIME_MINUTES) + "</td><td>"
                   + g_news[i].cur + "</td><td>" + HtmlEsc(g_news[i].name) + "</td></tr>";
      }
      if(newsRows == "") newsRows = "<tr><td colspan='3' class='muted'>No high-impact news in the next 24h</td></tr>";
   }

   double splm;
   double spct  = ScalpProgress(splm);
   double sfill = S_scalpTarget > 0 ? MathMax(0, MathMin(100, spct / S_scalpTarget * 100)) : 0;
   string swhy  = ScalpBlockReason();
   string scalpPanel = "<div class='panel'><h2>Scalper &middot; " + TFName(S_scalpTF) + "</h2>"
      + "<p>" + PeriodName(S_scalpPeriod) + " target +" + DoubleToString(S_scalpTarget, 0) + "%: <b class='"
      + (spct >= 0 ? "pos" : "neg") + "'>" + DoubleToString(spct, 2) + "%</b> (" + DoubleToString(splm, 2) + " " + cur + ")</p>"
      + "<div class='bar'><i style='width:" + DoubleToString(sfill, 1) + "%'></i></div>"
      + "<p class='muted'>Status: " + HtmlEsc(swhy == "" ? "Active" : swhy) + " &middot; scalps today " + IntegerToString(todayS)
      + " / " + IntegerToString(ScalpMaxTradesDay) + " &middot; open " + IntegerToString(OpenScalps()) + " / "
      + IntegerToString(ScalpMaxOpen) + " &middot; risk " + DoubleToString(S_scalpRisk, 2) + "%</p></div>";

   string eqData = "";
   for(int i = 0; i < ArraySize(curve); i++) eqData += (i > 0 ? "," : "") + DoubleToString(curve[i], 2);

   string css =
      ":root{--bg:#f6f7f9;--card:#fff;--text:#1a1d23;--muted:#6b7280;--line:#e5e7eb;--pos:#15803d;--neg:#b91c1c;--accent:#2563eb}"
    + "@media (prefers-color-scheme:dark){:root{--bg:#0f1115;--card:#181b22;--text:#e6e8ec;--muted:#9aa1ad;--line:#2a2f3a;--pos:#4ade80;--neg:#f87171;--accent:#60a5fa}}"
    + "*{box-sizing:border-box}body{margin:0;padding:16px;font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;background:var(--bg);color:var(--text)}"
    + ".wrap{max-width:1000px;margin:0 auto}h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:0 0 10px}.muted{color:var(--muted);font-size:13px}"
    + ".status{display:inline-block;padding:5px 12px;border-radius:999px;font-size:13px;font-weight:600;margin:10px 0 12px}"
    + ".status.on{background:rgba(34,197,94,.15);color:var(--pos)}.status.off{background:rgba(239,68,68,.15);color:var(--neg)}.status.wait{background:rgba(59,130,246,.15);color:var(--accent)}"
    + ".chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:14px}.chip{font-size:12px;padding:3px 9px;border-radius:999px;border:1px solid var(--line)}"
    + ".c-on{color:var(--pos)}.c-off{color:var(--muted);text-decoration:line-through}"
    + ".tabs{display:none;gap:6px;margin:0 0 14px;overflow-x:auto}body.js .tabs{display:flex}"
    + ".tabs button{font:inherit;font-size:13px;padding:7px 14px;border-radius:999px;border:1px solid var(--line);background:var(--card);color:var(--text);cursor:pointer;white-space:nowrap}"
    + ".tabs button.act{background:var(--accent);border-color:var(--accent);color:#fff}"
    + ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:16px}"
    + ".card,.panel{background:var(--card);border:1px solid var(--line);border-radius:10px}.card{padding:12px}.panel{padding:14px;margin-bottom:16px}"
    + ".v{font-size:20px;font-weight:600;margin-top:4px}.tbl{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}"
    + "th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);white-space:nowrap}th{color:var(--muted);font-weight:500}"
    + "#tt th{cursor:pointer;user-select:none}.pos{color:var(--pos)}.neg{color:var(--neg)}"
    + "select{font:inherit;font-size:13px;padding:6px 8px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--text);margin-bottom:10px}"
    + ".eqwrap{position:relative}#tip{position:absolute;top:0;display:none;background:var(--text);color:var(--bg);font-size:12px;padding:3px 7px;border-radius:6px;pointer-events:none}"
    + ".bar{height:8px;background:var(--line);border-radius:4px;overflow:hidden;margin:6px 0 8px}.bar i{display:block;height:100%;background:var(--pos)}"
    + ".curve{width:100%;height:150px;display:block}.curve .line{fill:none;stroke:var(--accent);stroke-width:2;vector-effect:non-scaling-stroke}"
    + ".curve .zero{stroke:var(--muted);stroke-dasharray:4 4;opacity:.5;vector-effect:non-scaling-stroke}";

   string js =
      "var EQ=[" + eqData + "];(function(){document.body.classList.add('js');"
    + "var tabs=document.querySelectorAll('.tabs button');"
    + "function show(id){if(!document.getElementById(id))id='ov';document.querySelectorAll('.tab').forEach(function(t){t.style.display=t.id===id?'block':'none'});"
    + "tabs.forEach(function(b){b.classList.toggle('act',b.getAttribute('data-t')===id)});try{history.replaceState(null,'','#'+id)}catch(e){}}"
    + "tabs.forEach(function(b){b.onclick=function(){show(b.getAttribute('data-t'))}});show((location.hash||'#ov').slice(1));"
    + "var sel=document.getElementById('fs');if(sel)sel.onchange=function(){document.querySelectorAll('#tt tbody tr').forEach(function(r){"
    + "var s=r.getAttribute('data-s');r.style.display=(sel.value==='all'||!s||s===sel.value)?'':'none'})};"
    + "document.querySelectorAll('#tt th').forEach(function(th,i){th.onclick=function(){var tb=document.querySelector('#tt tbody');"
    + "var rows=Array.prototype.slice.call(tb.rows);var asc=th.getAttribute('data-asc')!=='1';th.setAttribute('data-asc',asc?'1':'0');"
    + "rows.sort(function(a,b){if(!a.cells[i]||!b.cells[i])return 0;var x=a.cells[i].getAttribute('data-v')||a.cells[i].textContent,y=b.cells[i].getAttribute('data-v')||b.cells[i].textContent;"
    + "var nx=parseFloat(x),ny=parseFloat(y);var c=(!isNaN(nx)&&!isNaN(ny))?nx-ny:x.localeCompare(y);return asc?c:-c});"
    + "rows.forEach(function(r){tb.appendChild(r)})}});"
    + "var eq=document.getElementById('eq'),tip=document.getElementById('tip');"
    + "function mv(e){var b=eq.getBoundingClientRect();var i=Math.round((e.clientX-b.left)/b.width*(EQ.length-1));i=Math.max(0,Math.min(EQ.length-1,i));"
    + "tip.textContent='Trade '+(i+1)+': '+EQ[i].toFixed(2);tip.style.display='block';tip.style.left=Math.max(0,Math.min(b.width-110,e.clientX-b.left))+'px'}"
    + "if(eq&&EQ.length>1){eq.addEventListener('mousemove',mv);eq.addEventListener('touchmove',function(e){mv(e.touches[0])},{passive:true});"
    + "eq.addEventListener('mouseleave',function(){tip.style.display='none'})}})();";

   return
      "<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
    + "<meta http-equiv='refresh' content='" + IntegerToString(MathMax(10, DashboardSeconds)) + "'>"
    + "<title>RR13 " + _Symbol + "</title><style>" + css + "</style></head><body><div class='wrap'>"
    + "<h1>RR13 EA &middot; " + _Symbol + "</h1>"
    + "<div class='muted'>Updated " + TimeToString(TimeCurrent(), TIME_DATE | TIME_SECONDS) + " (server time)</div>"
    + "<div class='status " + stCls + "'>" + stTxt + "</div><div class='chips'>" + chips + "</div>"
    + "<div class='tabs'><button data-t='ov'>Overview</button><button data-t='tr'>Trades</button>"
    + "<button data-t='st'>Strategies</button><button data-t='nw'>News</button></div>"

    + "<div class='tab' id='ov'><div class='grid'>"
    + Card("Balance", DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2) + " " + cur, "")
    + Card("Equity", DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2) + " " + cur, "")
    + Card("Today P/L (closed)", DoubleToString(todayPL, 2), todayPL >= 0 ? "pos" : "neg")
    + Card("Floating P/L", DoubleToString(floating, 2), floating >= 0 ? "pos" : "neg")
    + Card("Trades today", IntegerToString(todayN) + " / " + maxT + " <span class='muted'>+" + IntegerToString(todayS) + " scalps</span>", "")
    + Card("Win rate", DoubleToString(wr, 1) + "%", "")
    + Card("Net profit", DoubleToString(st.net, 2), st.net >= 0 ? "pos" : "neg")
    + Card("Profit factor", pf, "")
    + "</div><div class='panel'><h2>Equity curve (closed trades)</h2>" + CurveSvg(curve) + "</div>"
    + "<div class='panel'><h2>Open trades</h2><div class='tbl'><table><tr><th>Strategy</th><th>Side</th><th>Lots</th><th>Entry</th><th>SL</th><th>TP</th><th>P/L</th></tr>"
    + openRows + "</table></div></div>"
    + scalpPanel + "<div class='panel'><h2>SMC zone</h2>" + zone + "</div></div>"

    + "<div class='tab' id='tr'><div class='panel'><h2>Closed trades</h2><select id='fs'>" + opts + "</select>"
    + "<div class='tbl'><table id='tt'><thead><tr><th>Closed</th><th>Strategy</th><th>Side</th><th>Lots</th><th>Exit</th><th>Reason</th><th>P/L</th></tr></thead><tbody>"
    + recent + "</tbody></table></div><p class='muted'>Tap a column header to sort.</p></div></div>"

    + "<div class='tab' id='st'><div class='panel'><h2>Performance by strategy</h2><div class='tbl'><table>"
    + "<tr><th>Strategy</th><th>Status</th><th>Trades</th><th>Win rate</th><th>Net</th></tr>" + srows
    + "</table></div></div></div>"

    + "<div class='tab' id='nw'><div class='panel'><h2>High-impact news (server time)</h2><div class='tbl'><table>"
    + "<tr><th>Time</th><th>Currency</th><th>Event</th></tr>" + newsRows + "</table></div></div></div>"

    + "</div><script>" + js + "</script></body></html>";
}

string DashFileName()
{
   string name = "RR13_" + _Symbol + "_dashboard.html";
   StringReplace(name, "/", "");
   return name;
}

void WriteDashboard()
{
   int h = FileOpen(DashFileName(), FILE_WRITE | FILE_TXT | FILE_ANSI, 0, CP_UTF8);
   if(h == INVALID_HANDLE) { Print("Dashboard write failed: ", GetLastError()); return; }
   FileWriteString(h, BuildHtml());
   FileClose(h);
}

//=== Telegram transport =============================================
string JsonEscape(string s)
{
   StringReplace(s, "\\", "\\\\");
   StringReplace(s, "\"", "\\\"");
   StringReplace(s, "\n", "\\n");
   return s;
}

string JsonStr(const string &src, const string key, int from = 0)
{
   string pat = "\"" + key + "\":\"";
   int p = StringFind(src, pat, from);
   if(p < 0) return "";
   p += StringLen(pat);
   string out = "";
   int len = StringLen(src);
   for(int i = p; i < len; i++)
   {
      ushort c = StringGetCharacter(src, i);
      if(c == '\\' && i + 1 < len) { out += ShortToString(StringGetCharacter(src, i + 1)); i++; continue; }
      if(c == '"') break;
      out += ShortToString(c);
   }
   return out;
}

long JsonNum(const string &src, const string pat, int from = 0)
{
   int p = StringFind(src, pat, from);
   if(p < 0) return 0;
   p += StringLen(pat);
   int e = p, len = StringLen(src);
   while(e < len)
   {
      ushort c = StringGetCharacter(src, e);
      if((c >= '0' && c <= '9') || c == '-') e++; else break;
   }
   return StringToInteger(StringSubstr(src, p, e - p));
}

bool TgRaw(const string method, const string contentType, char &data[], string &response)
{
   char result[];
   string resHeaders;
   ResetLastError();
   int code = WebRequest("POST", "https://api.telegram.org/bot" + TgToken + "/" + method,
                         "Content-Type: " + contentType + "\r\n", 15000, data, result, resHeaders);
   if(code == -1)
   {
      Print("WebRequest error ", GetLastError(), ". Add https://api.telegram.org in Tools > Options > Expert Advisors.");
      return false;
   }
   response = CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8);
   if(code != 200 && StringFind(response, "not modified") < 0)
      Print("Telegram ", method, " HTTP ", code, ": ", response);
   return code == 200;
}

bool TgPost(const string method, const string json, string &response)
{
   char data[];
   int n = StringToCharArray(json, data, 0, WHOLE_ARRAY, CP_UTF8);
   if(n > 0) ArrayResize(data, n - 1);
   return TgRaw(method, "application/json", data, response);
}

void TgSend(long chatId, const string text, const string keyboard)
{
   if(TgToken == "" || chatId == 0 || IsTester()) return;
   string body = "{\"chat_id\":" + IntegerToString(chatId) + ",\"text\":\"" + JsonEscape(text) + "\"";
   if(keyboard != "") body += ",\"reply_markup\":" + keyboard;
   body += "}";
   string resp;
   TgPost("sendMessage", body, resp);
}

void TgEdit(long chatId, long msgId, const string text, const string keyboard)
{
   string body = "{\"chat_id\":" + IntegerToString(chatId) + ",\"message_id\":" + IntegerToString(msgId)
               + ",\"text\":\"" + JsonEscape(text) + "\"";
   if(keyboard != "") body += ",\"reply_markup\":" + keyboard;
   body += "}";
   string resp;
   TgPost("editMessageText", body, resp);
}

void SendDashboardDoc(long chatId)
{
   string b = "RR13b" + IntegerToString(GetTickCount());
   string body =
      "--" + b + "\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n" + IntegerToString(chatId) + "\r\n"
    + "--" + b + "\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\nDashboard snapshot "
    + TimeToString(TimeCurrent(), TIME_DATE | TIME_MINUTES) + ". Tap the file to open it.\r\n"
    + "--" + b + "\r\nContent-Disposition: form-data; name=\"document\"; filename=\"" + DashFileName() + "\"\r\n"
    + "Content-Type: text/html\r\n\r\n" + BuildHtml() + "\r\n--" + b + "--\r\n";
   char data[];
   int n = StringToCharArray(body, data, 0, WHOLE_ARRAY, CP_UTF8);
   if(n > 0) ArrayResize(data, n - 1);
   string resp;
   TgRaw("sendDocument", "multipart/form-data; boundary=" + b, data, resp);
}

//=== Telegram menus =================================================
string Btn(const string text, const string cb)  { return "{\"text\":\"" + text + "\",\"callback_data\":\"" + cb + "\"}"; }
string UrlBtn(const string text, const string u) { return "{\"text\":\"" + text + "\",\"url\":\"" + JsonEscape(u) + "\"}"; }
string Tick(bool on) { return on ? "\\u2705 " : "\\u2b1c "; }
string BackRow()     { return "[" + Btn("\\u2b05\\ufe0f Back", "m:main") + "]"; }

string MenuKeyboard(const string m)
{
   string rows;
   if(m == "strat")
   {
      rows = "";
      for(int k = 0; k < NMAIN; k++) rows += "[" + Btn(Tick(S_strat[k]) + g_name[k], "t:" + g_code[k]) + "],";
      rows += "[" + Btn(Tick(S_smcLimit) + "SMC limit entry", "t:smclim") + "],";
      rows += "[" + Btn(Tick(S_aiGate) + "AI gate (learned model)", "t:ai") + "],";
      rows += BackRow();
   }
   else if(m == "filt")
   {
      rows = "[" + Btn(Tick(S_sess) + "Session filter", "t:sess") + "],"
           + "[" + Btn(Tick(S_lon) + "London", "t:lon") + "," + Btn(Tick(S_ny) + "New York", "t:ny") + "],"
           + "[" + Btn(Tick(S_news) + "News filter", "t:news") + "]," + BackRow();
   }
   else if(m == "mgmt")
   {
      rows = "[" + Btn(Tick(S_be) + "Breakeven", "t:be") + "," + Btn(Tick(S_trail) + "Trailing stop", "t:trail") + "]," + BackRow();
   }
   else if(m == "risk")
   {
      rows = "[" + Btn(Tick(MathAbs(S_risk - 0.5) < 0.01) + "0.5%", "r:0.5") + ","
           + Btn(Tick(MathAbs(S_risk - 1.0) < 0.01) + "1%", "r:1") + ","
           + Btn(Tick(MathAbs(S_risk - 2.0) < 0.01) + "2%", "r:2") + "]," + BackRow();
   }
   else if(m == "scalp")
   {
      rows = "[" + Btn(Tick(S_strat[4]) + "Scalper " + (S_strat[4] ? "ON" : "OFF"), "t:scalp") + "],"
           + "[" + Btn(Tick(S_scalpTF == PERIOD_M1) + "M1", "sf:1") + "," + Btn(Tick(S_scalpTF == PERIOD_M5) + "M5", "sf:5") + ","
           + Btn(Tick(S_scalpTF == PERIOD_M15) + "M15", "sf:15") + "],"
           + "[" + Btn(Tick(MathAbs(S_scalpTarget - 5) < 0.01) + "+5%", "sg:5") + "," + Btn(Tick(MathAbs(S_scalpTarget - 10) < 0.01) + "+10%", "sg:10") + ","
           + Btn(Tick(MathAbs(S_scalpTarget - 20) < 0.01) + "+20%", "sg:20") + "],"
           + "[" + Btn(Tick(S_scalpPeriod == 0) + "Daily", "sp:0") + "," + Btn(Tick(S_scalpPeriod == 1) + "Weekly", "sp:1") + ","
           + Btn(Tick(S_scalpPeriod == 2) + "Monthly", "sp:2") + "],"
           + "[" + Btn(Tick(MathAbs(S_scalpRisk - 0.25) < 0.01) + "0.25%", "sr:0.25") + "," + Btn(Tick(MathAbs(S_scalpRisk - 0.5) < 0.01) + "0.5%", "sr:0.5") + ","
           + Btn(Tick(MathAbs(S_scalpRisk - 1.0) < 0.01) + "1%", "sr:1") + "],"
           + "[" + Btn("\\ud83d\\udd04 Refresh", "m:scalp") + "]," + BackRow();
   }
   else if(m == "stats")
   {
      rows = "[" + Btn("\\ud83d\\udd04 Refresh", "m:stats") + "," + Btn("\\ud83c\\udf10 Dashboard", "dash") + "]," + BackRow();
   }
   else   // main
   {
      rows = "[" + Btn("\\u25b6\\ufe0f Start", "start") + "," + Btn("\\u23f8\\ufe0f Stop", "stop") + "],"
           + "[" + Btn("\\u274c Exit all", "exit") + "," + Btn("\\ud83d\\udd04 Refresh", "m:main") + "],"
           + "[" + Btn("\\u26a1 Scalper", "m:scalp") + "],"
           + "[" + Btn("\\ud83e\\udde0 Strategies", "m:strat") + "," + Btn("\\ud83d\\udd52 Sessions & news", "m:filt") + "],"
           + "[" + Btn("\\ud83d\\udee1\\ufe0f Trade mgmt", "m:mgmt") + "," + Btn("\\ud83d\\udcb0 Risk", "m:risk") + "],"
           + "[" + Btn("\\ud83d\\udcca Stats", "m:stats") + "," + Btn("\\ud83c\\udf10 Dashboard", "dash") + "]";
      if(DashboardURL != "") rows += ",[" + UrlBtn("\\ud83d\\udd17 Open live dashboard", DashboardURL) + "]";
   }
   return "{\"inline_keyboard\":[" + rows + "]}";
}

string MenuText(const string m)
{
   if(m == "strat")
      return "STRATEGIES (tap to toggle)\nSeveral can be on. If more than one fires on the same bar, priority is: SMC > London Breakout > Trend Pullback > EMA Cross.\n\n"
           + "SMC: break of structure, then entry on the order-block retest (market). With SMC limit entry on, it rests a limit order at the block instead.\n"
           + "London Breakout: trades the break of the Asian range at London open.\n"
           + "Trend Pullback: buys dips in an EMA200 uptrend (RSI), sells rallies in a downtrend.\n"
           + "EMA Cross: fast/slow EMA crossover.\n\nAI gate: when on, a trade is only taken if the model trained by rr13_learn.py (history across all timeframes) approves that direction. It blocks everything if the model is missing, stale or found no edge.";
   if(m == "filt")
   {
      MqlDateTime g;
      TimeToStruct(GMTNow(), g);
      string next = "";
      datetime now = TimeTradeServer();
      for(int i = 0; i < ArraySize(g_news); i++)
         if(g_news[i].t >= now) { next = "\nNext event: " + TimeToString(g_news[i].t, TIME_MINUTES) + " " + g_news[i].cur + " " + g_news[i].name; break; }
      return StringFormat("SESSIONS & NEWS (tap to toggle)\nGMT now: %02d:%02d | In session: %s\nLondon %02d-%02d GMT, New York %02d-%02d GMT\nNews filter pauses new trades %d min before to %d min after high-impact events.%s",
                          g.hour, g.min, InSession() ? "YES" : "NO", LondonStartGMT, LondonEndGMT, NYStartGMT, NYEndGMT,
                          NewsBeforeMin, NewsAfterMin, next);
   }
   if(m == "mgmt")
      return StringFormat("TRADE MANAGEMENT (tap to toggle)\nBreakeven: SL moves to entry at %.1fR profit.\nTrailing: starts at %.1fR and follows %.1fR behind price.\nTake profit always stays at %.1fR.",
                          BE_TriggerR, TrailStartR, TrailDistanceR, RewardRatio);
   if(m == "risk")
      return StringFormat("RISK PER TRADE\nCurrently %.1f%% of balance (%.2f %s per trade).\nDaily loss limit: %.1f%% | Max trades/day: %d",
                          S_risk, AccountInfoDouble(ACCOUNT_BALANCE) * S_risk / 100.0, AccountInfoString(ACCOUNT_CURRENCY),
                          DailyLossPercent, MaxTradesPerDay);
   if(m == "scalp")
   {
      double plm;
      double pct = ScalpProgress(plm);
      double pl; int n, ns;
      GetTodayStats(pl, n, ns);
      string why = ScalpBlockReason();
      return StringFormat("SCALPER %s (trend: %s EMA%d)\nStatus: %s\nTarget: +%.0f%% %s | Progress: %+.2f%% (%.2f %s)\nScalps today: %d/%d | Open: %d/%d | Risk per scalp: %.2f%%\n\nRows: on/off, timeframe, profit target, target period, risk per scalp.\nLogic: trades only with the %s trend; enters when price pulls back to EMA%d and closes back past EMA%d. TP = %.1fx SL. New scalps pause once the target is hit.",
                          TFName(S_scalpTF), TFName(ScalpTrendTF), ScalpTrendEMA, why == "" ? "Active" : why,
                          S_scalpTarget, PeriodName(S_scalpPeriod), pct, plm, AccountInfoString(ACCOUNT_CURRENCY),
                          ns, ScalpMaxTradesDay, OpenScalps(), ScalpMaxOpen, S_scalpRisk,
                          TFName(ScalpTrendTF), ScalpSlowEMA, ScalpFastEMA, ScalpRR);
   }
   if(m == "stats") return StatsText();
   return StatusText();
}

void ShowMenu(long chatId, long msgId, const string m, const string note)
{
   if(TgToken == "" || chatId == 0 || IsTester()) return;
   string text = (note != "" ? note + "\n\n" : "") + MenuText(m);
   if(msgId > 0) TgEdit(chatId, msgId, text, MenuKeyboard(m));
   else          TgSend(chatId, text, MenuKeyboard(m));
}

void HandleCommand(long chatId, long msgId, const string cmd)
{
   string menu = "main", note = "";

   if(cmd == "start")      { SetTrading(true);  note = "Trading STARTED."; }
   else if(cmd == "stop")  { SetTrading(false); note = "Trading STOPPED. Open trades keep their SL/TP."; }
   else if(cmd == "exit")  { SetTrading(false); note = StringFormat("EXIT: closed %d trade(s), trading stopped.", CloseAll()); }
   else if(cmd == "dash")  { SendDashboardDoc(chatId); return; }
   else if(StringFind(cmd, "m:") == 0) menu = StringSubstr(cmd, 2);
   else if(StringFind(cmd, "r:") == 0)
   {
      S_risk = StringToDouble(StringSubstr(cmd, 2));
      if(!IsTester()) GlobalVariableSet(GVKey("risk"), S_risk);
      menu = "risk";
   }
   else if(StringFind(cmd, "sf:") == 0)
   {
      int mins = (int)StringToInteger(StringSubstr(cmd, 3));
      if(mins == 1 || mins == 5 || mins == 15)
      {
         S_scalpTF = (mins == 1) ? PERIOD_M1 : (mins == 5 ? PERIOD_M5 : PERIOD_M15);
         SaveD("stf", (double)S_scalpTF);
         if(!ScalpHandles()) note = "Could not load scalper indicators.";
      }
      menu = "scalp";
   }
   else if(StringFind(cmd, "sg:") == 0) { S_scalpTarget = StringToDouble(StringSubstr(cmd, 3)); SaveD("stgt", S_scalpTarget); g_scalpNotified = 0; menu = "scalp"; }
   else if(StringFind(cmd, "sp:") == 0) { S_scalpPeriod = (int)StringToInteger(StringSubstr(cmd, 3)); SaveD("sper", S_scalpPeriod); g_scalpNotified = 0; menu = "scalp"; }
   else if(StringFind(cmd, "sr:") == 0) { S_scalpRisk = StringToDouble(StringSubstr(cmd, 3)); SaveD("srisk", S_scalpRisk); menu = "scalp"; }
   else if(StringFind(cmd, "t:") == 0)
   {
      string k = StringSubstr(cmd, 2);
      menu = "main";
      for(int i = 0; i < NSTRAT; i++)
         if(i == 0 && k == g_code[i]) { S_strat[i] = true; SaveB(g_code[i], true); menu = "strat"; }
      if(k == "scalp") menu = "scalp";
      if(k == "ai") { S_aiGate = true; SaveB("ai", true); menu = "strat"; }
      if(k == "smclim") { S_smcLimit = true; SaveB("smclim", true); menu = "strat"; }
      if(k == "sess")  { S_sess  = !S_sess;  SaveB("sess",  S_sess);  menu = "filt"; }
      if(k == "lon")   { S_lon   = !S_lon;   SaveB("lon",   S_lon);   menu = "filt"; }
      if(k == "ny")    { S_ny    = !S_ny;    SaveB("ny",    S_ny);    menu = "filt"; }
      if(k == "news")  { S_news  = !S_news;  SaveB("news",  S_news);  menu = "filt"; g_newsUpdated = 0; UpdateNews(); }
      if(k == "be")    { S_be    = !S_be;    SaveB("be",    S_be);    menu = "mgmt"; }
      if(k == "trail") { S_trail = !S_trail; SaveB("trail", S_trail); menu = "mgmt"; }
   }
   ShowMenu(chatId, msgId, menu, note);
   if(UseDashboard) WriteDashboard();
}

void PollTelegram()
{
   string body = "{\"offset\":" + IntegerToString(g_primed ? g_offset : -1)
               + ",\"timeout\":0,\"allowed_updates\":[\"message\",\"callback_query\"]}";
   string resp;
   if(!TgPost("getUpdates", body, resp)) return;

   string pat = "\"update_id\":";
   int p = StringFind(resp, pat);
   while(p >= 0)
   {
      int next = StringFind(resp, pat, p + 1);
      string seg = (next < 0) ? StringSubstr(resp, p) : StringSubstr(resp, p, next - p);
      long uid = JsonNum(seg, pat);
      if(uid >= g_offset) g_offset = uid + 1;
      if(g_primed) HandleUpdate(seg);
      p = next;
   }
   g_primed = true;   // first poll only skips old messages
}

void HandleUpdate(const string &seg)
{
   long chatId = JsonNum(seg, "\"chat\":{\"id\":");
   if(chatId == 0) return;
   if(TgChatID == 0)
   {
      Print("Your Telegram chat ID is ", chatId, " - put it in the TgChatID input.");
      TgSend(chatId, "Your chat ID is " + IntegerToString(chatId) + ". Paste it into the EA's TgChatID input.", "");
      return;
   }
   if(chatId != TgChatID) return;

   int cq = StringFind(seg, "\"callback_query\":");
   if(cq >= 0)
   {
      string ack;
      TgPost("answerCallbackQuery", "{\"callback_query_id\":\"" + JsonEscape(JsonStr(seg, "id", cq)) + "\"}", ack);
      HandleCommand(chatId, JsonNum(seg, "\"message_id\":", cq), JsonStr(seg, "data", cq));
   }
   else ShowMenu(chatId, 0, "main", "");   // any typed message opens the control panel
}
//+------------------------------------------------------------------+
