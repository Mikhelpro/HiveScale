"""Run from any directory with Python 3. No external dependencies."""
from pathlib import Path
import hashlib,json
root=Path(__file__).resolve().parent
for row in (root/'SHA256SUMS').read_text().splitlines():
    digest,name=row.split('  ',1)
    if hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest:
        raise SystemExit('Changed file: '+name)
ino=(root/'baseline/HiveScale_Debug/HiveScale_Debug.ino').read_text()
html=ino.split('const char INDEX_HTML[] PROGMEM =\n',1)[1].split(';\n\n',1)[0]
assert ''.join(json.loads(line) for line in html.splitlines())==(root/'baseline/debug.html').read_text()
event=json.loads((root/'contracts/telemetry.example.json').read_text())
assert len(event['cell_g'])==4 and sum(event['cell_g'])==event['gross_g']==32000
print('PASS: reference hashes, embedded page and sample mass')
