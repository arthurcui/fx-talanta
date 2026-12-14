#property strict
#property tester_file "demo-cases.tsv"
#property tester_file "demo-binding.tsv"
#include "../../../mql5/demo/Kernel.mqh"
#include "../../../mql5/demo/NativePort.mqh"
#include "../../../mql5/demo/Reconcile.mqh"
#include "../../../mql5/demo/Drain.mqh"
#include "../../../mql5/demo/ProtectiveDispatch.mqh"
int checks=INVALID_HANDLE;
void Check(string name,bool ok){ FileWriteString(checks,name+"\t"+(ok ? "1" : "0")+"\r\n"); }
class FixturePort : public DemoPort
{
public:
   int sends,contexts;uint code;long expected_version;double current_stop,current_target,last_tp; bool enabled,stale,uncertain,own;
   FixturePort(){ sends=0;contexts=0;code=TRADE_RETCODE_DONE;expected_version=3;current_stop=1.098;current_target=0;last_tp=-1;enabled=true; stale=false; uncertain=false; own=true; }
   virtual bool Enabled(){ return MQLInfoInteger(MQL_TESTER) && enabled; }
   virtual bool Context(const FxWork &w,FxContext &c)
   {
      if(!MQLInfoInteger(MQL_TESTER)) return false;
      contexts++; ZeroMemory(c); c.broker=w.broker;c.server=w.server;c.login=w.login;c.currency=w.currency;c.release=w.release;c.policy=w.policy;c.symbol=w.broker_symbol;
      c.now_ms=1767614400020+(stale && contexts>1 ? 2000 : 0);c.tick_ms=1767614399500;c.clock_error_ms=10;
      c.connected=true;c.session_open=true;c.bid=1.1;c.ask=1.1002;c.tick_size=0.00001;c.min_stop=0.0001;
      c.min_lot=1000000;c.max_lot=10000000000;c.lot_step=1000000;
      c.owned=own;c.position_side="BUY";c.position_version=expected_version;c.position_volume=9000000;c.accepted_stop=current_stop;c.accepted_target=current_target;
      if(w.action!="ENTER"){ c.position=w.position;c.order=w.order; }
      return true;
   }
   virtual bool RefreshRisk(const FxWork &w,string &k[],string &v[]){ return MQLInfoInteger(MQL_TESTER)!=0; }
   virtual string Prepare(const FxWork &w,const FxContext &c,long lots,MqlTradeRequest &r){ r.volume=(double)lots/1e8; return "OK"; }
   virtual bool Immediate(const FxWork &w,string risk,const FxContext &c){ return MQLInfoInteger(MQL_TESTER)!=0; }
   virtual bool BeforeMutation(const FxWork &w){ return MQLInfoInteger(MQL_TESTER)!=0; }
   virtual bool Send(MqlTradeRequest &r,MqlTradeResult &s)
   { if(!Enabled()) return false; sends++; last_tp=r.tp; s.order=500;s.retcode=code;return !uncertain; }
};
class LifecyclePort : public FixturePort
{
public:
   DemoProtectionStore *protection;string boot,armed;bool refuse_final;
   LifecyclePort(){protection=NULL;refuse_final=false;}
   virtual bool Context(const FxWork &w,FxContext &c)
   {if(!FixturePort::Context(w,c))return false;c.unknown_exposure=protection.Unresolved(armed);return true;}
   virtual bool BeforeMutation(const FxWork &w)
   {bool ok=protection.Begin(w.id,100,boot,100,200);if(ok)armed=w.id;return ok;}
   virtual bool Immediate(const FxWork &w,string risk,const FxContext &c){return !refuse_final;}
   virtual bool NoMutation(const FxWork &w){armed="";return protection.NoCall(w.id);}
};
class RepricePort : public FixturePort
{
public:
   double shift;
   RepricePort(){shift=0.00001;}
   virtual bool Context(const FxWork &w,FxContext &c)
   {if(!FixturePort::Context(w,c))return false;c.bid+=shift;c.ask+=shift;return true;}
};
string ChangedRiskField(string risk,string name,string value)
{
   string f[],k[];StringSplit(risk,'\t',f);StringSplit(SHADOW_FIELDS,'\t',k);
   for(int i=0;i<ArraySize(k);i++)if(k[i]==name)f[9+i]=value;
   string result=f[0];for(int i=1;i<ArraySize(f);i++)result+="\t"+f[i];return result;
}
class FixtureHistory : public DemoHistorySource
{
public:
   string comment; bool valid,final_order,contaminated; long volume,pending;
   FixtureHistory(){ valid=true;final_order=false;contaminated=false;volume=4000000;pending=5000000; }
   virtual bool Valid(){ return MQLInfoInteger(MQL_TESTER) && valid; }
   virtual int OrderCount(){ return 40; }
   virtual int DealCount(){ return 1; }
   virtual bool Order(int i,DemoOrder &r)
   { ZeroMemory(r);r.ticket=i==39 ? 500 : 1000+i;r.magic=(long)FX_MAGIC;r.symbol="EURUSD";r.comment=comment;r.final_order=final_order;r.pending=pending;return true; }
   virtual bool Deal(int i,DemoDeal &r)
   { ZeroMemory(r);r.order=500;r.identifier=700;r.magic=contaminated ? 0 : (long)FX_MAGIC;r.volume=volume;r.entry=DEAL_ENTRY_IN;r.comment=comment;return true; }
   virtual bool Position(ulong id,DemoPosition &r){ r.ticket=700;r.volume=volume;r.stop=1.098;return true; }
};
class ClosedHistory : public FixtureHistory
{
public:
   ClosedHistory(){volume=9000000;pending=0;final_order=true;}
   virtual int DealCount(){return 2;}
   virtual bool Deal(int i,DemoDeal &r)
   {FixtureHistory::Deal(i,r);r.ticket=100+i;r.order=i==0 ? 500 : 600;r.entry=i==0 ? DEAL_ENTRY_IN : DEAL_ENTRY_OUT;return true;}
   virtual bool Position(ulong id,DemoPosition &r){ZeroMemory(r);return true;}
};
class ManagementPort : public FixturePort
{
public:
   virtual bool Send(MqlTradeRequest &r,MqlTradeResult &s)
   {bool ok=FixturePort::Send(r,s);if(sends>1)s.order=600;return ok;}
};
class ManagementHistory : public DemoHistorySource
{
public:
   string root_comment,child_comment,action;bool positive;double broker_target;
   ManagementHistory(){positive=true;broker_target=0;}
   virtual bool Valid(){return MQLInfoInteger(MQL_TESTER) && positive;}
   virtual int OrderCount(){return 2;}
   virtual int DealCount(){return action=="CLOSE" ? 2 : 0;}
   virtual bool Order(int i,DemoOrder &r)
   {ZeroMemory(r);r.ticket=i==0 ? 500 : 600;r.magic=(long)FX_MAGIC;r.symbol="EURUSD";r.comment=i==0 ? root_comment : child_comment;r.final_order=true;r.cancelled=action=="CANCEL" && i==0;return true;}
   virtual bool Deal(int i,DemoDeal &r)
   {ZeroMemory(r);r.ticket=100+i;r.order=i==0 ? 500 : 600;r.identifier=700;r.magic=(long)FX_MAGIC;r.volume=i==0 ? 9000000 : 4000000;r.entry=i==0 ? DEAL_ENTRY_IN : DEAL_ENTRY_OUT;r.comment=i==0 ? root_comment : child_comment;return true;}
   virtual bool Position(ulong id,DemoPosition &r){ZeroMemory(r);if(action=="CLOSE"){r.ticket=700;r.volume=5000000;r.stop=1.098;}return true;}
   virtual bool ConfirmStop(ulong ticket,double stop,string comment,double &actual)
   {actual=1.099;return positive && ticket==700 && comment==root_comment && actual>=stop;}
   virtual bool ConfirmTarget(ulong ticket,double target,string comment,double &actual)
   {actual=broker_target;return positive && ticket==700 && comment==root_comment && actual>=target;}
};
int OnInit()
{
   if(!MQLInfoInteger(MQL_TESTER)) return INIT_FAILED;
   int case_file=FileOpen("demo-cases.tsv",FILE_READ|FILE_TXT|FILE_ANSI,0,CP_UTF8);
   int binding=FileOpen("demo-binding.tsv",FILE_READ|FILE_TXT|FILE_ANSI,0,CP_UTF8);
   checks=FileOpen("demo-checks.tsv",FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);
   if(case_file==INVALID_HANDLE || binding==INVALID_HANDLE || checks==INVALID_HANDLE) return INIT_FAILED;
   string b[];StringSplit(FileReadString(binding),'\t',b);FileClose(binding);
   string frames[],risks[],packets[]; ArrayResize(frames,10);ArrayResize(risks,10);ArrayResize(packets,10);
   for(int i=0;i<10;i++){ string f[];if(StringSplit(FileReadString(case_file),'\t',f)!=4 || !ShUnhex(f[1],frames[i]) || !ShUnhex(f[2],risks[i]) || !ShUnhex(f[3],packets[i])) return INIT_FAILED; }
   FileClose(case_file);
   SLoss ledger;ledger.day=20260105;ledger.start=10000;ledger.flows=0;ledger.units=10000;ledger.high=1;ledger.loss=0;ledger.paused=false;ledger.hard=false;ledger.owner=false;
   DemoNativePort real_port; Check("compiled-native-submission-disabled",!real_port.Enabled());
   for(int i=0;i<4;i++)
   {
      DemoRuntime runtime;FixturePort fixture;
      bool opened=runtime.Open("action-"+IntegerToString(i),b[0],true,"");
      string outcome=runtime.Dispatch(frames[i],risks[i],ledger,fixture);
      FxWork w;FxDecode(frames[i],w,true);
      Check("dispatch-"+w.action,opened && outcome=="ACKNOWLEDGED" && fixture.sends==1);
      Check("replay-"+w.action,runtime.Dispatch(frames[i],risks[i],ledger,fixture)=="REPLAY" && fixture.sends==1);
      runtime.Close();
   }
   DemoRuntime runtime;FixturePort fake;
   RepricePort repriced;FxWork repriced_work;FxDecode(frames[0],repriced_work,true);FxContext repriced_context;repriced.Context(repriced_work,repriced_context);long repriced_lots=0;
   Check("changed-native-price-rederives-conversion",DemoSafety(repriced_work,risks[0],ledger,repriced_context,repriced_lots,repriced)=="OK" && repriced_lots<=repriced_work.volume);
   Check("repricing-does-not-heal-invalid-source",DemoSafety(repriced_work,ChangedRiskField(risks[0],"base_to_account","1.10001"),ledger,repriced_context,repriced_lots,repriced)=="CONVERSION_INCONSISTENT");
   Check("repricing-does-not-refresh-source-quote-age",DemoSafety(repriced_work,ChangedRiskField(risks[0],"quote_age_ms","1999"),ledger,repriced_context,repriced_lots,repriced)=="QUOTE_STALE");
   Check("repricing-does-not-refresh-conversion-age",DemoSafety(repriced_work,ChangedRiskField(risks[0],"conversion_age_ms","1999"),ledger,repriced_context,repriced_lots,repriced)=="CONVERSION_STALE");
   repriced.shift=0.001;repriced.Context(repriced_work,repriced_context);
   Check("repricing-retains-adverse-cost-limit",DemoSafety(repriced_work,risks[0],ledger,repriced_context,repriced_lots,repriced)=="COST_LIMIT");
   Check("bootstrap",runtime.Open("main.execution",b[0],true,""));
   fake.enabled=false;
   Check("disabled-before-submitting",runtime.Dispatch(frames[0],risks[0],ledger,fake)=="TRADING_DISABLED" && fake.sends==0 && runtime.State().At(0).state=="REJECTED");
   runtime.Close();string tip=DgFileTip("main.execution");
   Check("checkpoint-required",!runtime.Open("main.execution",b[0],false,""));
   Check("checkpoint-restores-replay",runtime.Open("main.execution",b[0],false,tip) && runtime.Dispatch(frames[0],risks[0],ledger,fake)=="REPLAY");runtime.Close();
   FixturePort late;late.stale=true;runtime.Open("late.execution",b[0],true,"");
   Check("post-flush-stale-block",runtime.Dispatch(frames[0],risks[0],ledger,late)=="STALE_QUOTE" && late.sends==0);runtime.Close();
   FixturePort refused; refused.stale=true;refused.contexts=1;runtime.Open("sequence.execution",b[0],true,"");
   Check("refusal-recorded",runtime.Dispatch(frames[0],risks[0],ledger,refused)=="STALE_QUOTE" && runtime.State().Count()==1);
   refused.stale=false;Check("next-sequence-after-refusal",runtime.Dispatch(frames[4],risks[4],ledger,refused)=="ACKNOWLEDGED");runtime.Close();
   FixturePort close_port;runtime.Open("close-partial.execution",b[0],true,"");runtime.Dispatch(frames[1],risks[1],ledger,close_port);
   Check("partial-close-retains-larger-position",runtime.State().Reconcile(0,true,1000000,8000000,0,500,700,1.098,true));runtime.Close();
   FixturePort lost;lost.uncertain=true;runtime.Open("lost.execution",b[0],true,"");
   Check("uncertain-no-resend",runtime.Dispatch(frames[0],risks[0],ledger,lost)=="OUTCOME_UNKNOWN" && runtime.Dispatch(frames[0],risks[0],ledger,lost)=="REPLAY" && lost.sends==1);runtime.Close();
   FixturePort owner;owner.own=false;runtime.Open("owner.execution",b[0],true,"");
   Check("foreign-position-refused",runtime.Dispatch(frames[1],risks[1],ledger,owner)=="NOT_OWNED" && owner.sends==0);runtime.Close();
   FixturePort broker;runtime.Open("history.execution",b[0],true,"");runtime.Dispatch(frames[0],risks[0],ledger,broker);
   FixtureHistory history;FxWork first;FxDecode(frames[0],first,true);history.comment=FxComment(first);
   DemoReconciler cursor;cursor.Begin();string result="INCOMPLETE";int loops=0;
   while(result=="INCOMPLETE" && loops++<50) result=cursor.Step(runtime.State(),history,2);
   FxEntry e=runtime.State().At(0);
   Check("cursor-progress-partial-fill",loops>10 && loops<50 && result=="UNRESOLVED" && e.filled==4000000 && e.remaining==5000000 && e.state=="PROTECTED");
   history.volume=9000000;history.pending=0;history.final_order=true;cursor.Begin();result="INCOMPLETE";
   while(result=="INCOMPLETE") result=cursor.Step(runtime.State(),history,2);
   Check("positive-final-reconciliation",result=="RECONCILED" && runtime.State().At(0).open_volume==9000000);
   history.contaminated=true;cursor.Begin();result="INCOMPLETE";while(result=="INCOMPLETE") result=cursor.Step(runtime.State(),history,2);
   Check("manual-contamination-refused",result=="UNRESOLVED");runtime.Close();
   DemoProtectionStore protect;string boot=b[1];
   Check("protection-before-call-durable",protect.Open("protect",b[0],true,"") && protect.Begin(first.id,100,boot,100,200));
   Check("disabled-repair-not-sent",protect.Step(first.id,150,boot,true,true,false,false,false,false,false)=="ATTACH_STOP_ONCE");
   Check("deadline-sticky-halt",protect.Step(first.id,310,boot,true,true,false,false,false,false,false)=="CONTROLLED_EXIT_ONCE" && protect.HardHalt());
   protect.Close();string ptip=DgFileTip("protect");
   Check("protection-restart-retains-halt",protect.Open("protect",b[0],false,ptip) && protect.HardHalt());protect.Close();
   DemoKernel kernel;FixturePort disabled;disabled.enabled=false;
   Check("transport-full-request",kernel.Open("kernel",b[0],b[1],b[2],b[3],b[4],true,"","","") && kernel.Receive(packets[0],1767614400020,10,disabled));
   string pending=kernel.Pending();int receipt_file=FileOpen("demo-receipt.txt",FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);FileWriteString(receipt_file,pending+"\r\n");FileClose(receipt_file);
   Check("separate-native-outcome",StringFind(pending,"\tTRADING_DISABLED\tREJECTED\t0")>0 && disabled.sends==0);
   kernel.Close();
   Check("paired-restart-receipt",kernel.Open("kernel",b[0],b[1],b[2],b[3],b[4],false,DgFileTip("kernel.risk"),DgFileTip("kernel.execution"),DgFileTip("kernel.outcomes"),DgFileTip("kernel.states")) && kernel.Pending()==pending);
   Check("ack-persisted",kernel.Ack(FxHash(pending)) && kernel.Pending()=="");kernel.Close();
   // Fixed local protective dispatcher, no network/broker mutation port.
   FixturePort repairs;runtime.Open("repair.execution",b[0],true,"");runtime.Dispatch(frames[0],risks[0],ledger,repairs);
   runtime.State().Reconcile(0,true,9000000,9000000,0,500,700,0,true);
   repairs.expected_version=runtime.State().At(0).version;repairs.current_stop=0;repairs.code=TRADE_RETCODE_INVALID_STOPS;
   DemoProtectionStore repairs_store;repairs_store.Open("repairs.protection",b[0],true,"");repairs_store.Begin(first.id,100,boot,100,200);
   bool attempted=false;
   string repair_result=DemoProtect(runtime.State(),0,repairs_store,repairs,150,boot,true,true,attempted);
   Check("stop-rejection-durable",repair_result=="PROTECTION_REJECTED" && attempted && repairs.sends==2);
   repairs.code=TRADE_RETCODE_DONE;
   Check("rejected-stop-controlled-exit",DemoProtect(runtime.State(),0,repairs_store,repairs,160,boot,true,true,attempted)=="PROTECTION_ACKNOWLEDGED" && attempted && repairs.sends==3);
   Check("exit-ack-not-fill-no-resend",DemoProtect(runtime.State(),0,repairs_store,repairs,170,boot,true,false,attempted)=="ALERT_UNRESOLVED_NO_MUTATION" && !attempted && repairs.sends==3);
   repairs_store.Close();
   Check("protection-attempt-restart",repairs_store.Open("repairs.protection",b[0],false,DgFileTip("repairs.protection")) &&
      DemoProtect(runtime.State(),0,repairs_store,repairs,180,boot,true,false,attempted)=="RECONCILE_NO_RESEND" && repairs.sends==3);
   runtime.State().Reconcile(0,true,9000000,0,0,500,0,0,true);
   DemoProtect(runtime.State(),0,repairs_store,repairs,190,boot,true,true,attempted);
   SProtection reconciled;repairs_store.Read(first.id,reconciled);
   Check("positive-close-settles-protection",reconciled.phase=="CLOSED" && !repairs_store.Unresolved());repairs_store.Close();runtime.Close();
   for(int scenario=0;scenario<4;scenario++)
   {
      FixturePort fixture;string base="protect-fault-"+IntegerToString(scenario);
      runtime.Open(base+".execution",b[0],true,"");runtime.Dispatch(frames[0],risks[0],ledger,fixture);
      runtime.State().Reconcile(0,true,9000000,9000000,0,500,700,0,true);
      fixture.expected_version=runtime.State().At(0).version;fixture.current_stop=0;
      DemoProtectionStore ps;ps.Open(base+".protection",b[0],true,"");ps.Begin(first.id,100,boot,100,200);
      if(scenario==0)fixture.enabled=false;
      if(scenario==1)fixture.uncertain=true;
      if(scenario==2){fixture.stale=true;fixture.contexts=0;}
      if(scenario==3)fixture.own=false;
      string outcome=DemoProtect(runtime.State(),0,ps,fixture,150,boot,true,true,attempted);
      Check("protective-fault-"+IntegerToString(scenario),scenario==0 ? outcome=="TRADING_DISABLED" && fixture.sends==1 :
         scenario==1 ? outcome=="PROTECTION_UNKNOWN" && fixture.sends==2 : scenario==2 ? outcome=="PROTECTION_NOT_SENT" && fixture.sends==1 : outcome=="NOT_OWNED" && fixture.sends==1);
      if(scenario==1)Check("lost-protection-reply-no-resend",DemoProtect(runtime.State(),0,ps,fixture,160,boot,true,false,attempted)=="RECONCILE_NO_RESEND" && fixture.sends==2);
      ps.Close();runtime.Close();
   }
   // Durable native observations survive lost ACKs and restart, with no PULL
   // until the original payload has been acknowledged.
   FixturePort reports;runtime.Open("reports.execution",b[0],true,"");runtime.Dispatch(frames[0],risks[0],ledger,reports);
   FixtureHistory observed;observed.comment=FxComment(first);cursor.Begin();result="INCOMPLETE";
   while(result=="INCOMPLETE")result=cursor.Step(runtime.State(),observed,2);
   DemoStateOutbox outbox;outbox.Open("reports.states",b[0],true,"");e=runtime.State().At(0);
   Check("state-needs-positive-query",!outbox.Publish(e,1767614400020,10,cursor.Proof(0),false));
   Check("partial-fill-state-durable",outbox.Publish(e,1767614400020,10,cursor.Proof(0),cursor.Confirmed(0)) && outbox.Pending()!="");
   string state=outbox.Pending();int states_file=FileOpen("demo-state.txt",FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);FileWriteString(states_file,state+"\r\n");FileClose(states_file);
   Check("same-version-no-duplicate",outbox.Publish(e,1767614400030,10,cursor.Proof(0),true) && outbox.Pending()==state);
   outbox.Close();Check("state-restart-retained-tip",!outbox.Open("reports.states",b[0],false,"") && outbox.Open("reports.states",b[0],false,DgFileTip("reports.states")) && outbox.Pending()==state);
   Check("state-ack-durable",outbox.Ack(FxHash(state)) && outbox.Pending()=="");outbox.Close();
   Check("state-ack-restart",outbox.Open("reports.states",b[0],false,DgFileTip("reports.states")) && outbox.Pending()=="");outbox.Close();runtime.Close();
   DemoKernel complete;FixturePort simulated;
   Check("kernel-fixed-dispatch-complete",complete.Open("complete",b[0],b[1],b[2],b[3],b[4],true,"","","") && complete.Receive(packets[0],1767614400020,10,simulated) && simulated.sends==1);
   string attempted_receipt=complete.Pending();
   Check("attempt-receipt-not-no-order",StringFind(attempted_receipt,"demo-receipt/2\t")==0 && StringFind(attempted_receipt,"\tACKNOWLEDGED\tATTEMPTED")>0);
   int attempt_file=FileOpen("demo-attempt.txt",FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);FileWriteString(attempt_file,attempted_receipt+"\r\n");FileClose(attempt_file);
   complete.Close();
   Check("attempt-restart-no-resend",complete.Open("complete",b[0],b[1],b[2],b[3],b[4],false,DgFileTip("complete.risk"),DgFileTip("complete.execution"),DgFileTip("complete.outcomes"),DgFileTip("complete.states")) && complete.Pending()==attempted_receipt && simulated.sends==1);
   FixtureHistory full_history;full_history.comment=FxComment(first);cursor.Begin();result="INCOMPLETE";
   while(result=="INCOMPLETE")result=cursor.Step(complete.State(),full_history,2);
   Check("kernel-reconciled-state-queued",complete.PublishState(complete.State().At(0),1767614400020,10,cursor.Proof(0),cursor.Confirmed(0)) && complete.Pending()==attempted_receipt);
   Check("attempt-ack",complete.Ack(FxHash(attempted_receipt)) && StringFind(complete.Pending(),"demo-state/1\t")==0);
   string full_state=complete.Pending();complete.Close();
   Check("kernel-state-restart",complete.Open("complete",b[0],b[1],b[2],b[3],b[4],false,DgFileTip("complete.risk"),DgFileTip("complete.execution"),DgFileTip("complete.outcomes"),DgFileTip("complete.states")) && complete.Pending()==full_state && complete.Ack(FxHash(full_state)) && complete.Pending()=="");complete.Close();
   DemoProtectionStore aborted;aborted.Open("not-sent.protection",b[0],true,"");aborted.Begin(first.id,100,boot,100,200);
   Check("own-before-send-only-exemption",aborted.Unresolved() && !aborted.Unresolved(first.id));
   Check("aborted-entry-settles-no-call",aborted.NoCall(first.id) && !aborted.Unresolved());aborted.Close();
   Check("no-call-restart",aborted.Open("not-sent.protection",b[0],false,DgFileTip("not-sent.protection")) && !aborted.Unresolved());aborted.Close();
   for(int i=0;i<2;i++)
   {
      string base="lifecycle-"+IntegerToString(i);DemoProtectionStore ps;ps.Open(base+".protection",b[0],true,"");
      LifecyclePort port;port.protection=GetPointer(ps);port.boot=boot;port.refuse_final=i==1;
      runtime.Open(base+".execution",b[0],true,"");string outcome=runtime.Dispatch(frames[0],risks[0],ledger,port);
      Check("entry-protection-lifecycle-"+IntegerToString(i),i==0 ? outcome=="ACKNOWLEDGED" && port.sends==1 && ps.Unresolved() : outcome=="FINAL_BARRIER_REFUSED" && port.sends==0 && !ps.Unresolved());
      runtime.Close();ps.Close();
   }
   for(int i=0;i<3;i++)
   {
      string base="protection-recovery-"+IntegerToString(i);FixturePort port;runtime.Open(base+".execution",b[0],true,"");runtime.Dispatch(frames[0],risks[0],ledger,port);
      runtime.State().Reconcile(0,true,9000000,9000000,0,500,700,0,true);port.expected_version=runtime.State().At(0).version;port.current_stop=0;
      DemoProtectionStore ps;ps.Open(base+".protection",b[0],true,"");ps.Begin(first.id,100,boot,100,200);
      if(i==0)
      {
         ps.Arm(first.id,"ATTACH_STOP_ONCE",150,boot,"crash-before-call");ps.Close();ps.Open(base+".protection",b[0],false,DgFileTip(base+".protection"));
         Check("pre-call-crash-no-resend",DemoProtect(runtime.State(),0,ps,port,160,boot,true,true,attempted)=="RECONCILE_NO_RESEND" && port.sends==1);
      }
      else if(i==1)
      {
         port.code=TRADE_RETCODE_REJECT;
         Check("exit-rejection-hard-halt",DemoProtect(runtime.State(),0,ps,port,310,boot,true,true,attempted)=="PROTECTION_REJECTED" && ps.HardHalt() && port.sends==2);
         Check("rejected-exit-never-retried",DemoProtect(runtime.State(),0,ps,port,320,boot,true,true,attempted)=="ALERT_EXIT_REJECTED" && port.sends==2);
      }
      else
      {
         DemoProtect(runtime.State(),0,ps,port,150,boot,true,true,attempted);
         runtime.State().Reconcile(0,true,9000000,9000000,0,500,700,1.098,true);
         Check("repair-positive-query-required",DemoProtect(runtime.State(),0,ps,port,160,boot,true,true,attempted)=="PROTECTED_CONFIRMED" && port.sends==2 && !ps.Unresolved());
      }
      ps.Close();runtime.Close();
   }
   for(int i=5;i<8;i++)
   {
      string base="management-"+IntegerToString(i);ManagementPort port;runtime.Open(base+".execution",b[0],true,"");runtime.Dispatch(frames[0],risks[0],ledger,port);
      runtime.State().Reconcile(0,true,9000000,9000000,0,500,700,1.098,true);port.expected_version=4;
      FxWork child;FxDecode(frames[i],child,true);
      Check("management-dispatch-"+child.action,runtime.Dispatch(frames[i],risks[i],ledger,port)=="ACKNOWLEDGED");
      ManagementHistory source;source.root_comment=FxComment(first);source.child_comment=FxComment(child);source.action=child.action;
      cursor.Begin();result="INCOMPLETE";while(result=="INCOMPLETE")result=cursor.Step(runtime.State(),source,2);
      DemoStateOutbox box;box.Open(base+".states",b[0],true,"");
      Check("management-reconciled-"+child.action,cursor.Confirmed(1) && box.Publish(runtime.State().At(1),1767614400020,10,cursor.Proof(1),true) && box.Pending()!="");
      int file=FileOpen("demo-state-"+child.action+".txt",FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);FileWriteString(file,box.Pending()+"\r\n");FileClose(file);
      box.Close();runtime.Close();
   }
   // Ratchet moves: a stop move may carry a further take-profit (frame 8), never a
   // nearer one, and is confirmed only when both levels are on the broker.
   for(int i=0;i<5;i++)
   {
      string base="ratchet-"+IntegerToString(i);ManagementPort port;runtime.Open(base+".execution",b[0],true,"");runtime.Dispatch(frames[0],risks[0],ledger,port);
      runtime.State().Reconcile(0,true,9000000,9000000,0,500,700,1.098,true);port.expected_version=4;port.current_target=1.104;
      int frame=i==1 ? 9 : (i==4 ? 6 : 8);if(i==2)port.current_target=1.106;
      FxWork child;FxDecode(frames[frame],child,true);string outcome=runtime.Dispatch(frames[frame],risks[frame],ledger,port);
      if(i==0)Check("ratchet-move-sends-stop-and-target",outcome=="ACKNOWLEDGED" && port.sends==2 && MathAbs(port.last_tp-1.105)<1e-9);
      if(i==1)Check("ratchet-target-too-near-refused",outcome=="INVALID_TARGET" && port.sends==1);
      if(i==2)Check("ratchet-target-never-nearer",outcome=="TARGET_NOT_FURTHER" && port.sends==1);
      if(i==4)Check("stop-only-move-keeps-target",outcome=="ACKNOWLEDGED" && port.sends==2 && MathAbs(port.last_tp-1.104)<1e-9);
      if(i==0 || i==3)
      {
         ManagementHistory source;source.root_comment=FxComment(first);source.child_comment=FxComment(child);source.action=child.action;
         source.broker_target=i==0 ? 1.105 : 1.104;
         cursor.Begin();result="INCOMPLETE";while(result=="INCOMPLETE")result=cursor.Step(runtime.State(),source,2);
         if(i==0)Check("ratchet-reconciled-with-target",cursor.Confirmed(1));
         if(i==3)Check("ratchet-unmoved-target-not-confirmed",!cursor.Confirmed(1));
      }
      runtime.Close();
   }
   DemoProtectionStore overlap;overlap.Open("overlap.protection",b[0],true,"");overlap.Begin(first.id,100,boot,100,200);
   Check("known-unprotected-not-inflight",!overlap.MutationPending(first.id));
   overlap.Arm(first.id,"ATTACH_STOP_ONCE",150,boot,"local-repair");
   Check("inflight-protection-blocks-management",overlap.MutationPending(first.id));overlap.Close();
   DemoAcceptanceBudget cap;FxWork limited=first;limited.currency="CAD";limited.volume=1000000;limited.max_risk=5;
   long budget_start=1767614400000,budget_end=budget_start+300000;
   string plan_hash=FxHash("bounded-demo-fixture"),cap_scope=FxScope(limited);
   Check("budget-open",cap.Open("acceptance.budget",cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,200000,25,50,"CAD",FxHash("equity"),true,""));
   string original_tip=cap.Tip();
   Check("budget-refuse-not-flat",!cap.Charge(limited,budget_start,false,200000) && cap.Tip()==original_tip);
   Check("budget-charge",cap.Charge(limited,budget_start,true,200000) && cap.Charged()==1);
   string charged_tip=cap.Tip();cap.Close();
   Check("budget-stale-checkpoint",!cap.Open("acceptance.budget",cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,200000,25,50,"CAD",FxHash("equity"),false,original_tip));
   Check("budget-restore",cap.Open("acceptance.budget",cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,200000,25,50,"CAD",FxHash("equity"),false,charged_tip));
   Check("budget-no-duplicate",!cap.Charge(limited,budget_start+1,true,200000));
   FxWork second_limited=limited;second_limited.id="10000000-0000-4000-8000-000000000002";second_limited.digest=FxHash("second");
   Check("budget-unknown-blocks-second",!cap.Charge(second_limited,budget_start+1,true,200000));
   FxEntry done;ZeroMemory(done);done.work=limited;done.state="CLOSED";done.filled=1000000;
   Check("budget-no-absence-closure",!cap.ConfirmClosed(done,budget_start+2,FxHash("closed"),false,true));
   Check("budget-positive-closure",cap.ConfirmClosed(done,budget_start+2,FxHash("closed"),true,true));
   Check("budget-second-charge",cap.Charge(second_limited,budget_start+3,true,200000));
   done.work=second_limited;
   Check("budget-post-expiry-reconcile",cap.ConfirmClosed(done,budget_end+1,FxHash("second-close"),true,true));
   charged_tip=cap.Tip();cap.Close();
   Check("budget-two-restored-no-refund",cap.Open("acceptance.budget",cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,200000,25,50,"CAD",FxHash("equity"),false,charged_tip) && cap.Charged()==2);
   cap.Close();
   Check("budget-expiry-open",cap.Open("expiry.budget",cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,200000,25,50,"CAD",FxHash("equity"),true,""));
   Check("budget-expired-entry",!cap.Charge(limited,budget_end,true,200000));
   string expiry_tip=cap.Tip();cap.Close();
   Check("budget-expiry-restored",cap.Open("expiry.budget",cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,200000,25,50,"CAD",FxHash("equity"),false,expiry_tip));
   Check("budget-expiry-never-reopens",!cap.Charge(limited,budget_end-1,true,200000));cap.Close();
   Check("percent-budget-open",cap.Open("percent.budget",cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,400000,25,50,"CAD",FxHash("equity-4000"),true,""));
   limited.max_risk=10.01;
   Check("percent-budget-boundary-refusal",!cap.Charge(limited,budget_start,true,400000));
   limited.max_risk=10;
   Check("percent-budget-scales-equity",cap.Charge(limited,budget_start,true,400000));
   done.work=limited;cap.ConfirmClosed(done,budget_start+1,FxHash("percent-closed"),true,true);
   second_limited.max_risk=5;
   Check("percent-budget-falling-equity-total",!cap.Charge(second_limited,budget_start+2,true,200000));
   second_limited.max_risk=10.01;
   Check("percent-budget-gains-no-expansion",!cap.Charge(second_limited,budget_start+2,true,800000));
   cap.Close();
   Check("drain-budget-open",cap.Open("drain.budget",cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,400000,25,50,"CAD",FxHash("drain-equity"),true,""));
   Check("entry-boundary-uncertainty",cap.EntriesOpen(budget_start+100,100) && !cap.EntriesOpen(budget_start+99,100) && !cap.EntriesOpen(budget_end-100,100));
   Check("entry-monotonic-deadline",DemoEntryWindowOpen(cap,budget_start+100,0,999,1000) && !DemoEntryWindowOpen(cap,budget_start+100,0,1000,1000));
   Check("entry-deadline-required",!DemoEntryWindowOpen(cap,budget_start+100,0,1,0));
   limited.max_risk=5;
   Check("drain-charge-retained",cap.Charge(limited,budget_start,true,400000) && cap.Drain() && cap.Drain() && cap.Charged()==1);
   string drain_tip=cap.Tip();cap.Close();
   Check("drain-restart-closed",cap.Open("drain.budget",cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,400000,25,50,"CAD",FxHash("drain-equity"),false,drain_tip) && cap.Draining() && !cap.EntriesOpen(budget_start+10,0));
   Check("drain-entry-never-reopens",!cap.Charge(second_limited,budget_start+10,true,400000));
   done.work=limited;
   Check("drain-positive-closure-remains",cap.ConfirmClosed(done,budget_end+10,FxHash("drain-closed"),true,true));cap.Close();
   FixturePort drain_port;runtime.Open("drain.execution",b[0],true,"");
   Check("drain-empty-no-positive-query",!DemoDrainComplete(runtime.State(),cursor,false,true,true,false,false,true));
   runtime.Dispatch(frames[0],risks[0],ledger,drain_port);
   Check("drain-ack-not-flat-proof",!DemoDrainComplete(runtime.State(),cursor,true,true,true,false,false,true));
   Check("empty-position-snapshot-valid",FxHex(DemoPositionsFingerprint(""),64));
   Check("empty-position-snapshot-repeatable",DemoPositionsFingerprint("")==DemoPositionsFingerprint(""));
   Check("empty-position-snapshot-distinct",DemoPositionsFingerprint("")!=DemoPositionsFingerprint("1:0.01000000:1.00000000:2.00000000;"));
   ClosedHistory closing;closing.comment=FxComment(first);cursor.Begin();result="INCOMPLETE";
   while(result=="INCOMPLETE")result=cursor.Step(runtime.State(),closing,2);
   Check("drain-positive-close",cursor.Confirmed(0) && DemoDrainComplete(runtime.State(),cursor,true,true,true,false,false,true));
   Check("drain-report-must-deliver",!DemoDrainComplete(runtime.State(),cursor,true,true,true,false,true,true));
   Check("drain-disconnection-not-completion",!DemoDrainComplete(runtime.State(),cursor,true,false,true,false,false,true));
   Check("drain-unexpected-exposure",!DemoDrainComplete(runtime.State(),cursor,true,true,false,false,false,true));
   Check("drain-protection-unknown",!DemoDrainComplete(runtime.State(),cursor,true,true,true,true,false,true));
   cursor.Invalidate();
   Check("drain-invalidated-scan",!DemoDrainComplete(runtime.State(),cursor,true,true,true,false,false,true));runtime.Close();
   FixturePort campaign_port;runtime.Open("campaign-close.execution",b[0],true,"");runtime.Dispatch(frames[0],risks[0],ledger,campaign_port);
   runtime.State().Reconcile(0,true,9000000,9000000,0,500,700,1.098,true);
   campaign_port.expected_version=runtime.State().At(0).version;
   DemoProtectionStore campaign_ps;campaign_ps.Open("campaign-close.protection",b[0],true,"");campaign_ps.Begin(first.id,100,boot,100,200);
   Check("campaign-close-positive-query-required",DemoProtect(runtime.State(),0,campaign_ps,campaign_port,150,boot,true,false,attempted,true)=="ALERT_UNRESOLVED_NO_MUTATION" && campaign_port.sends==1);
   Check("campaign-close-protected-position",DemoProtect(runtime.State(),0,campaign_ps,campaign_port,160,boot,true,true,attempted,true)=="PROTECTION_ACKNOWLEDGED" && attempted && campaign_port.sends==2);
   Check("campaign-close-no-resend",DemoProtect(runtime.State(),0,campaign_ps,campaign_port,170,boot,true,true,attempted,true)=="CAMPAIGN_EXIT_RECONCILE_NO_RESEND" && campaign_port.sends==2);
   campaign_ps.Close();campaign_ps.Open("campaign-close.protection",b[0],false,DgFileTip("campaign-close.protection"));
   Check("campaign-close-restart-no-resend",DemoProtect(runtime.State(),0,campaign_ps,campaign_port,180,boot,true,true,attempted,true)=="CAMPAIGN_EXIT_RECONCILE_NO_RESEND" && campaign_port.sends==2);
   runtime.State().Reconcile(0,true,9000000,0,0,500,700,0,true);
   Check("campaign-close-positive-final",DemoProtect(runtime.State(),0,campaign_ps,campaign_port,190,boot,true,true,attempted,true)=="CLOSED_CONFIRMED" && !campaign_ps.Unresolved());
   runtime.Close();campaign_ps.Close();
   DemoActivationPermit permit;
   string permit_text="BOUNDED_DEMO_ACTIVATION_1\t"+cap_scope+"\t"+limited.release+"\t"+limited.policy+"\t"+plan_hash+"\t"+FxHash("broker-declaration")+"\t"+FxHash("operating-inputs")+"\t"+IntegerToString(budget_start)+"\t"+IntegerToString(budget_end)+"\t7200000\t"+IntegerToString(budget_end+60000);
   Check("activation-explicit-manifest",!permit.Armed() && permit.Load(permit_text,FxHash(permit_text),cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,7200000,budget_end+60000));
   Check("activation-wrong-budget",!permit.Load(permit_text,FxHash(permit_text),cap_scope,limited.release,limited.policy,FxHash("other-plan"),budget_start,budget_end,7200000,budget_end+60000) && !permit.Armed());
   Check("activation-wrong-offset",!permit.Load(permit_text,FxHash(permit_text),cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,0,budget_end+60000));
   Check("activation-wrong-hash",!permit.Load(permit_text,FxHash("changed"),cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,7200000,budget_end+60000));
   // Multi-day hold (activation v2): entry window unchanged, management until the hold ends.
   string permit_head=cap_scope+"\t"+limited.release+"\t"+limited.policy+"\t"+plan_hash+"\t"+FxHash("broker-declaration")+"\t"+FxHash("operating-inputs")+"\t";
   string permit_times=IntegerToString(budget_start)+"\t"+IntegerToString(budget_end)+"\t7200000\t"+IntegerToString(budget_end+60000);
   long hold_until=budget_end+3*86400000;
   DemoActivationPermit v1_permit,hold_permit,refused_permit;
   string v1_text="BOUNDED_DEMO_ACTIVATION_1\t"+permit_head+permit_times;
   Check("activation-v1-no-hold",v1_permit.Load(v1_text,FxHash(v1_text),cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,7200000,budget_end+60000) && v1_permit.ManagementUntil()==0);
   Check("activation-v1-refuses-hold-input",!refused_permit.Load(v1_text,FxHash(v1_text),cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,7200000,budget_end+60000,hold_until));
   string hold_text="BOUNDED_DEMO_ACTIVATION_2\t"+permit_head+permit_times+"\t"+IntegerToString(hold_until);
   Check("activation-v2-hold-window",hold_permit.Load(hold_text,FxHash(hold_text),cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,7200000,budget_end+60000,hold_until) && hold_permit.ManagementUntil()==hold_until);
   Check("activation-v2-hold-input-must-match",!refused_permit.Load(hold_text,FxHash(hold_text),cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,7200000,budget_end+60000,hold_until+1));
   long too_long=budget_start+DEMO_MAX_HOLD_MS+1;
   string long_text="BOUNDED_DEMO_ACTIVATION_2\t"+permit_head+permit_times+"\t"+IntegerToString(too_long);
   Check("activation-v2-hold-cap",!refused_permit.Load(long_text,FxHash(long_text),cap_scope,limited.release,limited.policy,plan_hash,budget_start,budget_end,7200000,budget_end+60000,too_long) && !refused_permit.Armed());
   long march=1772712000000,march_end=march+300000,march_hold=march+5*86400000;
   string dst_text="BOUNDED_DEMO_ACTIVATION_2\t"+permit_head+IntegerToString(march)+"\t"+IntegerToString(march_end)+"\t7200000\t"+IntegerToString(march_end+60000)+"\t"+IntegerToString(march_hold);
   Check("activation-v2-refuses-dst-change",!refused_permit.Load(dst_text,FxHash(dst_text),cap_scope,limited.release,limited.policy,plan_hash,march,march_end,7200000,march_end+60000,march_hold));
   Check("us-dst-rule",!DemoUsDst(1772953200000-1) && DemoUsDst(1772953200000) && DemoUsDst(1793512800000-1) && !DemoUsDst(1793512800000));
   Check("hold-extends-management-only",DemoActionValidUntil("ENTER",budget_end+60000,hold_until)==budget_end+60000 &&
      DemoActionValidUntil("TIGHTEN_STOP",budget_end+60000,hold_until)==hold_until+DEMO_EXIT_GRACE_MS &&
      DemoActionValidUntil("CLOSE",budget_end+60000,0)==budget_end+60000);
   Check("campaign-exit-without-hold",DemoCampaignExitDue(true,0,false,0,0) && !DemoCampaignExitDue(false,0,true,hold_until,0));
   Check("campaign-exit-waits-for-hold-end",!DemoCampaignExitDue(true,hold_until,true,hold_until-100,10) && DemoCampaignExitDue(true,hold_until,true,hold_until-5,10));
   Check("campaign-exit-needs-clock-while-holding",!DemoCampaignExitDue(true,hold_until,false,hold_until+1000,0));
   // Restart while holding: a protected position is re-bound only after a positive scan.
   string second_boot=FxHash("second-incarnation");
   for(int i=0;i<2;i++)
   {
      string base="hold-restart-"+IntegerToString(i);FixturePort port;runtime.Open(base+".execution",b[0],true,"");runtime.Dispatch(frames[0],risks[0],ledger,port);
      runtime.State().Reconcile(0,true,9000000,9000000,0,500,700,1.098,true);port.expected_version=runtime.State().At(0).version;
      DemoProtectionStore ps;ps.Open(base+".protection",b[0],true,"");ps.Begin(first.id,100,boot,100,200);
      bool settled=DemoProtect(runtime.State(),0,ps,port,150,boot,true,true,attempted)=="PROTECTED_CONFIRMED";
      ps.Close();ps.Open(base+".protection",b[0],false,DgFileTip(base+".protection"));SProtection after;
      if(i==0)
      {
         Check("hold-restart-awaits-positive-scan",settled && DemoResume(runtime.State(),0,ps,50,second_boot,false,true)=="AWAIT_POSITIVE_RECONCILIATION" && ps.Read(first.id,after) && after.boot==boot);
         Check("hold-restart-rebinds-protected",DemoResume(runtime.State(),0,ps,50,second_boot,true,true)=="RESUMED" && ps.Read(first.id,after) && after.boot==second_boot && after.last==50 && !ps.HardHalt());
         Check("hold-resumed-stays-protected",DemoProtect(runtime.State(),0,ps,port,60,second_boot,true,true,attempted)=="PROTECTED_CONFIRMED" && !attempted && port.sends==1 && !ps.HardHalt());
         ps.Close();
         Check("hold-resume-survives-restart",ps.Open(base+".protection",b[0],false,DgFileTip(base+".protection")) && ps.Read(first.id,after) && after.boot==second_boot && after.phase=="PROTECTED" && !ps.HardHalt());
      }
      else
      {
         Check("restart-without-hold-retains-halt",settled && DemoResume(runtime.State(),0,ps,50,second_boot,true,false)=="RESTART_HALT_RETAINED" &&
            DemoProtect(runtime.State(),0,ps,port,160,second_boot,true,true,attempted)=="RECONCILE_CLOCK_NO_MUTATION" && ps.HardHalt());
         Check("halted-position-never-resumes",DemoResume(runtime.State(),0,ps,170,second_boot,true,true)=="RESUME_REFUSED" && ps.HardHalt());
      }
      ps.Close();runtime.Close();
   }
   ShHighResolutionClock exchange_clock;long exchange_now=0;int exchange_error=0;
   exchange_clock.SyncUs(1000000,10,1000,2000);exchange_clock.NowUs(10000,exchange_now,exchange_error);
   exchange_clock.NowUs(21000,exchange_now,exchange_error);
   Check("sync-late-deadline-watermark-refuses",!exchange_clock.SyncUs(1000010,10,10000,20000) && exchange_clock.Reason()=="CLOCK_REGRESSION");
   exchange_clock.Reset();exchange_clock.SyncUs(1000000,10,1000,2000);exchange_clock.NowUs(10000,exchange_now,exchange_error);
   Check("sync-before-deadline-clock-read",exchange_clock.SyncUs(1000010,10,10000,20000) && exchange_clock.NowUs(21000,exchange_now,exchange_error) && exchange_error<=100);
   // One uninterrupted synthetic closeout, through the same kernel/outbox used by the EA.
   DemoKernel closeout;FixturePort closeout_port;DemoReconciler closeout_scan;
   DemoProtectionStore closeout_protection;
   Check("closeout-kernel-open",closeout.Open("closeout",b[0],b[1],b[2],b[3],b[4],true,"","","",""));
   Check("closeout-entry-admitted",closeout.Receive(packets[0],1767614400020,10,closeout_port) && closeout_port.sends==1);
   Check("closeout-entry-receipt-acked",closeout.Pending()!="" && closeout.Ack(FxHash(closeout.Pending())));
   FixtureHistory closeout_open;closeout_open.comment=FxComment(first);
   closeout_open.volume=9000000;closeout_open.pending=0;closeout_open.final_order=true;
   closeout_scan.Begin();result="INCOMPLETE";loops=0;
   while(result=="INCOMPLETE" && loops++<100)result=closeout_scan.Step(closeout.State(),closeout_open,2);
   e=closeout.State().At(0);
   Check("closeout-protected-witness",result=="RECONCILED" && closeout_scan.Confirmed(0) && e.state=="PROTECTED");
   Check("closeout-protected-report-acked",closeout.PublishState(e,1767614400030,10,closeout_scan.Proof(0),true) && closeout.Ack(FxHash(closeout.Pending())));
   Check("closeout-protection-open",closeout_protection.Open("closeout.protection",b[0],true,"") && closeout_protection.Begin(first.id,100,boot,100,200));
   closeout_port.expected_version=e.version;
   Check("closeout-controlled-exit-once",DemoProtect(closeout.State(),0,closeout_protection,closeout_port,160,boot,true,true,attempted,true)=="PROTECTION_ACKNOWLEDGED" && attempted && closeout_port.sends==2);
   Check("closeout-ack-is-not-closure",!DemoDrainComplete(closeout.State(),closeout_scan,true,true,true,closeout_protection.Unresolved(),false,closeout.ClosureReportsAcknowledged()));
   ClosedHistory closeout_closed;closeout_closed.comment=FxComment(first);
   closeout_scan.Begin();result="INCOMPLETE";loops=0;
   while(result=="INCOMPLETE" && loops++<100)result=closeout_scan.Step(closeout.State(),closeout_closed,2);
   e=closeout.State().At(0);
   Check("closeout-positive-flat-witness",result=="RECONCILED" && closeout_scan.Confirmed(0) && e.state=="CLOSED" && e.open_volume==0 && FxHex(DemoPositionsFingerprint(""),64));
   Check("closeout-protection-settled",DemoProtect(closeout.State(),0,closeout_protection,closeout_port,190,boot,true,true,attempted,true)=="CLOSED_CONFIRMED" && !closeout_protection.Unresolved() && closeout_port.sends==2);
   // Simulate clock loss after broker closure: publication is skipped and the
   // preceding PROTECTED report is already ACKed, so Pending() is empty.
   Check("closeout-unpublished-closed-blocks-drain",closeout.Pending()=="" && !closeout.ClosureReportsAcknowledged() && !DemoDrainComplete(closeout.State(),closeout_scan,true,true,true,false,false,closeout.ClosureReportsAcknowledged()));
   Check("closeout-closed-report-persisted",closeout.PublishState(e,1767614400040,10,closeout_scan.Proof(0),true) && closeout.Pending()!="");
   string closeout_pending=closeout.Pending();
   int closeout_file=FileOpen("closeout-state.txt",FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);
   if(closeout_file!=INVALID_HANDLE){FileWriteString(closeout_file,closeout_pending);FileClose(closeout_file);}
   Check("closeout-lost-report-ack-blocks-drain",!DemoDrainComplete(closeout.State(),closeout_scan,true,true,true,false,closeout.Pending()!="",closeout.ClosureReportsAcknowledged()));
   Check("closeout-repeat-report-identical",closeout.PublishState(e,1767614400050,10,closeout_scan.Proof(0),true) && closeout.Pending()==closeout_pending && closeout_port.sends==2);
   Check("closeout-wrong-report-ack-refused",!closeout.Ack(FxHash("wrong-ack")) && closeout.Pending()==closeout_pending);
   Check("closeout-closed-report-acked",closeout.Ack(FxHash(closeout_pending)) && closeout.Pending()=="");
   Check("closeout-drain-completes-without-restart",DemoDrainComplete(closeout.State(),closeout_scan,true,true,true,closeout_protection.Unresolved(),closeout.Pending()!="",closeout.ClosureReportsAcknowledged()) && closeout_port.sends==2);
   Check("closeout-invalidated-evidence-blocks-drain",!DemoDrainComplete(closeout.State(),closeout_scan,false,true,true,false,false,closeout.ClosureReportsAcknowledged()));
   closeout.Close();closeout_protection.Close();
   FileClose(checks);return INIT_SUCCEEDED;
}
void OnTick(){ TesterStop(); }
