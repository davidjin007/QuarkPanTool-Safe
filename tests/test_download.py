import asyncio
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from desktop import failure
from download import api_data, component, download_url, local_folder, stream_file
from quark import QuarkPanFileManager
from quark_login import QuarkLogin, QuarkError


URL = 'https://dl.quark.cn/resource?signature=mock'
COOKIE = 'demo=fake'
CLIENT = httpx.AsyncClient


def row(fid, name, directory=False):
    return dict(fid=fid, file_name=name, dir=directory, size=3)


def success(data, **extra):
    return httpx.Response(200, json=dict(status=200, code=0, data=data, **extra))


class SessionTests(unittest.TestCase):
    def test_cookie_scope_and_expiry(self):
        c = dict(domain='.quark.cn', path='/', name='demo', value='fake', expires=-1)
        self.assertEqual(QuarkLogin.transfer_cookies([c]), {'demo': 'fake'})
        for change in (dict(domain='.notquark.cn'), dict(domain='.quark.cn.example'),
                       dict(domain='pan.quark.cn'), dict(path='/foo'), dict(expires=1),
                       dict(value='a;b'), dict(value='a\nb'), dict(name='a:b')):
            self.assertEqual(QuarkLogin.transfer_cookies([{**c, **change}]), {})

    def test_no_cookie_file_access(self):
        login = QuarkLogin()
        with patch('builtins.open', side_effect=AssertionError('accessed disk')), \
                patch.object(login, 'login', return_value=COOKIE):
            self.assertEqual(login.get_cookies(), COOKIE)

    def test_host_rules(self):
        for url in ('http://dl.quark.cn', 'https://badquark.cn/', 'https://quark.cn.other.net/',
                    'https://user@quark.cn', 'https://127.0.0.1/', 'https://pan.quark.cn:8080',
                    'file:///test', 'https://pan.quark.cn\\x'):
            with self.subTest(url=url), self.assertRaises(QuarkError):
                download_url(url)
        self.assertEqual(str(download_url(URL)), URL)

    def test_bad_names(self):
        for name in ('', '.', '..', 'A:foo', 'a/b', 'a\\b', 'file:stream', 'foo ', 'a.',
                     'nul', 'com1.txt', 'LPT¹.pdf', 'aux .zip', 'desktop.ini', 'a\u202eb'):
            with self.subTest(name=name), self.assertRaises(QuarkError):
                component(name)
        self.assertEqual(component('财务资料 2026.xlsx'), '财务资料 2026.xlsx')

    def test_safe_errors(self):
        for e in (httpx.ReadTimeout(URL), OSError(URL), ValueError(COOKIE)):
            self.assertNotIn('mock', failure(e))
            self.assertNotIn('fake', failure(e))
        for response in (httpx.Response(401), httpx.Response(200, json={'code': 23018}),
                         httpx.Response(200, text=URL)):
            with self.assertRaises(QuarkError) as raised:
                api_data(response)
            self.assertNotIn('mock', str(raised.exception))


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.target = self.root / 'file.bin'
        self.manager = QuarkPanFileManager(cookies=COOKIE)

    async def fetch(self, handler, md5=None, stop=lambda: False, progress=lambda *_: None):
        async with CLIENT(transport=httpx.MockTransport(handler)) as client:
            await stream_file(client, URL, self.target, {'cookie': COOKIE}, 3, md5, progress, stop)

    def mock_client(self, handler):
        return patch('httpx.AsyncClient', side_effect=lambda **kw: CLIENT(
            transport=httpx.MockTransport(handler), **kw))

    async def test_redirect_and_checksum(self):
        def handler(request):
            self.assertEqual(request.headers['cookie'], COOKIE)
            if request.url.path == '/resource':
                return httpx.Response(302, headers={'Location': '/data'})
            return httpx.Response(200, content=b'123')
        await self.fetch(handler, hashlib.md5(b'123', usedforsecurity=False).hexdigest())
        self.assertEqual(self.target.read_bytes(), b'123')
        if os.name == 'nt':
            self.assertIn('ZoneId=3', Path(str(self.target) + ':Zone.Identifier').read_text())

    async def test_external_redirect_not_followed(self):
        calls = []
        def handler(request):
            calls.append(request.url.host)
            return httpx.Response(302, headers={'Location': 'https://example.org/file'})
        with self.assertRaises(QuarkError):
            await self.fetch(handler)
        self.assertEqual(calls, ['dl.quark.cn'])

    async def test_bad_responses(self):
        for response in (httpx.Response(403), httpx.Response(206, content=b'123'),
                         httpx.Response(200, content=b'123', headers={'Content-Type':'text/html'}),
                         httpx.Response(200, content=b'12'), httpx.Response(200, content=b'1234')):
            with self.assertRaises(QuarkError):
                await self.fetch(lambda req: response)
            self.assertEqual(list(self.root.iterdir()), [])

    async def test_checksum_failure_cleanup(self):
        with self.assertRaises(QuarkError):
            await self.fetch(lambda req: httpx.Response(200, content=b'123'), '0'*32)
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_conflicting_md5_stops_before_file_request(self):
        calls = []
        entry = dict(row('a','a.bin'), md5='202cb962ac59075b964b07152d234b70')
        def handler(req):
            calls.append(req.method)
            if req.method == 'POST':
                return success([dict(entry, md5='a'*32, download_url=URL)])
            return httpx.Response(200, content=b'123')
        with self.mock_client(handler), self.assertRaisesRegex(QuarkError, 'MD5'):
            await self.manager.download_items([entry], self.root, lambda *_: None)
        self.assertEqual(calls, ['POST'])
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_invalid_listing_digest_cannot_hide_valid_download_digest(self):
        entry = dict(row('a','a.bin'), md5='invalid')
        def handler(req):
            if req.method == 'POST':
                return success([dict(entry, md5='202cb962ac59075b964b07152d234b70', download_url=URL)])
            return httpx.Response(200, content=b'bad')
        with self.mock_client(handler), self.assertRaisesRegex(QuarkError, 'MD5'):
            await self.manager.download_items([entry], self.root, lambda *_: None)
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_same_digest_different_case_is_accepted(self):
        entry = dict(row('a','a.bin'), md5='202CB962AC59075B964B07152D234B70')
        def handler(req):
            if req.method == 'POST':
                return success([dict(entry, md5=entry['md5'].lower(), download_url=URL)])
            return httpx.Response(200, content=b'123')
        with self.mock_client(handler):
            await self.manager.download_items([entry], self.root, lambda *_: None)
        self.assertEqual((self.root/'a.bin').read_bytes(),b'123')

    async def test_cancel_after_write(self):
        stop = []
        with self.assertRaises(QuarkError):
            await self.fetch(lambda req: httpx.Response(200, content=b'123'),
                             stop=lambda: bool(stop), progress=lambda *_: stop.append(1))
        self.assertTrue(stop)
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_existing_file_at_publish(self):
        self.target.write_bytes(b'original')
        with self.assertRaises(FileExistsError):
            await self.fetch(lambda req: httpx.Response(200, content=b'123'))
        self.assertEqual(self.target.read_bytes(), b'original')
        self.assertEqual(list(self.root.iterdir()), [self.target])

    async def test_tree_pagination_retry_and_empty_sibling(self):
        listing = {'0': [row('a', '空目录', True), row('b', '目录', True)],
                   'a': [], 'b': [row('c', '子目录', True)], 'c': [row('f', '文件.dat')]}
        attempts = []
        def handler(request):
            self.assertEqual(request.headers['cookie'], COOKIE)
            if request.url.path.endswith('/sort'):
                params = request.url.params
                rows = listing[params['pdir_fid']]
                page = int(params['_page'])
                return success({'list': rows[page-1:page]}, metadata={'_size': 1, '_total':len(rows)})
            if request.url.path.endswith('/download'):
                return success([{**listing['c'][0], 'download_url': URL}])
            attempts.append(1)
            if len(attempts) == 1:
                raise httpx.ConnectError('test')
            return httpx.Response(200, content=b'123')
        with self.mock_client(handler):
            rows = await self.manager.list_folder()
            count = await self.manager.download_items(rows, self.root, lambda *_: None)
        self.assertEqual((count, len(attempts)), (1, 2))
        self.assertTrue((self.root / '空目录').is_dir())
        self.assertEqual((self.root / '目录/子目录/文件.dat').read_bytes(), b'123')

    async def test_23018_retry_scoped_to_download_api(self):
        calls = []
        def handler(request):
            calls.append(request.headers['user-agent'])
            if len(calls) == 1:
                return httpx.Response(400, json={'code': 23018})
            if len(calls) == 2:
                return success([dict(row('a', 'demo.txt'), download_url=URL)])
            return httpx.Response(200, content=b'123')
        with self.mock_client(handler):
            await self.manager.download_items([row('a','demo.txt')], self.root, lambda *_: None)
        self.assertEqual(len(calls), 3)
        self.assertIn('quark-cloud-drive/', calls[1])
        self.assertEqual(calls[0], calls[2])
        self.assertEqual(calls[0], self.manager.headers['user-agent'])
        self.assertEqual((self.root / 'demo.txt').read_bytes(), b'123')

    async def test_23018_bounded_and_no_retry_for_other_errors(self):
        for code, expected in [(23018, 2), (31001, 1), (32003, 1)]:
            calls = []
            def handler(request):
                calls.append(request.url.path)
                return httpx.Response(200, json={'code': code})
            with self.mock_client(handler), self.assertRaises(QuarkError):
                await self.manager.download_items([row('a','test.bin')], self.root, lambda *_: None)
            self.assertEqual(len(calls), expected)
            self.assertEqual(list(self.root.iterdir()), [])

    async def test_repeated_page(self):
        body = {'metadata': {'_total': 2}, 'data': {'list':[row('id','name')]}}
        self.manager.get_sorted_file_list = AsyncMock(return_value=body)
        with self.assertRaises(QuarkError):
            await self.manager.list_folder()

    async def test_missing_size_or_wrong_identity(self):
        for info in ({'fid':'other','size':3}, {'fid':'a'}, {'fid':'a','size':4}):
            item = {'file_name':'doc', 'download_url':URL, **info}
            with self.mock_client(lambda req: success([item])), self.assertRaises(QuarkError):
                await self.manager.download_items([row('a','doc') if 'size' in info else
                                                   {'file_name':'doc', 'fid':'a'}], self.root, lambda *_: None)
            self.assertEqual(list(self.root.iterdir()), [])

    async def test_share_preview_and_confirm_separate(self):
        calls = []
        def handler(request):
            path = request.url.path.split('/')[-1]
            calls.append(path)
            if path == 'token':
                self.assertIn(b'0123', request.content)
                return success({'stoken':'fake'})
            if path == 'detail':
                item = dict(row('a','demo.txt'), share_fid_token='demo', pdir_fid='0', file_type=1)
                return success({'is_owner':False, 'list':[item]}, metadata={'_total':1})
            if path == 'save':
                self.assertIn(b'folder', request.content)
                return success({'task_id':'abc'})
            return success({'status':2})
        with self.mock_client(handler):
            preview = await self.manager.preview_share('链接 https://pan.quark.cn/s/abc 提取码：0123')
            self.assertEqual(calls, ['token','detail'])
            await self.manager.save_share(preview,'folder')
            self.assertEqual(calls, ['token','detail','save','task'])

    def test_junction_refused(self):
        with patch.object(Path, 'is_junction', return_value=True):
            with self.assertRaises(QuarkError):
                local_folder(self.root, ['link'])
