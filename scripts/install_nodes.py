"""Install source-verified packs and their declared requirements in the image."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

root=Path(os.environ['COMFYUI_ROOT'])/'custom_nodes'
pins={'facebookresearch/sam2':'2b90b9f5ceec907a1c18123530e92e794ad901a4','ltdrdata/img2texture':'d6159abea44a0b2cf77454d3d46962c8b21eb9d3','ltdrdata/ffmpy':'f000737698b387ffaeab7cd871b0e9185811230d','ltdrdata/cstr':'0520c29a18a7a869a6e5983861d6f7a4c86f8e9b'}
with tempfile.TemporaryDirectory() as tmp:
    work=Path(tmp)
    constraint=work/'constraints.txt'
    constraint.write_text('torch==2.9.1\ntorchvision==0.24.1\ntorchaudio==2.9.1\n')
    requirements=set()
    for p in json.loads(Path('/tmp/providers.json').read_text()):
        archive=work/'node.zip'
        subprocess.run(['curl','-fsSL','--retry','3',p['url'],'-o',archive],check=True)
        with archive.open('rb') as f:
            assert hashlib.file_digest(f,'sha256').hexdigest()==p['sha256'],p['package']
        tree=work/p['package']
        with ZipFile(archive) as z:z.extractall(tree)
        source=tree if (tree/'__init__.py').exists() else next(i for i in tree.iterdir() if (i/'__init__.py').is_file())
        dest=root/p['package']
        shutil.move(source,dest)
        if p['package']=='seedvr2_videoupscaler':
            for name,size,expected in [('pos_emb.pt',595100,'b34aa38d9d875614daedc6f4c37520d5db588439'),('neg_emb.pt',656540,'2e76fecf78f51104a09ca9473e92903606f8230d')]:
                data=(dest/name).read_bytes()
                assert len(data)==size and hashlib.sha1(f'blob {size}\0'.encode()+data).hexdigest()==expected
        req=dest/'requirements.txt'
        for line in req.read_text(encoding='utf-8-sig').splitlines() if req.exists() else []:
            line=line.strip()
            if not line or line.startswith('#'):continue
            for repo,rev in pins.items():
                if line.rstrip('/').removesuffix('.git')=='git+https://github.com/'+repo:
                    line+='@'+rev
            requirements.add(line)
    requirements.add('onnxruntime')
    sam=next(r for r in requirements if 'facebookresearch/sam2' in r)
    subprocess.run([sys.executable,'-m','pip','install','--no-build-isolation','--no-deps',sam],check=True,env={**os.environ,'SAM2_BUILD_CUDA':'0'})
    requirements.remove(sam)
    requirements.add('sam-2=='+__import__('importlib.metadata',fromlist=['version']).version('SAM-2'))
    merged=work/'requirements.txt'
    merged.write_text('\n'.join(sorted(requirements))+'\n')
    subprocess.run([sys.executable,'-m','pip','install','--no-compile','-c',constraint,'-r',merged],check=True,env={**os.environ,'SAM2_BUILD_CUDA':'0','PIP_CONSTRAINT':str(constraint)})

