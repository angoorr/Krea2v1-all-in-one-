"""Concurrent, byte-resumable installation. All transfer state stays outside models/."""
import asyncio
import contextlib
import hashlib
import json
import os
from pathlib import Path
import random
import re
import time
from urllib.parse import quote, unquote, urljoin, urlsplit

import aiohttp

WINDOW = 25
RATE = 2_000_000
INTERVAL = 5
RETRIES = 9
CHUNK = 256 * 1024

def pieces(n):
    return 1 + (n > 400_000_000) + (n > 1_000_000_000) + (n > 8_000_000_000)

def log(msg):
    print(msg, flush=True)

def headers_for(url):
    host = urlsplit(url).netloc
    key = {'huggingface.co':'HF_TOKEN','civitai.com':'CIVITAI_TOKEN','civitai.red':'CIVITAI_TOKEN'}.get(host)
    token = os.environ.get(key, '').strip() if key else ''
    return {'Authorization':'Bearer '+token} if token else {}

@contextlib.asynccontextmanager
async def response(client, url, start, end):
    for _ in range(9):
        if urlsplit(url).scheme != 'https' and not (client is not None and urlsplit(url).hostname=='127.0.0.1'):
            raise ValueError('HTTPS source required')
        async with client.get(url,headers={**headers_for(url),'Range':f'bytes={start}-{end}','Accept-Encoding':'identity'},allow_redirects=False) as r:
            if r.status in (301,302,303,307,308):
                url=urljoin(url,r.headers['Location'])
                continue
            if r.status in (429,503):
                delay=r.headers.get('Retry-After','1')
                await asyncio.sleep(min(30,int(delay)) if delay.isdigit() else 2)
            if r.status==401 and urlsplit(url).netloc in ('civitai.com','civitai.red'):
                raise OSError('HTTP 401: check CIVITAI_TOKEN secret binding and access to the requested file ID')
            if r.status!=206 or r.headers.get('Content-Encoding','identity')!='identity':
                raise OSError(f'expected identity-encoded HTTP 206, received {r.status}')
            yield r
            return
    raise OSError('redirect limit')

class InstallIssue(ValueError):
    """Operator-facing message containing no credentials or request URLs."""


async def character(client):
    url=os.getenv('CHARACTER_LORA_URL','').strip()
    if not url:return
    try:
        u=urlsplit(url)
    except ValueError:
        raise InstallIssue('CHARACTER_LORA_URL must be a valid HTTPS file URL') from None
    name=os.getenv('CHARACTER_LORA_FILENAME') or unquote(u.path.rsplit('/',1)[-1])
    if not re.fullmatch(r'[\w-][\w .-]{0,180}\.safetensors',name) or u.scheme!='https' or u.username or u.password:
        raise InstallIssue('Check CHARACTER_LORA_URL (plain HTTPS URL) and CHARACTER_LORA_FILENAME (plain .safetensors basename, or unset)')
    digest=os.getenv('CHARACTER_LORA_SHA256','').lower()
    size=None
    if u.netloc=='huggingface.co':
        m=re.fullmatch(r'/([^/]+/[^/]+)/(?:resolve|blob)/([^/]+)/(.+)',u.path)
        if not m:raise InstallIssue('Use an HF file URL containing /resolve/REVISION/filename.safetensors')
        repo,rev,path=m.groups()
        token=os.environ.get('HF_TOKEN','').strip()
        if token.startswith('{{'):
            raise InstallIssue('HF_TOKEN is an unresolved RunPod secret reference')
        # Read identity directly from the file endpoint when available. This also
        # avoids requiring a repository-wide listing for a private file.
        direct=f'https://huggingface.co/{repo}/resolve/{rev}/{path}'
        commit=actual=None
        async with client.head(direct,headers=headers_for(direct),allow_redirects=False) as r:
            if r.status in (200,301,302,303,307,308):
                commit=r.headers.get('X-Repo-Commit','')
                actual=r.headers.get('X-Linked-Etag','').strip('"').lower()
                total=r.headers.get('X-Linked-Size','')
                size=int(total) if total.isdecimal() else None
        if not (commit and re.fullmatch('[a-f0-9]{40}',commit) and actual and re.fullmatch('[a-f0-9]{64}',actual) and size):
            api='https://huggingface.co/api/models/'+repo+'/revision/'+rev+'?blobs=true'
            async with client.get(api,headers=headers_for(api),allow_redirects=False) as r:
                if r.status!=200:
                    hint='check the repo, revision and HF_TOKEN read permission' if r.status in (401,403,404) else 'check HF availability and the repository revision'
                    raise InstallIssue(f'Character identity lookup HTTP {r.status}: {hint}')
                data=await r.json()
            entry=next((f for f in data.get('siblings',[]) if f.get('rfilename')==unquote(path)),None)
            if not entry:raise InstallIssue('Character file path was not found at the requested HF revision')
            actual=(entry.get('lfs') or {}).get('sha256','')
            commit=data.get('sha','');size=entry.get('size')
            if not (re.fullmatch('[a-f0-9]{40}',commit) and re.fullmatch('[a-f0-9]{64}',actual) and isinstance(size,int) and size>0):
                raise InstallIssue('HF metadata did not provide the commit, file size and LFS SHA-256 needed for verification')
        if digest and digest!=actual:raise InstallIssue('CHARACTER_LORA_SHA256 conflicts with the HF file digest')
        digest=actual
        url=f"https://huggingface.co/{repo}/resolve/{commit}/{path}"
    if not re.fullmatch('[a-f0-9]{64}',digest):raise InstallIssue('A non-HF URL needs CHARACTER_LORA_SHA256; for HF use a huggingface.co file URL')
    return dict(destination='loras/character/'+name,bytes=size,sha256=digest,urls=[url])

