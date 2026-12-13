const $=id=>document.getElementById(id),names=['Left rear','Left front','Right rear','Right front']
let d=null,received=0,selected=-1,code='',view='',historyData=[],prev='',busy=false
const online=()=>d&&Date.now()-received<1500
const calibrating=()=>d&&['empty','place','remove'].includes(d.cal.mode)
const kg=g=>g==null?'—':(g/1000).toFixed(3)

// SHA-256 and HMAC: crypto.subtle is not available on a plain http page.
function sha(bytes){
 const K=[],H=[],w=[];let p=2
 for(;K.length<64;p++){let prime=true;for(let q=2;q*q<=p;q++)if(p%q==0)prime=false;if(!prime)continue;const frac=x=>(x-Math.floor(x))*4294967296|0;if(H.length<8)H.push(frac(Math.sqrt(p)));K.push(frac(Math.cbrt(p)))}
 const r=(x,n)=>x>>>n|x<<32-n,m=[...bytes,128];while(m.length%64!=56)m.push(0)
 const bits=bytes.length*8;m.push(0,0,0,0,bits>>>24,bits>>>16&255,bits>>>8&255,bits&255)
 for(let o=0;o<m.length;o+=64){
  for(let t=0;t<64;t++)w[t]=t<16?m[o+4*t]<<24|m[o+4*t+1]<<16|m[o+4*t+2]<<8|m[o+4*t+3]:w[t-16]+(r(w[t-15],7)^r(w[t-15],18)^w[t-15]>>>3)+w[t-7]+(r(w[t-2],17)^r(w[t-2],19)^w[t-2]>>>10)|0
  let s=[...H]
  for(let t=0;t<64;t++){
   const a=s[7]+(r(s[4],6)^r(s[4],11)^r(s[4],25))+(s[4]&s[5]^~s[4]&s[6])+K[t]+w[t]|0,b=(r(s[0],2)^r(s[0],13)^r(s[0],22))+(s[0]&s[1]^s[0]&s[2]^s[1]&s[2])|0
   s=[a+b|0,s[0],s[1],s[2],s[3]+a|0,s[4],s[5],s[6]]
  }
  s.forEach((x,k)=>H[k]=H[k]+x|0)
 }
 return H.flatMap(x=>[x>>>24,x>>>16&255,x>>>8&255,x&255])
}
const hex=a=>a.map(x=>x.toString(16).padStart(2,'0')).join(''),text=s=>[...new TextEncoder().encode(s)]
function hmac(key,message){let k=text(key);if(k.length>64)k=sha(k);while(k.length<64)k.push(0);return hex(sha([...k.map(x=>x^0x5c),...sha([...k.map(x=>x^0x36),...text(message)])]))}

function msg(s=''){$('note').textContent=s}
function btn(label,fn,style='primary',id=''){return '<button '+(id?'id='+id+' ':'')+'class="'+style+'" onclick="'+fn+'">'+label+'</button>'}

async function act(action){
 if(busy)return
 if(!d||!d.window)return msg('Press the setup button on the board first. It allows changes for ten minutes.')
 if(!code){
  code=(prompt('Setup code from the label of this scale')||'').toUpperCase().replace(/[^0-9A-Z]/g,'')
  if(!code)return
 }
 busy=true;msg('Saving…')
 try{
  const proof=hmac(hex(sha(text('hivescale-pair-v1|'+code))),d.nonce+'\n'+action)
  const r=await fetch('/do',{method:'POST',headers:{'Content-Type':'text/plain','X-Hive-Proof':proof},body:action}),t=await r.text()
  if(r.status==403)code=''
  msg(r.ok?'':t);await load()
 }catch(e){msg('Could not confirm. Check the connection and look at the current values before trying again.')}
 finally{busy=false}
}
function start(){const m=Number($('kg').value);if(!(m>=.001&&m<=100000))return msg('Enter a positive reference in kg (minimum 0.001).');act('start '+m)}
function zero(){if(confirm('Is the hive removed? Set this empty frame to zero?'))act('zero')}
function save(){if(confirm('Replace the calibration stored on this board?'))act('save '+d.rev)}

