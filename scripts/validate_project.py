from pathlib import Path
import ast
import hashlib
import json
import re

root=Path(__file__).resolve().parents[1]
workflow=(root/'workflows/Original.json').read_bytes()
assert hashlib.sha256(workflow).hexdigest()=='29cdf8a4e8ebbd5e2959632fece63ca4f543dfdd878d6cf381438f20a1bb44fb'
graph=json.loads((root/'workflows/Krea2-Lite.json').read_bytes())
nodes=json.loads((root/'manifest/nodes.json').read_text())
assert len(nodes)==sum(len(g['nodes']) for g in [graph,*graph['definitions']['subgraphs']])==129
assets=json.loads((root/'manifest/assets.json').read_text())
byid={n['id']:n for g in [graph,*graph['definitions']['subgraphs']] for n in g['nodes']}
for a in assets:
    assert a['bytes']>0 and re.fullmatch('[a-f0-9]{64}',a['sha256'])
    assert all(x.startswith('https://') for x in a['urls'])
    if a['node']!=21:assert a['destination'].split('/',1)[1]==byid[a['node']]['widgets_values'][0].replace(chr(92),'/')
assert byid[21]['widgets_values'][2]['on'] is False
assert [re.search(r'models/(\d+)',a['urls'][0]).group(1) for a in assets if a['node']==21]==['3431552','3075606','3481276','3470538','3474686']
providers=json.loads((root/'manifest/providers.json').read_text())
assert {p['package'] for p in providers}=={n['package'] for n in nodes}-{'comfy-core'}
docker=(root/'Dockerfile').read_text()
for line in docker.splitlines():
    if line.startswith('COPY ') and '--from=' not in line:assert (root/line.split()[-2]).is_file(),line
    for name in re.findall(r'source=((?:scripts|manifest)/[^, ]+)',line):assert (root/name).is_file(),name
for p in (root/'scripts').glob('*.py'):ast.parse(p.read_text(encoding='utf-8'))
for p in ['.gitattributes','.dockerignore','.github/workflows/build.yml','start.sh','README.md']:assert (root/p).is_file()
assert 'workflows/Original.json -text' in (root/'.gitattributes').read_text()
assert b'\r' not in (root/'start.sh').read_bytes()
print('PASS: original bytes, graph/asset/provider reconciliation, source references, Python syntax and shell line endings')


links={l[0]:l for l in graph['links']}
canvas={n['id']:n for n in graph['nodes']}
for k,(_,a,ao,b,bi,t) in links.items():
    assert k in canvas[a]['outputs'][ao]['links'] and canvas[b]['inputs'][bi]['link']==k,k
assert canvas[158]['mode']==0 and canvas[158]['type']=='SaveImage'
assert all(i not in canvas for i in (110,156))
assert {(l[1],l[3]) for l in links.values()} >= {(91,188),(187,188),(188,189),(189,84),(85,158)}
assert canvas[84]['widgets_values']==canvas[85]['widgets_values']==['FINAL_IMG']
assert canvas[189]['widgets_values']==['lanczos',0.5]
