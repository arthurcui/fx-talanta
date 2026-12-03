#property strict
#property version "1.00"
#include "Kernel.mqh"
#include "NativePort.mqh"
#include "Reconcile.mqh"
#include "Drain.mqh"
#include "ProtectiveDispatch.mqh"
#include "../connected/HighResolutionClock.mqh"
#include "../safety/ClockLimit.mqh"
input bool EnableDisabledGateway=false;
input bool EnableBoundedExecution=false;
input string ActivationFile="",ActivationHash="";
DemoActivationPermit activation_permit;
input bool BootstrapNewJournal=false;
input string RetainedJournalTip="";
input string Endpoint="";
input string Scope="",Client="",Release="",Policy="";
input long ExpectedLogin=0;
input string ExpectedServer="";
input string KeyFile="disabled-gateway.key";
input string JournalFile="disabled-gateway.journal";
input int DurationSeconds=180;
DemoKernel kernel;
DemoNativePort native_port;
DemoAcceptanceBudget native_budget;
input string BudgetPlanHash="",RetainedBudgetTip="";
input long BudgetStartsMs=0,BudgetExpiresMs=0,BudgetReferenceEquityCents=0;
input int BudgetPerEntryBps=25,BudgetTotalBps=50;
input string BudgetCurrency="CAD",BudgetEquityEvidence="";
DemoNativeHistory history;
DemoReconciler reconciler;
input string RetainedExecutionTip="",RetainedOutcomeTip="",RetainedBrokerStateTip="";
input string Broker="",EURUSDSymbol="EURUSD",USDJPYSymbol="USDJPY";
input bool QualifiedQuoteMapping=false,QualifiedSessionOpen=false;
input long QuoteOffsetMs=0,OperatingEvidenceUntilMs=0;
// Multi-day hold (activation manifest v2): 0 keeps the original campaign-end close.
input long ManagementUntilMs=0;
bool reconciling=false,host_fault=false;
void Hold(string reason){if(!host_fault)Print("DEMO_HOLD_NO_SHUTDOWN:",reason);host_fault=true;}
DemoProtectionStore protection;
input string RetainedProtectionTip="";
input long QualifiedRepairDelayMs=0,QualifiedExitDelayMs=0;
string native_incarnation="";
ShHighResolutionClock bounded_clock;
string dg_secret;
ulong started=0,due=0,synced=0,dg_counter=0;
int backoff=250;
bool Identity()
{
   return (FX_DEMO_SUBMISSION_AUTHORIZED ? EnableBoundedExecution : !TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)) &&
      AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO &&
      AccountInfoInteger(ACCOUNT_LOGIN)==ExpectedLogin && AccountInfoString(ACCOUNT_SERVER)==ExpectedServer;
}
void Stop(){ EventKillTimer(); kernel.Close(); protection.Close(); native_budget.Close(); bounded_clock.Reset(); dg_secret=""; ExpertRemove(); }
int OnInit()
{
   EventKillTimer(); kernel.Close(); protection.Close(); native_budget.Close(); bounded_clock.Reset(); dg_secret="";
   started=GetTickCount64(); due=0; synced=0; dg_counter=0; backoff=250;
   if(!EnableDisabledGateway || MQLInfoInteger(MQL_TESTER) || !Identity() || ExpectedLogin<=0 ||
      DurationSeconds<1 || DurationSeconds>300 || StringFind(Endpoint,"https://")!=0 ||
      StringSubstr(Endpoint,StringLen(Endpoint)-10)!="/v1/shadow" ||
      StringFind(Endpoint,"?")>=0 || StringFind(Endpoint,"#")>=0 || StringFind(Endpoint,"@")>=0 ||
      (BootstrapNewJournal && (PositionsTotal()!=0 || OrdersTotal()!=0))) return INIT_FAILED;
   if(FX_DEMO_SUBMISSION_AUTHORIZED)
   {
      if(!EnableBoundedExecution || !QualifiedQuoteMapping || !QualifiedSessionOpen ||
         QualifiedRepairDelayMs<=0 || QualifiedExitDelayMs<=QualifiedRepairDelayMs || QualifiedExitDelayMs>60000)return INIT_FAILED;
      int permit_file=FileOpen(ActivationFile,FILE_READ|FILE_TXT|FILE_ANSI,0,CP_UTF8);
      if(permit_file==INVALID_HANDLE)return INIT_FAILED;
      string text=FileReadString(permit_file);bool complete=FileIsEnding(permit_file);FileClose(permit_file);
      if(!complete || !activation_permit.Load(text,ActivationHash,Scope,Release,Policy,BudgetPlanHash,
          BudgetStartsMs,BudgetExpiresMs,QuoteOffsetMs,OperatingEvidenceUntilMs,ManagementUntilMs))return INIT_FAILED;
      native_port.BindActivation(GetPointer(activation_permit));
   }
   int h=FileOpen(KeyFile,FILE_READ|FILE_TXT|FILE_ANSI,0,CP_UTF8);
   if(h==INVALID_HANDLE) return INIT_FAILED;
   dg_secret=FileReadString(h); bool end=FileIsEnding(h); FileClose(h);
   if(!end || StringLen(dg_secret)<32 || StringLen(dg_secret)>64) return INIT_FAILED;
   for(int i=0;i<StringLen(dg_secret);i++) if(StringGetCharacter(dg_secret,i)<33 || StringGetCharacter(dg_secret,i)>126) return INIT_FAILED;
   if(!kernel.Open(JournalFile,Scope,Client,Release,Policy,dg_secret,BootstrapNewJournal,RetainedJournalTip,RetainedExecutionTip,RetainedOutcomeTip,RetainedBrokerStateTip)) return INIT_FAILED;
   native_incarnation=FxHash(Client+IntegerToString((long)GetMicrosecondCount())+IntegerToString((long)GetTickCount64()));
   if(!protection.Open(JournalFile+".protection",Scope,BootstrapNewJournal,RetainedProtectionTip)) { kernel.Close(); return INIT_FAILED; }
   if(!native_budget.Open(JournalFile+".budget",Scope,Release,Policy,BudgetPlanHash,
      BudgetStartsMs,BudgetExpiresMs,BudgetReferenceEquityCents,BudgetPerEntryBps,BudgetTotalBps,
      BudgetCurrency,BudgetEquityEvidence,BootstrapNewJournal,RetainedBudgetTip))
   {kernel.Close();protection.Close();return INIT_FAILED;}
   native_port.BindBudget(GetPointer(native_budget),started+(ulong)DurationSeconds*1000);
   native_port.BindProtection(GetPointer(protection),native_incarnation,QualifiedRepairDelayMs,QualifiedExitDelayMs);
   native_port.Bind(Broker,ExpectedServer,IntegerToString(ExpectedLogin),Release,Policy,EURUSDSymbol,USDJPYSymbol,kernel.State(),GetPointer(bounded_clock));
   if(!EventSetMillisecondTimer(250)){ kernel.Close();protection.Close();native_budget.Close();return INIT_FAILED; }
   return INIT_SUCCEEDED;
}
bool EntryDeadline()
{
   long now=0;int error=0;
   bool elapsed=GetTickCount64()-started>=(ulong)DurationSeconds*1000;
   bool utc=bounded_clock.NowUs((long)GetMicrosecondCount(),now,error);
   if(elapsed || (utc && now+error>=BudgetExpiresMs))
      if(!native_budget.Drain()){Hold("BUDGET_DRAIN_PERSISTENCE");return false;}
   return true;
}
void OnTimer()
{
   if(host_fault)return;
   if(!protection.Healthy() || !native_budget.Healthy() || !Identity()){Hold("IDENTITY_OR_STORAGE");return;}
   if(!EntryDeadline())return;
   long observed=0;int observed_error=0;
   bool clock_ok=bounded_clock.NowUs((long)GetMicrosecondCount(),observed,observed_error);
   native_port.Observe(observed,observed_error,QuoteOffsetMs,clock_ok && QualifiedQuoteMapping,QualifiedSessionOpen,false,false,OperatingEvidenceUntilMs);
   // Finish one pinned scan before beginning another. Partial scans never reset
   // already-settled protection deadlines or authorize a mutation.
   bool completed=false,full_scan=false;
   if(reconciling) { string verdict=reconciler.Step(kernel.State(),history); if(verdict!="INCOMPLETE"){ reconciling=false;completed=true;full_scan=verdict=="RECONCILED"; } }
   else if(history.Begin(IntegerToString(ExpectedLogin),ExpectedServer,0,TimeTradeServer())) { reconciler.Begin(); reconciling=true; }
   FxGateway *gateway=kernel.State();
   long hold_until=FX_DEMO_SUBMISSION_AUTHORIZED ? activation_permit.ManagementUntil() : 0;
   bool holding=hold_until>0;
   bool exit_due=DemoCampaignExitDue(native_budget.Draining(),hold_until,clock_ok,observed,observed_error);
   for(int i=0;i<gateway.Count();i++)
   {
      FxEntry entry=gateway.At(i);
      bool positive=completed && history.Valid() && reconciler.Confirmed(i);
      if(positive && clock_ok && !kernel.PublishState(entry,observed,observed_error,reconciler.Proof(i),true)) { Hold("STATE_REPORT_PERSISTENCE");return; }
      if(entry.work.action!="ENTER")continue;
      // A native closure witness does not replace the separate backend audit.
      if(positive && clock_ok && entry.state=="CLOSED" && entry.filled>0)
         native_budget.ConfirmClosed(entry,observed,reconciler.Proof(i),true,PositionsTotal()==0 && OrdersTotal()==0);
      SProtection saved;
      if(!protection.Read(entry.work.id,saved))continue;
      if(reconciling && (saved.phase=="PROTECTED" || saved.phase=="CLOSED"))continue;
      if(holding && saved.boot!=native_incarnation)
      {
         // Restart while holding: no protection step until a positive scan re-binds it.
         string resumed=DemoResume(gateway,i,protection,(long)GetTickCount64(),native_incarnation,positive,true);
         if(resumed=="RESUMED") Print("DEMO_HOLD_RESUMED:",entry.work.id);
         else if(resumed=="RESUME_REFUSED") {Hold("RESUME_REFUSED");return;}
         else continue;
         if(!protection.Read(entry.work.id,saved))continue;
      }
      bool attempted=false;
      string action=DemoProtect(gateway,i,protection,native_port,(long)GetTickCount64(),native_incarnation,
         (bool)TerminalInfoInteger(TERMINAL_CONNECTED),positive,attempted,exit_due);
      if(action=="PROTECTION_JOURNAL_UNAVAILABLE") {Hold("PROTECTION_PERSISTENCE");return;}
      if(attempted){ history.Invalidate();reconciler.Invalidate();reconciling=false; }
   }
   if(native_budget.Draining() && DemoDrainComplete(gateway,reconciler,full_scan && history.Valid(),
      (bool)TerminalInfoInteger(TERMINAL_CONNECTED),PositionsTotal()==0 && OrdersTotal()==0,
      protection.Unresolved(),kernel.Pending()!="",kernel.ClosureReportsAcknowledged()))
   { Print("DEMO_DRAIN_COMPLETE_FLAT");Stop();return; }
   if(GetTickCount64()<due) return;
   if(!TerminalInfoInteger(TERMINAL_CONNECTED)){ due=GetTickCount64()+1000; return; }
   long sent=(long)GetMicrosecondCount(),utc=0; int error=0;
   bool bounded=bounded_clock.NowUs(sent,utc,error);
   bool sync=!bounded || GetTickCount64()-synced>=1000;
   if(!bounded) utc=(long)TimeGMT()*1000;
   string pending=kernel.Pending();
   string op=sync ? "PULL" : (pending!="" ? "REPORT" : "PULL");
   string payload=sync ? "disabled-sync/1" : pending;
   if(sync && FX_DEMO_SUBMISSION_AUTHORIZED)
      payload="bounded-sync/1\t"+ActivationHash+"\t"+((bounded && native_port.Enabled()) ? "1" : "0");
   string nonce=FxHash(Client+IntegerToString(utc)+IntegerToString(sent)+IntegerToString((long)GetTickCount64())+IntegerToString((long)++dg_counter));
   string request=ShEncode(dg_secret,"C2S",Scope,Client,nonce,utc,op,payload);
   char data[],result[]; string headers;
   int bytes=StringToCharArray(request,data,0,WHOLE_ARRAY,CP_UTF8)-1; ArrayResize(data,bytes);
   string connection=FX_DEMO_SUBMISSION_AUTHORIZED ? "keep-alive" : "close";
   int status=WebRequest("POST",Endpoint,"Content-Type: application/octet-stream\r\nConnection: "+connection+"\r\n",1500,data,result,headers);
   long received=(long)GetMicrosecondCount(),rtt=received-sent,now=0; int uncertainty=0;
   if(host_fault)return;
   if(!protection.Healthy() || !native_budget.Healthy() || !Identity()){Hold("IDENTITY_OR_STORAGE");return;}
   bool current=bounded;
   if(sync) now=bounded ? utc+rtt/1000 : (long)TimeGMT()*1000;
   else current=bounded_clock.NowUs(received,now,uncertainty);
   string response_op,response;
   bool ok=status==200 && ArraySize(result)<=32768 && rtt>=0 && rtt<=2000000 &&
      (sync || current) && ShDecode(CharArrayToString(result,0,ArraySize(result),CP_UTF8),dg_secret,"S2C",Scope,Client,nonce,now,response_op,response);
   if(ok && sync)
   {
      string f[];
      ok=response_op=="WORK" && StringSplit(response,'\t',f)==3 && f[0]=="disabled-clock/1" &&
         FxInteger(f[1]) && FxInteger(f[2]) && StringToInteger(f[2])<=FX_MAX_CLOCK_ERROR_MS &&
         bounded_clock.SyncUs(StringToInteger(f[1]),(int)StringToInteger(f[2]),sent,received);
      if(ok) synced=GetTickCount64();
   }
   // SyncUs must consume its send/receive interval before another NowUs call
   // advances the clock's monotonic watermark. No mutation precedes this guard.
   if(!EntryDeadline())return;
   if(!sync && ok && pending!="") ok=response_op=="ACK" && kernel.Ack(response);
   else if(!sync && ok && response_op=="WORK")
   {
      ok=bounded_clock.NowUs((long)GetMicrosecondCount(),now,uncertainty);
      if(ok) { native_port.Observe(now,uncertainty,QuoteOffsetMs,QualifiedQuoteMapping,QualifiedSessionOpen,false,false,OperatingEvidenceUntilMs); ok=kernel.Receive(response,now,uncertainty,native_port); }
   }
   else if(!sync && ok) ok=response_op=="EMPTY" && response=="";
   backoff=ok ? 250 : (int)MathMin(backoff*2,5000); due=GetTickCount64()+backoff;
   if(!ok) PrintFormat("DEMO_EXCHANGE_REFUSED:status=%d;sync=%d;rtt_us=%I64d;clock=%s;sync_bound_ms=%d",
      status,(int)sync,rtt,bounded_clock.Reason(),bounded_clock.LastSyncBoundMs());
}
void OnDeinit(const int reason){ EventKillTimer(); kernel.Close(); protection.Close(); native_budget.Close(); bounded_clock.Reset(); dg_secret=""; }

void OnTradeTransaction(const MqlTradeTransaction &transaction,const MqlTradeRequest &request,const MqlTradeResult &result)
{ history.Invalidate(); reconciler.Invalidate(); reconciling=false; }
