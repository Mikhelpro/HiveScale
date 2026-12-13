// HiveScale | Arduino Nano ESP32, Tools > Pin Numbering > By Arduino pin
// Install HX711 Arduino Library by Bogdan Necula (bogde).
// Edit these two lines before upload. Use a trusted 2.4 GHz local network.
const char* ssid = "YOUR_WIFI_SSID";
const char* password = "YOUR_WIFI_PASSWORD";

#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include <HX711.h>
#include <math.h>

const uint8_t DT_PINS[4]  = {3,5,7,9}; // left rear, left front, right rear, right front
const uint8_t SCK_PINS[4] = {2,4,6,8};
HX711 scales[4];
WebServer server(80);
Preferences prefs;
struct Calibration {
  uint32_t revision;
  float pair[4][2]; // unloaded counts, signed counts per kg
};
Calibration cal = {};
long readings[4] = {};
uint32_t seen[4] = {}, sequenceNo = 0;
uint8_t freshMask = 0;
bool storageOK = false;

const char INDEX_HTML[] PROGMEM =
"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content=\"width=device-width,initial-scale=1\"><title>HiveScale</title>\n"
"<style>\n"
"*{box-sizing:border-box}body{margin:0;background:#f5f6f1;color:#173b32;font:15px Arial,sans-serif}header,nav,.row{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}header{background:white;border-bottom:1px solid #dedfd8;padding:18px max(5%,(100% - 1120px)/2)}b{font-size:22px;letter-spacing:-1px}b i{color:#ec9e19;font-size:28px;vertical-align:middle}main{max-width:1160px;padding:0 20px;margin:40px auto}h1{font-size:clamp(30px,4vw,42px);letter-spacing:-1.6px;margin:8px 0 26px}small,label{font:bold 11px Arial;letter-spacing:1.6px;text-transform:uppercase;color:#62796f}article{display:grid;grid-template-columns:1.35fr 1fr;gap:20px}section{padding:28px;background:white;border:1px solid #dde3dc;border-radius:22px}#map{background:#e5eee5 radial-gradient(#cedacf .85px,transparent 1px) 0 0/18px 18px;display:flex;flex-direction:column;justify-content:space-between}button,input,a{border:none;border-radius:10px;font:bold 14px Arial;padding:14px 18px;cursor:pointer;color:#173b32;text-decoration:none;background:#f1f4ef}button:hover,a:hover{filter:brightness(.94)}button:disabled{opacity:.48;cursor:default}.primary{background:#154c3e;color:white}.gold{background:#ffc455}#panel button{width:100%;margin-top:12px}input{border:1px solid #aaa;width:100%;margin:10px 0;font-size:19px;background:white}h2{font-size:28px;letter-spacing:-1px;margin:16px 0 10px}p,li{line-height:1.55;color:#556960}li{padding:6px}ol{padding-left:22px}#status{background:#edf1ec;border-radius:30px;padding:9px 14px;font-size:13px}svg{width:100%;display:block}#note{color:#9a4b15;line-height:1.5;margin-top:12px}strong{font-size:48px;letter-spacing:-2px}progress{width:100%;accent-color:#197056}footer{margin-top:18px;font-size:13px;color:#54695d}#trend{margin-top:20px}#trend svg{height:128px}g[role]{cursor:pointer}g[role]:hover rect{stroke:#e79d21;stroke-width:3}details{margin-top:24px;line-height:1.6}summary{cursor:pointer;font-weight:bold}@media(max-width:750px){article{grid-template-columns:1fr}main{margin:22px auto;padding:0 12px}section{padding:18px}header{padding:12px}a{font-size:12px;padding:10px}#map{padding:14px}}\n"
"</style>\n"
"<header><b><i>⬢</i> HiveScale</b><nav><span id=status>Connecting…</span></nav></header>\n"
"<main><small>Hive 01 &nbsp; / &nbsp; Four-cell scale</small><h1 id=heading>Set up your hive scale</h1>\n"
"<article><section id=map><div class=row><b>Load cell layout</b><small>Top view</small></div>\n"
"<svg viewBox=\"0 0 520 356\" aria-label=\"Square frame with two sensors on each of the left and right rails\">\n"
"<defs><pattern id=comb width=\"48\" height=\"28\" patternUnits=\"userSpaceOnUse\"><path d=\"M0 0H8L16 14 8 28H0 M16 14H32L40 0H48 M32 14L40 28H48\" fill=\"none\" stroke=\"#d69b31\" opacity=\".35\"/></pattern></defs>\n"
"<rect x=\"122\" y=\"46\" width=\"276\" height=\"276\" rx=\"13\" fill=\"#14392c\" opacity=\".16\"/>\n"
"<rect x=\"122\" y=\"38\" width=\"276\" height=\"276\" rx=\"13\" fill=\"#3d6153\"/><rect x=\"143\" y=\"59\" width=\"234\" height=\"234\" rx=\"4\" fill=\"#ffda83\"/><rect x=\"143\" y=\"59\" width=\"234\" height=\"234\" fill=\"url(#comb)\"/>\n"
"<g fill=\"#ffc043\" stroke=\"#243c31\" stroke-width=\"5\" transform=\"translate(260 176) rotate(28)\"><ellipse cx=\"-23\" cy=\"-5\" rx=\"16\" ry=\"24\" fill=\"#fffef4\"/><ellipse cx=\"23\" cy=\"-5\" rx=\"16\" ry=\"24\" fill=\"#fffef4\"/><ellipse rx=\"17\" ry=\"29\"/><path d=\"M-17 0H17 M-14 14H14\" stroke-width=\"8\"/><circle cy=\"-23\" r=\"12\" fill=\"#243c31\"/></g>\n"
"<text x=\"260\" y=\"344\" fill=\"#496457\" text-anchor=\"middle\" font-size=\"12\" letter-spacing=\"3\">FRONT</text><g id=pads></g></svg>\n"
"<div id=caption>Two sensors on each side rail</div></section>\n"
"<section><div id=panel></div><div id=note role=status></div></section></article>\n"
"<section id=trend hidden><div class=row><b id=series></b><small>Last 60 samples · 1 second</small></div><svg id=plot viewBox=\"0 0 600 120\" preserveAspectRatio=none></svg><div class=row id=range></div></section>\n"
"<details><summary>Wiring and calibration</summary><p>DT / SCK pairs on the Nano ESP32 with Arduino pin numbering: C1 D3 / D2, C2 D5 / D4, C3 D7 / D6, C4 D9 / D8. Use one HX711 per sensor.</p><p>Calibrate each sensor independently with the same reference mass. Once assembled, zero the empty frame, then verify the total with a known weight at several positions. Calibration is saved on the board. Reloading discards unfinished trials and chart history.</p></details></main>\n"
"<script>\n"
"const $=id=>document.getElementById(id),mean=a=>a.reduce((x,y)=>x+y,0)/a.length, names=['Left rear','Left front','Right rear','Right front']\n"
"let mode='home',cfg=[],draft=[],mass=1,i=0,trials=[],base,buf=[],last=0,historyData=[],selected=-1\n"
"function msg(s=''){$('note').textContent=s}\n"
"function btn(label,fn,style='primary'){return '<button class=\"'+style+'\" onclick=\"'+fn+'\">'+label+'</button>'}\n"
"function go(m){\n"
" mode=m;msg();buf=[]\n"
" $('heading').textContent=m=='live'?'Hive weight':m=='home'?'Set up your hive scale':'Calibrate your scale'\n"
" $('trend').hidden=m!='live'\n"
" let html=''\n"
" if(m=='mass')html='<small>Preparation</small><h2>Start calibration</h2><p>Four cells · 10 placements each. Keep this page open until you save.</p><p>Remove the hive. Each sensor must support the full test mass by itself. A shared platform can give incorrect factors.</p><label for=kg>Known weight (kg)</label><input type=number min=.001 step=.001 id=kg value=\"'+mass+'\">'+btn('Start with cell 1 →','start()')\n"
" if(['empty','place','remove'].includes(m)){\n"
" html='<small>Cell '+(i+1)+' of 4 · '+names[i]+'</small><h2>'+({empty:'Clear the sensor',place:'Place '+mass+' kg',remove:'Remove the weight'})[m]+'</h2><p>Use only C'+(i+1)+'. '+(m=='place'?'Center the weight and let it settle.':'Leave the sensor unloaded and let it settle.')+'</p><progress value=\"'+(10*i+trials.length)+'\" max=40></progress><p>'+trials.length+' / 10 placements recorded on C'+(i+1)+'</p><div id=raw></div>'\n"
" html+=btn(m=='place'?'Record placement '+(trials.length+1):m=='empty'?'Capture zero':'Confirm removal','capture()')+btn('Restart this cell','resetCell()','')\n"
" }\n"
" if(m=='review')html='<small>40 / 40 placements</small><h2>Calibration complete</h2><p>Mean factors in counts per kg</p>'+draft.map((c,j)=>'<p>C'+(j+1)+' &nbsp; '+c[1].toFixed(3)+'</p>').join('')+btn('Save to board','save(draft)')\n"
" if(m=='live')html='<small id=metric></small><h2><strong id=value>—</strong> kg</h2><p id=detail></p>'+btn('Show total','selectCell(-1)','')+btn('Zero empty platform','zero()','')+btn('Recalibrate all cells','go(&quot;mass&quot;)')\n"
" if(m=='waiting')html='<h2>Connecting to HiveScale…</h2>'\n"
" if(cfg.length&&m!='live')html+=btn('Cancel calibration','dashboard()','')\n"
" $('panel').innerHTML=html;draw()\n"
"}\n"
"function start(){mass=Number($('kg').value);if(!Number.isFinite(mass)||mass<.001||mass>100000)return msg('Enter a positive reference in kg (minimum 0.001).');draft=[];i=0;resetCell()}\n"
"function resetCell(){trials=[];go('empty')}\n"
"function sample(a){\n"
" last=Date.now()\n"
" if(a.length!=4||!a.every(Number.isFinite)){buf=[];msg('Check HX711 connections. Missing or saturated cell.');draw();return}\n"
" buf.push(a);if(buf.length>10)buf.shift()\n"
" draw()\n"
"}\n"
"function values(){return [0,1,2,3].map(j=>mean(buf.map(a=>a[j])))}\n"
"function stable(j){let a=buf.map(r=>r[j]);return Math.max(...a)-Math.min(...a)}\n"
"function capture(){\n"
" if(buf.length<10||Date.now()-last>1500)return msg('Wait for 10 fresh readings.')\n"
" let x=values()[i],d=x-base,ref=trials[0]?.f*mass\n"
" if(stable(i)>Math.max(500,Math.abs(ref||0)*.02))return msg('Reading is moving. Let it settle.')\n"
" if(mode=='place'){\n"
" if(Math.abs(d)<Math.max(30,stable(i)*5)||ref&&Math.abs(d/ref-1)>.1)return msg('Check the mass and placement. Signal is weak or inconsistent.')\n"
" trials.push({z:base,f:d/mass});go('remove')\n"
" }else{\n"
" if(mode=='remove'&&Math.abs(d)>Math.abs(ref)*.05)return msg('Remove the weight fully before continuing.')\n"
" if(trials.length==10){draft.push([mean(trials.map(t=>t.z)),mean(trials.map(t=>t.f))]);i++;if(i==4)return go('review');return resetCell()}\n"
" base=x;go('place')\n"
" }\n"
"}\n"
"function selectCell(j){if(mode=='live'){selected=j;draw();chart()}}\n"
"function weights(){if(!buf.length||Date.now()-last>1500||cfg.length!=4)return null;let a=values().map((x,j)=>(x-cfg[j][0])/cfg[j][1]);return [...a,a.reduce((x,y)=>x+y)]}\n"
"let prev=''\n"
"function draw(){\n"
" let live=mode=='live',w=live&&weights(),s=''\n"
" names.forEach((name,j)=>{\n"
" let x=j<2?132:388,y=j%2?254:98,on=live?selected==j:['empty','place','remove'].includes(mode)&&i==j\n"
" s+='<g transform=\"translate('+x+' '+y+')\" '+(live?'role=\"button\" tabindex=\"0\" onclick=\"selectCell('+j+')\" onkeydown=\"if(event.key===&quot;Enter&quot;)selectCell('+j+')\"':'')+'><rect x=\"-62\" y=\"-32\" width=\"124\" height=\"64\" rx=\"12\" fill=\"'+(on?'#ffbd40':'#fff')+'\" stroke=\"#cbd6c9\"/><text text-anchor=\"middle\" fill=\"#173b32\"><tspan y=\"-7\" font-size=\"13\">C'+(j+1)+' · '+name+'</tspan><tspan x=\"0\" y=\"16\" font-weight=\"bold\" font-size=\"17\">'+(w?w[j].toFixed(3)+' kg':on?'Active':live?'—':'●')+'</tspan></text></g>'\n"
" })\n"
" if(prev!=s){$('pads').innerHTML=s;prev=s}\n"
" $('caption').textContent=live?'Select a cell to inspect its weight.':'Two sensors on each side rail'\n"
" if($('raw'))$('raw').textContent=buf.length?'Raw counts · '+Math.round(values()[i])+' ('+buf.length+'/10)':'Waiting for readings…'\n"
" if(live){\n"
" $('metric').textContent=selected<0?'Total hive weight':'C'+(selected+1)+' · '+names[selected]\n"
" $('value').textContent=w?w[selected<0?4:selected].toFixed(3):'—'\n"
" $('detail').textContent=!w?'Waiting for all four sensors…':selected<0?'Sum of four load cells':Math.abs(w[4])>.01?(100*w[selected]/w[4]).toFixed(1)+'% of total weight':'Total near zero'\n"
" }\n"
"}\n"
"function chart(){\n"
" let a=historyData.map(v=>v[selected<0?4:selected]),lo=Math.min(...a),hi=Math.max(...a)\n"
" $('series').textContent=selected<0?'Total weight trend':'Cell '+(selected+1)+' trend'\n"
" $('plot').innerHTML='<path d=\"M0 10H600M0 60H600M0 110H600\" stroke=\"#dce4df\"/><polyline points=\"'+a.map((v,k)=>k*600/Math.max(1,a.length-1)+','+(60-95*(v-(hi+lo)/2)/Math.max(.01,hi-lo))).join(' ')+'\" fill=\"none\" stroke=\"#198268\" stroke-width=\"3\" vector-effect=\"non-scaling-stroke\"/>'\n"
" $('range').innerHTML=a.length?'<span>Min '+lo.toFixed(3)+' kg</span><span>Max '+hi.toFixed(3)+' kg</span>':'Collecting readings…'\n"
"}\n"
"setInterval(()=>{\n"
" draw()\n"
" if(mode=='live'){let w=weights();if(w){historyData.push(w);if(historyData.length>60)historyData.shift()}chart()}\n"
"\n"
"},1000)\n"
"function dashboard(){selected=-1;historyData=[];go('live');chart()}\n"
"let revision=null,seq=-1,busy=false\n"
"async function request(path,options={}){\n"
" const ac=new AbortController(),id=setTimeout(()=>ac.abort(),3500)\n"
" try{\n"
"  const r=await fetch(path,{...options,cache:'no-store',signal:ac.signal})\n"
"  if(!r.ok)throw Error(await r.text())\n"
"  return await r.json()\n"
" }finally{clearTimeout(id)}\n"
"}\n"
"async function save(c){\n"
" if(busy)return\n"
" busy=true;msg('Saving…')\n"
" try{\n"
"  const data=await request('/save',{method:'POST',headers:{'Content-Type':'text/plain','X-Hive':'1'},body:[revision,...c.flat()].join(',')})\n"
"  revision=data.rev;cfg=data.cfg;dashboard()\n"
" }catch(e){msg('Could not confirm save. '+e.message+' Check the connection and reload to verify.')}\n"
" finally{busy=false}\n"
"}\n"
"function zero(){\n"
" if(buf.length<10||Date.now()-last>1500||cfg.some((c,j)=>stable(j)>Math.abs(c[1])*.05))return msg('Wait for stable readings from all four cells.')\n"
" if(confirm('Is the hive removed? Set this empty frame to zero?'))save(values().map((v,j)=>[v,cfg[j][1]]))\n"
"}\n"
"async function poll(){\n"
" try{\n"
"  if(busy)return\n"
"  const d=await request('/data')\n"
"  if(busy)return\n"
"  if(revision!==d.rev){\n"
"   revision=d.rev;cfg=d.cfg;seq=-1\n"
"   if(cfg.length)dashboard();else go('mass')\n"
"  }\n"
"  if(d.bad.length){\n"
"   buf=[];draw();$('status').textContent='Check '+d.bad.join(', ');return\n"
"  }\n"
"  $('status').textContent='● Wi-Fi connected'\n"
"  if(seq!==d.seq){seq=d.seq;sample(d.raw)}\n"
" }catch(e){buf=[];draw();$('status').textContent='Offline · retrying'}\n"
" finally{setTimeout(poll,170)}\n"
"}\n"
"go('waiting');poll()\n"
"</script></html>\n";