async def move_piece(client, a, target, start, end, index, sources, offsets):
    received=target.stat().st_size if target.exists() else 0
    if received>end-start+1:raise ValueError('Oversize retained piece')
    offsets[index]=received
    for attempt in range(RETRIES):
        if start+received>end:return
        cursor=start+received
        try:
            async with response(client,sources[attempt%len(sources)],cursor,end) as r:
                tag=a.get("_etags",{}).get(sources[attempt%len(sources)])
                if tag and r.headers.get("ETag")!=tag:raise OSError("source validator changed")
                expected=f"bytes {cursor}-{end}/{a['bytes']}"
                if r.headers.get('Content-Range')!=expected:raise OSError('Content-Range mismatch')
                began=time.monotonic()
                baseline=received
                with target.open('ab',buffering=0) as out:
                    while start+received<=end:
                        left=WINDOW-(time.monotonic()-began)
                        if left<=0:
                            if received-baseline<RATE*WINDOW:raise TimeoutError('slow window')
                            began=time.monotonic();baseline=received;left=WINDOW
                        try:
                            block=await asyncio.wait_for(r.content.read(min(CHUNK,end-start-received+1)),left)
                        except TimeoutError:
                            if received-baseline<RATE*WINDOW:raise
                            began=time.monotonic();baseline=received
                            continue
                        if not block:raise OSError('early EOF')
                        n=out.write(block)
                        received+=n
                        offsets[index]=received
                        if n!=len(block):raise OSError('short write')
                    os.fsync(out.fileno())
                return
        except (OSError,aiohttp.ClientError,TimeoutError) as exc:
            log(f"{Path(a['destination']).name} piece {index+1} reconnect at {start+received} ({type(exc).__name__}); retaining bytes")
            if attempt+1<RETRIES:await asyncio.sleep(min(5,attempt)+random.random()/4)
    raise RuntimeError('Range retry limit; supply a same-SHA-256 range-capable mirror for '+a['destination'])

def verify(path,a):
    if not path.is_file() or path.stat().st_size!=a['bytes']:return False
    with path.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=a['sha256']:return False
    from safetensors import safe_open
    with safe_open(str(path),framework='np') as f:return bool(f.keys())

async def install(client,a,root):
    import fcntl
    dest=root/'models'/a['destination']
    dest.parent.mkdir(parents=True,exist_ok=True)
    lockdir=root/'.model-staging'/hashlib.sha256(a['destination'].encode()).hexdigest()
    lockdir.mkdir(parents=True,exist_ok=True)
    with (lockdir/'install.lock').open('ab') as lock:
        await asyncio.to_thread(fcntl.flock,lock,fcntl.LOCK_EX)
        await locked(client,a,dest,lockdir)

