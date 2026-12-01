#ifndef FX_DEMO_ACTIVATION
#define FX_DEMO_ACTIVATION
#include "../gateway/Wire.mqh"
// US daylight saving (2007 rule): second Sunday of March 07:00 UTC to first
// Sunday of November 06:00 UTC. The broker's quote clock follows it, so a pinned
// offset is valid only inside one DST state.
long DemoSundayMs(int year,int month,int nth,int hour)
{
   MqlDateTime d={};d.year=year;d.mon=month;d.day=1;d.hour=hour;
   datetime first=StructToTime(d);MqlDateTime w;TimeToStruct(first,w);
   int offset=(7-w.day_of_week)%7;return ((long)first+(long)(offset+7*(nth-1))*86400)*1000;
}
bool DemoUsDst(long epoch_ms)
{
   MqlDateTime d;TimeToStruct((datetime)(epoch_ms/1000),d);
   return epoch_ms>=DemoSundayMs(d.year,3,2,7) && epoch_ms<DemoSundayMs(d.year,11,1,6);
}
// Holding after the entry window: at most 14 days, one DST state.
const long DEMO_MAX_HOLD_MS=1209600000;
// Management actions stay valid this long after the hold ends, for the exit.
const long DEMO_EXIT_GRACE_MS=600000;
long DemoActionValidUntil(string action,long evidence_until,long management_until)
{return action!="ENTER" && management_until>0 ? management_until+DEMO_EXIT_GRACE_MS : evidence_until;}
// The campaign-end close waits for the hold to end; without a verified clock a
// holding campaign defers it, since the broker SL/TP still protect the position.
bool DemoCampaignExitDue(bool draining,long management_until,bool clock_ok,long now,int error)
{return draining && (management_until<=0 || (clock_ok && now+error>=management_until));}
class DemoActivationPermit
{
private:
   bool armed;
   long hold_until;
public:
   DemoActivationPermit(){armed=false;hold_until=0;}
   bool Armed(){return armed;}
   long ManagementUntil(){return armed ? hold_until : 0;}
   bool Load(string text,string expected_hash,string scope,string release,string policy,string budget,
             long begins,long expires,long offset,long evidence_until,long management_until=0)
   {
      armed=false;hold_until=0;string f[];
      int fields=StringSplit(text,'\t',f);
      bool v2=fields==12 && f[0]=="BOUNDED_DEMO_ACTIVATION_2";
      if(!FxHex(expected_hash,64) || FxHash(text)!=expected_hash || StringLen(text)>2048 ||
         !(v2 || (fields==11 && f[0]=="BOUNDED_DEMO_ACTIVATION_1")) ||
         f[1]!=scope || f[2]!=release || f[3]!=policy || f[4]!=budget)return false;
      for(int i=1;i<=6;i++)if(!FxHex(f[i],64) || f[i]==StringFormat("%064d",0))return false;
      if(!FxInteger(f[7]) || !FxInteger(f[8]) || !FxInteger(f[10]) ||
         f[9]!=IntegerToString(offset) || MathAbs(offset)>50400000 ||
         StringToInteger(f[7])!=begins || StringToInteger(f[8])!=expires ||
         StringToInteger(f[10])!=evidence_until || begins<=0 || expires<=begins || expires-begins>300000 ||
         evidence_until<expires+60000 || evidence_until-begins>900000)return false;
      if(v2)
      {
         if(!FxInteger(f[11]) || StringToInteger(f[11])!=management_until || management_until<expires+60000 ||
            management_until-begins>DEMO_MAX_HOLD_MS || DemoUsDst(begins)!=DemoUsDst(management_until+DEMO_EXIT_GRACE_MS))return false;
      }
      else if(management_until!=0)return false;
      hold_until=v2 ? management_until : 0;armed=true;return true;
   }
};
#endif