bool validCalibration(const Calibration &item) {
  for (int i=0; i<4; ++i) {
    float z=item.pair[i][0], f=item.pair[i][1];
    if (!isfinite(z) || fabs(z)>=8388607 || !isfinite(f) || f==0) return false;
  }
  return item.revision!=0;
}

void readCells() {
  for (int i=0; i<4; ++i) {
    if (!scales[i].is_ready()) continue;
    readings[i]=scales[i].read();
    seen[i]=millis();
    freshMask |= 1U<<i;
  }
  if (freshMask==15) { ++sequenceNo; freshMask=0; }
}

void sendState() {
  String out;
  out.reserve(320);
  out="{\"rev\":";
  out+=String(cal.revision);
  out+=",\"cfg\":[";
  if (cal.revision) for (int i=0; i<4; ++i) {
    if (i) out+=',';
    out+='['; out+=String(cal.pair[i][0],4); out+=',';
    out+=String(cal.pair[i][1],7); out+=']';
  }
  out+="],\"seq\":"; out+=String(sequenceNo);
  out+=",\"raw\":[";
  for (int i=0; i<4; ++i) {
    if (i) out+=',';
    out+=String(readings[i]);
  }
  out+="],\"bad\":[";
  bool first=true;
  for (int i=0; i<4; ++i) {
    if (!seen[i] || millis()-seen[i]>750 || labs(readings[i])>=8388607) {
      if (!first) out+=',';
      first=false;
      out+="\"C"; out+=String(i+1); out+='"';
    }
  }
  out+="]}";
  server.sendHeader("Cache-Control","no-store");
  server.send(200,"application/json",out);
}

