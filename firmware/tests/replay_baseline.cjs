// Runs the untouched baseline calibration code on the steps from stdin and prints the same lines as `core_test replay`.
const fs = require('fs'), path = require('path'), nodes = {}
global.document = { getElementById: id => nodes[id] ??= {} }
global.setInterval = () => {}
const html = fs.readFileSync(path.join(__dirname, '../../baseline/debug.html'), 'utf8')
const steps = fs.readFileSync(0, 'utf8').trim().split('\n')
eval(html.split('<script>')[1].split('</script>')[0].replace("go('waiting');poll()", '') + `
device = { count: [1, 1, 1, 1], age: [0, 0, 0, 0], raw: [0, 0, 0, 0] }; received = Infinity; faults = ['', '', '', '']
$('kg').value = 2; mode = 'mass'; start()
for (const step of steps) {
  if (step[0] === 's') { const raw = Number(step.slice(2)); sample([raw, raw, raw, raw]); continue }
  const before = epoch; received = Date.now(); capture()
  console.log([epoch !== before ? 1 : 0, mode, i, trials.length].join(' '))
}
if (mode === 'review') for (const p of draft) console.log(Math.fround(p[0]).toFixed(3), Math.fround(p[1]).toFixed(3))
`)
