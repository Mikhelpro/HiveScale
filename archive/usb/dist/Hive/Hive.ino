#include <HX711.h>
#include <Preferences.h>
#include <math.h>

HX711 cell[4];
Preferences prefs;
struct Settings { float zero[4], factor[4]; } cfg;
bool calibrated;
long raw[4];
unsigned long seen[4];
String command;

void report(){
  Serial.print("CFG");
  if(calibrated) for(int i=0;i<4;i++){
    Serial.print(','); Serial.print(cfg.zero[i],4);
    Serial.print(','); Serial.print(cfg.factor[i],6);
  }
  Serial.println();
}
void setup(){
  Serial.begin(115200);
  for(int i=0;i<4;i++) cell[i].begin(3+i*2,2+i*2);
  prefs.begin("hive",false);
  calibrated=prefs.getBytes("scale1",&cfg,sizeof cfg)==sizeof cfg;
  report();
}
void handle(){
  if(command=="GET"){report();return;}
  if(!command.startsWith("SAVE,")) return;
  Settings next;
  const char* p=command.c_str()+5;
  for(int i=0;i<4;i++){
    char* end;
    next.zero[i]=strtof(p,&end);
    if(end==p || *end!=',' || !isfinite(next.zero[i]) || fabs(next.zero[i])>8388608) return;
    p=end+1;
    next.factor[i]=strtof(p,&end);
    if(end==p || !isfinite(next.factor[i]) || next.factor[i]==0 || *end!=(i==3?'\0':',')) return;
    if(i<3) p=end+1;
  }
  if(prefs.putBytes("scale1",&next,sizeof next)==sizeof next){
    cfg=next; calibrated=true; Serial.println("SAVED");report();
  }else Serial.println("FAILED");
}
void loop(){
  while(Serial.available()){
    char c=Serial.read();
    if(c=='\n'){ handle(); command=""; }
    else if(c!='\r' && command.length()<300) command+=c;
  }
  static byte fresh=0;
  for(int i=0;i<4;i++) if(cell[i].is_ready()){
    raw[i]=cell[i].read(); seen[i]=millis(); fresh|=1<<i;
  }
  static unsigned long last=0;
  if(fresh==15 || millis()-last>600){
    last=millis(); Serial.print("RAW");
    for(int i=0;i<4;i++){
      Serial.print(',');
      if(seen[i] && last-seen[i]<500 && labs(raw[i])<8388607) Serial.print(raw[i]);
      else Serial.print("ERR");
    }
    Serial.println(); fresh=0;
  }
  delay(1);
}