void saveCalibration() {
  if (server.header("X-Hive")!="1") {server.send(403,"text/plain","Invalid request"); return;}
  String body=server.arg("plain");
  const char *p=body.c_str();
  char *end;
  unsigned long rev=strtoul(p,&end,10);
  if (p==end || *end!=',' || rev!=cal.revision) {
    server.send(409,"text/plain","Settings changed."); return;
  }
  Calibration next={};
  next.revision=cal.revision+1;
  for (int i=0; i<8; ++i) {
    p=end+1;
    next.pair[i/2][i%2]=strtof(p,&end);
    if (end==p || *end!=(i==7?'\0':',')) {
      server.send(400,"text/plain","Invalid values."); return;
    }
  }
  if (!validCalibration(next)) {server.send(400,"text/plain","Invalid calibration."); return;}
  if (!storageOK || prefs.putBytes("wifiCal",&next,sizeof(next))!=sizeof(next)) {
    server.send(500,"text/plain","Storage error."); return;
  }
  cal=next;
  sendState();
}

void setup() {
  Serial.begin(115200);
  for (int i=0; i<4; ++i) scales[i].begin(DT_PINS[i],SCK_PINS[i]);
  storageOK=prefs.begin("hive",false);
  if (!storageOK || prefs.getBytesLength("wifiCal")!=sizeof(cal) ||
      prefs.getBytes("wifiCal",&cal,sizeof(cal))!=sizeof(cal) || !validCalibration(cal)) {
    cal=Calibration{};
  }
  // Never automatically tare a loaded hive on boot.
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(ssid,password);
  const char* keys[]={"X-Hive"};
  server.collectHeaders(keys,1);
  server.on("/",HTTP_GET,[](){server.send_P(200,"text/html; charset=utf-8",INDEX_HTML);});
  server.on("/data",HTTP_GET,sendState);
  server.on("/save",HTTP_POST,saveCalibration);
}

void loop() {
  static bool online=false;
  static uint32_t retryAt=0, printed=0;
  readCells();
  if (WiFi.status()==WL_CONNECTED) {
    if (!online) {server.begin(); online=true; printed=millis()-30000UL;}
    if (millis()-printed>=30000UL) {
      Serial.print("HiveScale http://"); Serial.println(WiFi.localIP());
      printed=millis();
    }
    server.handleClient();
  } else {
    if (online) {server.stop(); online=false; retryAt=millis();}
    if (millis()-retryAt>=20000UL) {
      Serial.println("Joining Wi-Fi. Check ssid and password if this repeats.");
      WiFi.reconnect(); retryAt=millis();
    }
  }
  delay(1);
}
