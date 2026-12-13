const fs=require('fs'),assert=require('assert'),nodes={}
global.document={getElementById:id=>nodes[id]??={}}
global.setInterval=()=>{}
eval(fs.readFileSync('dist/index.html','utf8').split('<script>')[1].split('</script>')[0]+ `
line('CFG');$('kg').value=2;start()
function feed(d){for(let k=0;k<10;k++)line('RAW,'+fake.map((f,j)=>10000+(i==j?d*f:0)).join(','));capture()}
for(let j=0;j<4;j++){
 feed(0)
 for(let n=0;n<10;n++){assert.equal(mode,'place');feed(2);assert.equal(mode,'remove');feed(2);assert.equal(mode,'remove');feed(0)}
}
assert.equal(mode,'review');assert.deepEqual(draft.map(c=>c[1]),fake)
line('CFG,'+draft.flat().join(','));line('RAW,'+fake.map(f=>10000+f*3).join(','));assert.equal(weights()[4],12);line('RAW,ERR,0,0,0');assert.equal(weights(),null)
`)
