const fs=require('fs'),assert=require('assert'),nodes={}
global.document={getElementById:id=>nodes[id]??={}}
global.setInterval=()=>{}
let d={rev:0,cfg:[],bad:[],seq:1,raw:[10000,10000,10000,10000]}
global.fetch=async (url,o)=>{
 if(url=='/save'){assert.equal(o.body,'0,10000,12000,10000,-13000,10000,14500,10000,11200');d.rev=1;d.cfg=[12000,-13000,14500,11200].map(f=>[10000,f])}
 return {ok:true,json:async()=>d}
}
eval('(async()=>{'+fs.readFileSync('web.html','utf8').split('<script>')[1].split('</script>')[0].replace("go('waiting');poll()","go('waiting');await poll()")+ `
assert.equal(mode,'mass');$('kg').value=2;start()
function feed(n){for(let k=0;k<10;k++)sample([12000,-13000,14500,11200].map((f,j)=>10000+(i===j?n*f:0)));capture()}
for(let j=0;j<4;j++){
 feed(0)
 for(let k=0;k<10;k++){feed(2);feed(2);assert.equal(mode,'remove');feed(0)}
}
assert.equal(mode,'review');await save(draft);assert.equal(mode,'live');revision=null;await poll();assert.equal(mode,'live');for(let k=0;k<10;k++)sample([46000,-29000,53500,43600]);assert.equal(weights()[4],12);d.bad=[1];await poll();assert.equal(weights(),null);console.log('PASS');process.exit(0)
})()`)
