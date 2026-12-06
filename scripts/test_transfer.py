"""Deterministic local HTTP fixtures. No GPU, credentials or external downloads."""
import asyncio
import contextlib
import hashlib
import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from aiohttp import web, ClientSession
import setup_models as m

class Transfers(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        header=b'{"x":{"dtype":"U8","shape":[200000],"data_offsets":[0,200000]}}'
        self.raw=struct.pack('<Q',len(header))+header+bytes(200000)
        self.log=[]
        self.actions=[]
        async def serve(req):
            start,end=map(int,req.headers['Range'][6:].split('-'))
            self.log.append((req.path,start,end))
            mode=self.actions.pop(0) if end and self.actions else 'ok'
            if req.path=='/bad' or mode=='reject':return web.Response(body=b'no')
            data=self.raw[start:end+1]
            headers={'Content-Range':f'bytes {start}-{end}/{len(self.raw)}'}
            if mode=='changed':data=b'x'*len(data)
            if mode=='wrong':headers['Content-Range']='bytes 0-1/2'
            if mode=='slow25':
                r=web.StreamResponse(status=206,headers=headers);await r.prepare(req)
                try:
                    for i in range(30):
                        await r.write(data[i:i+1]);await asyncio.sleep(1)
                except ConnectionError:pass
                return r
            if mode=='silent':
                r=web.StreamResponse(status=206,headers=headers);await r.prepare(req);await asyncio.sleep(.35);return r
            if mode in ('stall','cut'):
                r=web.StreamResponse(status=206,headers=headers);await r.prepare(req)
                await r.write(data[:1300])
                if mode=='stall':await asyncio.sleep(.27)
                return r
            return web.Response(status=206,headers=headers,body=data)
        app=web.Application();app.router.add_get('/{name}',serve)
        self.server=web.AppRunner(app);await self.server.setup()
        site=web.TCPSite(self.server,'127.0.0.1',0);await site.start()
        self.url='http://127.0.0.1:'+str(site._server.sockets[0].getsockname()[1])
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.stage=self.root/'staging';self.stage.mkdir()
        self.dest=self.root/'small.safetensors'
        self.asset=dict(destination='odd/small.safetensors',urls=[self.url+'/a',self.url+'/b'],bytes=len(self.raw),sha256=hashlib.sha256(self.raw).hexdigest())
        self.client=ClientSession()
    async def asyncTearDown(self):
        await self.client.close();await self.server.cleanup();self.tmp.cleanup()
    async def run_transfer(self):
        await m.locked(self.client,self.asset,self.dest,self.stage)
    async def test_stall_and_alternate(self):
        self.actions=['stall']
        out=io.StringIO()
        with patch.object(m,'WINDOW',.12),patch.object(m,'INTERVAL',.035),contextlib.redirect_stdout(out):await self.run_transfer()
        self.assertIn('0.0 MB/s',out.getvalue())
        self.assertEqual([(u,s) for u,s,e in self.log if e],[('/a',0),('/b',1300)])
        self.assertEqual(self.dest.read_bytes(),self.raw)
    async def test_two_jobs_and_zero_byte_stall(self):
        self.actions=['silent']
        other={**self.asset,'destination':'other/healthy.safetensors'}
        separate=self.root/'second';separate.mkdir()
        out=io.StringIO()
        with patch.object(m,'WINDOW',.16),patch.object(m,'INTERVAL',.035),contextlib.redirect_stdout(out):
            await asyncio.gather(self.run_transfer(),m.locked(self.client,other,self.root/'healthy.safetensors',separate))
        self.assertEqual(self.dest.read_bytes(),self.raw)
        self.assertIn('0.0 MB/s',out.getvalue())
        self.assertTrue((self.root/'healthy.safetensors').is_file())
    async def test_restart(self):
        self.actions=['cut']
        with patch.object(m,'RETRIES',1),self.assertRaises(ExceptionGroup):await self.run_transfer()
        self.assertFalse(self.dest.exists())
        await self.run_transfer()
        self.assertEqual([s for u,s,e in self.log if e],[0,1300])
    async def test_bad_source(self):
        self.asset['urls']=[self.url+'/bad']
        with self.assertRaises(RuntimeError):await self.run_transfer()
        self.assertFalse(self.dest.exists())
    async def test_changed_object(self):
        self.dest.write_bytes(b'old')
        self.actions=['changed']
        with self.assertRaises(ValueError):await self.run_transfer()
        self.assertEqual(self.dest.read_bytes(),b'old')
    async def test_multipart(self):
        self.actions=['cut','ok','ok']
        with patch.object(m,'pieces',return_value=3):await self.run_transfer()
        starts=[s for u,s,e in self.log if e]
        self.assertCountEqual(starts,[0,len(self.raw)//3,len(self.raw)*2//3,1300])
        self.assertEqual(self.dest.read_bytes(),self.raw)
    async def test_invalid_range(self):
        self.actions=['wrong','ok']
        await self.run_transfer()
        self.assertEqual([s for u,s,e in self.log if e],[0,0])
    async def test_production_window(self):
        self.actions=['slow25']
        out=io.StringIO()
        with contextlib.redirect_stdout(out):await self.run_transfer()
        spans=[s for u,s,e in self.log if e]
        self.assertEqual(len(spans),2)
        self.assertTrue(20<=spans[1]<=27,spans)
        self.assertGreaterEqual(out.getvalue().count('0.0 MB/s'),4)
        self.assertEqual(self.dest.read_bytes(),self.raw)
    def test_boundaries(self):
        self.assertEqual([m.pieces(n) for n in [1,400000000,400000001,1000000000,1000000001,8000000000,8000000001]],[1,1,2,2,3,3,4])
    async def test_character(self):
        from unittest.mock import MagicMock,AsyncMock
        fake=MagicMock()
        fake.get.return_value.__aenter__.return_value.status=200
        fake.get.return_value.__aenter__.return_value.json=AsyncMock(return_value={'sha':'d'*40,'siblings':[{'rfilename':'name.safetensors','size':457000000,'lfs':{'sha256':'f'*64}}]})
        with patch.dict('os.environ',{'HF_TOKEN':'fixture','CHARACTER_LORA_URL':'https://huggingface.co/test/private/resolve/main/name.safetensors'},clear=True):
            a=await m.character(fake)
            self.assertEqual(a['destination'],'loras/character/name.safetensors')
            self.assertIn('d'*40,a['urls'][0]);self.assertEqual(m.pieces(a['bytes']),2)
            self.assertFalse(m.headers_for('https://cdn.example.test'))
            self.assertEqual(fake.get.call_args.kwargs['headers']['Authorization'],'Bearer fixture')
if __name__=='__main__':unittest.main(verbosity=2)

