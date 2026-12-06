import json
import os
from pathlib import Path
from urllib.request import urlopen

def check(nodes):
    assets=json.loads(Path('/usr/local/share/runpod/assets.json').read_text())
    root=Path(os.environ['COMFYUI_ROOT'])
    with urlopen('http://127.0.0.1:8188/rgthree/api/loras',timeout=8) as r:
        entries=json.load(r)
    if isinstance(entries,dict):entries=entries.get('data',[])
    optional=root/'.model-staging/character-selection.json'
    if optional.is_file():assets.append({'node':21,'destination':json.loads(optional.read_text())})
    for a in assets:
        value=a['destination'].split('/',1)[1]
        if a['node']==21:options=entries
        else:
            typ,slot={2:('UNETLoader','unet_name'),6:('CLIPLoader','clip_name'),5:('VAELoader','vae_name'),187:('UpscaleModelLoader','model_name')}[a['node']]
            spec=nodes[typ]['input']['required'][slot]
            options=spec[0] if isinstance(spec[0],list) else spec[1]['options']
        if value not in options:raise RuntimeError(f"Node #{a['node']} cannot select {value}")
    return True

