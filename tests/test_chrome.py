import threading
import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import quark
from quark_login import QuarkLogin


class ChromeTests(unittest.IsolatedAsyncioTestCase):
    async def test_browser_mode_does_not_start_playwright(self):
        with patch.object(QuarkLogin,'get_cookies',side_effect=AssertionError('browser automation')):
            client = quark.QuarkPanFileManager(bridge=FakePort())
            self.assertNotIn('cookie',client.headers)
            rows = await client.list_folder()
            self.assertEqual(rows[0]['file_name'],'example.bin')

    async def test_download_over_browser_only(self):
        port = FakePort()
        client = quark.QuarkPanFileManager(bridge=port)
        with tempfile.TemporaryDirectory() as tmp:
            rows = await client.list_folder()
            n = await client.download_items(rows,tmp,lambda *_:None)
            self.assertEqual(n,1)
            self.assertEqual((Path(tmp)/'example.bin').read_bytes(),port.data)
            self.assertEqual(len(port.ranges),9)
            self.assertEqual(port.streams,{})

    async def test_no_cookie_or_arbitrary_header_forwarding(self):
        from chrome_link import request_message
        req = httpx.Request('GET','https://drive-pc.quark.cn/1/clouddrive/file/sort',
                            headers={'Cookie':'bad','Authorization':'bad','User-Agent':'bad'})
        self.assertNotIn('bad',json.dumps(request_message(req)))

    def test_only_fixed_extension_origin(self):
        from chrome_link import ORIGIN, host_config
        data = json.loads(Path('chrome/manifest.json').read_text('utf8'))
        digest = hashlib.sha256(base64.b64decode(data['key'])).hexdigest()[:32]
        ext = ''.join(chr(97+int(c,16)) for c in digest)
        self.assertEqual(ORIGIN, 'chrome-extension://'+ext+'/')
        self.assertEqual(host_config()['allowed_origins'], [ORIGIN])
        self.assertEqual(data['permissions'], ['nativeMessaging'])
        self.assertEqual(data['host_permissions'], ['https://*.quark.cn/*'])
        self.assertNotIn('content_scripts',data)
        self.assertNotIn('externally_connectable',data)


class FakePort:
    def __init__(self):
        self.closed = threading.Event()
        self.focus = threading.Event()
        self.data = bytes(range(251))*5100
        self.streams = {}
        self.ranges = []

    def call(self, op, **args):
        if op=='read':
            key = args['stream']
            raw = self.streams[key][:32768]
            self.streams[key] = self.streams[key][32768:]
            return {'chunk':base64.b64encode(raw).decode()}
        if op=='close':
            self.streams.pop(args['stream'],None)
            return {}
        assert op=='open'
        assert 'cookie' not in json.dumps(args).lower()
        row = dict(fid='abc',file_name='example.bin',dir=False,size=len(self.data))
        url = httpx.URL(args['url'])
        if url.path.endswith('/sort'):
            return {'status':200,'json':{'data':{'list':[row]}}}
        if url.path.endswith('/download'):
            return {'status':200,'json':{'data':[dict(row,download_url='https://dl.quark.cn/qpt/ref')]}}
        assert url.path=='/qpt/ref'
        a,b=map(int,args['range'][6:].split('-'))
        self.ranges.append((a,b))
        key = f'{a}-{b}'
        self.streams[key] = self.data[a:b+1]
        return {'status':206,'stream':key,'headers':{'etag':'"abc"',
                'content-range':f'bytes {a}-{b}/{len(self.data)}'}}