async def locked(client,a,dest,lockdir):
    tic=time.monotonic()
    offsets=[0]*4
    size=a.get('bytes')
    async def report():
        prev=0;last=tic
        while True:
            await asyncio.sleep(INTERVAL)
            now=time.monotonic();cur=sum(offsets)
            total=f'{size/1e6:.1f}' if size else '?'
            log(f'{dest.name}: {cur/1e6:.1f}/{total} MB, {max(0,cur-prev)/(now-last)/1e6:.1f} MB/s')
            prev=cur;last=now
    monitor=asyncio.create_task(report())
    try:
        if size and await asyncio.to_thread(verify,dest,a):
            log('Cached and verified '+dest.name);return
        sources=[]
        for url in a['urls']:
            try:
                async with response(client,url,0,0) as r:
                    m=re.fullmatch(r'bytes 0-0/(\d+)',r.headers.get('Content-Range',''))
                    if not m or (size and int(m[1])!=size) or await r.content.readexactly(1)==b'':continue
                    size=int(m[1]);sources.append(url)
                    tag=r.headers.get('ETag','')
                    if tag and not tag.startswith('W/'):
                        a.setdefault('_etags',{})[url]=tag
            except (OSError,aiohttp.ClientError,asyncio.IncompleteReadError) as e:
                reason=str(e) if type(e) is OSError else type(e).__name__
                log(f'{dest.name}: range probe at {urlsplit(url).hostname} failed ({reason})')
                continue
        if not sources:raise RuntimeError('No compatible range source for '+dest.name+'; provide a direct same-hash mirror')
        a['bytes']=size
        count=pieces(size)
        log(f'Start {dest.name}: {size} bytes, {count} pieces')
        stage=lockdir/(a['sha256']+'-'+str(size)+'-'+str(count))
        stage.mkdir(exist_ok=True)
        parts=[stage/f'piece-{i}' for i in range(count)]
        jobs=[move_piece(client,a,p,size*i//count,size*(i+1)//count-1,i,sources,offsets) for i,p in enumerate(parts)]
        statuses=await asyncio.gather(*jobs,return_exceptions=True)
        errors=[s for s in statuses if isinstance(s,Exception)]
        if errors:raise ExceptionGroup("Incomplete pieces",errors)
        def publish():
            import shutil
            candidate=parts[0]
            if count>1:
                candidate=stage/'assembled'
                with candidate.open('wb') as out:
                    for p in parts:
                        with p.open('rb') as f:shutil.copyfileobj(f,out,4*1024**2)
            if not verify(candidate,a):
                log(f'{dest.name}: SHA-256, length or Safetensors validation failed; preserving staged version')
                raise ValueError('Integrity failed; retained pieces for '+dest.name)
            os.replace(candidate,dest)
            for p in parts:p.unlink(missing_ok=True)
        await asyncio.to_thread(publish)
        log(f'Installed and verified {dest.name} ({size/1e6/(time.monotonic()-tic):.1f} MB/s average)')
    finally:
        monitor.cancel()
        with contextlib.suppress(asyncio.CancelledError):await monitor

async def main():
    root=Path(os.environ['COMFYUI_ROOT'])
    assets=json.loads(Path('/usr/local/share/runpod/assets.json').read_text())
    timeout=int(os.getenv('MODEL_TRANSFER_TIMEOUT','3600'))
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None,sock_connect=15,sock_read=25),auto_decompress=False,trust_env=False) as client:
        async def extra():
            a=await character(client)
            state=root/'.model-staging/character-selection.json'
            if a:
                await install(client,a,root)
                state.write_text(json.dumps(a['destination']))
            else:state.unlink(missing_ok=True)
        async def observed(label,job):
            try:
                await job
                return True
            except Exception as exc:
                reason=str(exc) if isinstance(exc,InstallIssue) else type(exc).__name__
                log(f'FAILED {label}: {reason}. See preceding transfer diagnostics.')
                return False
        async with asyncio.timeout(timeout):
            results=await asyncio.gather(*(observed(a['destination'],install(client,a,root)) for a in assets),observed('character',extra()))
        if not all(results):raise SystemExit('Model installation incomplete')
    log('All configured weights verified')
if __name__=='__main__':asyncio.run(main())