function panel(){
 const c=d.cal,i=c.cell,m=c.mode
 $('heading').textContent=m!='idle'?'Calibrate your scale':view=='mass'||!d.rev?'Set up your hive scale':'Hive weight'
 let html=''
 if(m=='idle'&&(view=='mass'||!d.rev))html='<small>Preparation</small><h2>Start calibration</h2><p>Four cells · 10 placements each. The board keeps the progress, so you may close this page.</p><p>Remove the hive. Each sensor must support the full test mass by itself. A shared platform can give incorrect factors.</p><label for=kg>Known weight (kg)</label><input type=number min=.001 step=.001 id=kg value=2>'+btn('Start with cell 1 →','start()')+(d.rev?btn('Back','view=&quot;&quot;;draw()',''):'')
 else if(calibrating()){
  html='<small>Cell '+(i+1)+' of 4 · '+names[i]+'</small><h2>'+({empty:'Clear the sensor',place:'Place '+c.mass+' kg',remove:'Remove the weight'})[m]+'</h2><p>Use only C'+(i+1)+'. '+(m=='place'?'Center the weight and let it settle.':'Leave the sensor unloaded and let it settle.')+'</p><progress value="'+(10*i+c.trials)+'" max=40></progress><p>'+c.trials+' / 10 placements recorded on C'+(i+1)+'</p><div id=raw></div>'
  html+=btn(m=='place'?'Record placement '+(c.trials+1):m=='empty'?'Capture zero':'Confirm removal','act(&quot;capture&quot;)','primary','record')+btn('Restart this cell','act(&quot;restart&quot;)','')+btn('Cancel calibration','act(&quot;cancel&quot;)','')
 }else if(m=='review')html='<small>40 / 40 placements</small><h2>Calibration complete</h2><p>Mean factors in counts per kg</p>'+c.draft.map((p,j)=>'<p>C'+(j+1)+' &nbsp; '+p[1].toFixed(3)+'</p>').join('')+btn('Save to board','save()')+btn('Cancel calibration','act(&quot;cancel&quot;)','')
 else html='<small id=metric></small><h2><strong id=value>—</strong> kg</h2><p id=detail></p>'+btn('Show total','selected=-1;draw()','')+btn('Zero empty platform','zero()','')+btn('Recalibrate all cells','view=&quot;mass&quot;;draw()')
 if(prev!=html){$('panel').innerHTML=html;prev=html}
}
let pads=''
function draw(){
 const on=online(),live=d&&d.cal.mode=='idle'&&d.rev&&view!='mass'
 if(d)panel()
 let s=''
 names.forEach((name,j)=>{
  const x=j<2?132:388,y=j%2?254:98,active=live?selected==j:calibrating()&&d.cal.cell==j
  s+='<g transform="translate('+x+' '+y+')" '+(live?'role="button" tabindex="0" onclick="selected='+j+';draw()" onkeydown="if(event.key===&quot;Enter&quot;){selected='+j+';draw()}"':'')+'><rect x="-62" y="-32" width="124" height="64" rx="12" fill="'+(active?'#ffbd40':'#fff')+'" stroke="#cbd6c9"/><text text-anchor="middle" fill="#173b32"><tspan y="-7" font-size="13">C'+(j+1)+' · '+name+'</tspan><tspan x="0" y="16" font-weight="bold" font-size="17">'+(live&&on?kg(d.g[j])+(d.g[j]==null?'':' kg'):active?'Active':live?'—':'●')+'</tspan></text></g>'
 })
 if(pads!=s){$('pads').innerHTML=s;pads=s}
 $('trend').hidden=!live
 $('caption').textContent=live?'Select a cell to inspect its weight.':'Two sensors on each side rail'
 $('status').textContent=!on?'Offline · retrying':d.faults.some(Boolean)?'Check '+d.faults.map((v,j)=>v?'C'+(j+1):'').filter(Boolean).join(', '):d.mqtt?'● Cloud connected':'● Wi-Fi connected, cloud offline'
 $('link').textContent=on?'Live · HX711':'Waiting for board'
 $('cells').innerHTML=names.map((n,j)=>{
  const error=on?d.faults[j]:'No connection',has=on&&d.count[j]
  return '<div class="cell '+(error?'fault ':'')+(calibrating()&&d.cal.cell==j?'active':'')+'"><small>C'+(j+1)+' · '+n+'</small><b>'+(has?d.raw[j]:'—')+'</b>'+(error||'Receiving')+'<br>Samples '+(on?d.count[j]:'—')+' · Age '+(has?d.age[j]+' ms':'—')+'<br>DT D'+(3+j*2)+' · SCK D'+(2+j*2)+'</div>'
 }).join('')
 $('hint').textContent=!on?'Check Wi-Fi and board power.':d.faults.some(Boolean)?'No data or stale readings? Check HX711 power, common ground, DT/SCK and Arduino pin numbering. Saturated? Check the bridge wiring and remove excess load.':'All four channels are reporting.'
 if(!d)return
 $('device').textContent=[d.id||'No device identity',d.fw,'calibration '+d.rev,'empty hive '+(d.tare.version?kg(d.tare.mass_g)+' kg (version '+d.tare.version+')':'not measured'),d.clock?'clock set':'clock not set',d.queue+' records waiting',d.window?'changes allowed for '+Math.ceil(d.window/60)+' min':'changes locked'].join(' · ')
 if(calibrating()&&$('raw')){
  const why=on?d.cal.reason:'Waiting for the board'
  $('raw').textContent=(why||'10/10 · Ready. Tap the button below.')+(d.cal.n?' · Mean '+d.cal.mean:'')
  $('record').disabled=!!why
 }
 if(live){
  const t=on?d.gross:null
  $('metric').textContent=selected<0?'Total hive weight':'C'+(selected+1)+' · '+names[selected]
  $('value').textContent=on?kg(selected<0?t:d.g[selected]):'—'
  $('detail').textContent=t==null?'Waiting for all four sensors…':selected<0?'Sum of four load cells, before subtracting the empty hive':Math.abs(t)>10?(100*d.g[selected]/t).toFixed(1)+'% of total weight':'Total near zero'
 }
}
function chart(){
 const a=historyData.map(v=>v[selected<0?4:selected]),lo=Math.min(...a),hi=Math.max(...a)
 $('series').textContent=selected<0?'Total weight trend':'Cell '+(selected+1)+' trend'
 $('plot').innerHTML='<path d="M0 10H600M0 60H600M0 110H600" stroke="#dce4df"/><polyline points="'+a.map((v,k)=>k*600/Math.max(1,a.length-1)+','+(60-95*(v-(hi+lo)/2)/Math.max(10,hi-lo))).join(' ')+'" fill="none" stroke="#198268" stroke-width="3" vector-effect="non-scaling-stroke"/>'
 $('range').innerHTML=a.length?'<span>Min '+kg(lo)+' kg</span><span>Max '+kg(hi)+' kg</span>':'Collecting readings…'
}
async function load(){
 const ac=new AbortController(),id=setTimeout(()=>ac.abort(),3500)
 try{const r=await fetch('/data',{cache:'no-store',signal:ac.signal});d=await r.json();received=Date.now()
  if(d.cal.mode!='idle')view=''
 }catch(e){}finally{clearTimeout(id);draw()}
}
async function poll(){await load();setTimeout(poll,300)}
setInterval(()=>{if(online()&&d.gross!=null){historyData.push([...d.g,d.gross]);if(historyData.length>60)historyData.shift()}chart()},1000)
poll()
