import gc
import tempfile
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from desktop import App, ROOT
from quark_login import QuarkLogin
from test_download import CLIENT, URL, row, success


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root)
        self.addCleanup(self.close_window)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app.dest = Path(temp.name)
        self.dialog = patch('desktop.messagebox.showerror')
        self.alert = self.dialog.start()
        self.addCleanup(self.dialog.stop)

    def close_window(self):
        # Release Tk resources on the GUI thread before the next worker starts.
        self.app.close()
        del self.root, self.app
        gc.collect()

    def wait_idle(self):
        until = time.monotonic() + 5
        while self.app.busy and time.monotonic() < until:
            self.root.update()
            time.sleep(.02)
        self.root.update()
        self.assertFalse(self.app.busy)
        self.alert.assert_not_called()

    def test_mocked_login_navigate_download_logout(self):
        app = self.app
        first = row('a', '文件夹', True)
        files = [row('b','一.txt'), row('c','二.txt')]
        def handler(req):
            if req.url.path.endswith('/sort'):
                items = [first] if req.url.params['pdir_fid'] == '0' else files
                return success({'list': items})
            if req.url.path.endswith('/download'):
                item = files[0] if b'"b"' in req.content else files[1]
                return success([{**item, 'download_url':URL}])
            return httpx.Response(200, content=b'123')

        with patch.object(QuarkLogin,'login_async',AsyncMock(return_value='demo=fake')), \
             patch('httpx.AsyncClient',side_effect=lambda **kw:CLIENT(transport=httpx.MockTransport(handler),**kw)):
            app.login.invoke()
            self.wait_idle()
            self.assertEqual(app.rows,[first])
            app.tree.focus('0')
            app.open_folder(SimpleNamespace(keysym='Return'))
            self.wait_idle()
            self.assertEqual(app.rows,files)
            app.tree.selection_set('0','1')
            self.root.update()
            app.start.invoke()
            self.wait_idle()
            self.assertEqual((app.dest / '一.txt').read_bytes(), b'123')
            self.assertEqual((app.dest / '二.txt').read_bytes(), b'123')
            self.assertEqual(app.progress['value'],100)
            app.back.invoke()
            self.wait_idle()
            self.assertEqual(app.trail,ROOT)
            app.account.invoke()
            self.assertIsNone(app.client)
            self.assertFalse(app.rows)

    def test_wide_login_is_optional_and_unchecked(self):
        self.assertTrue(hasattr(self.app, 'wide_login'))
        self.assertFalse(self.app.wide_login.get())
        self.app.wide_toggle.invoke()
        self.assertTrue(self.app.wide_login.get())

    def test_select_login_browser_without_changing_download_route(self):
        app = self.app
        self.assertEqual(app.login_browser.current(), 0)
        app.login_browser.current(1)
        with patch('desktop.QuarkLogin') as login, patch('desktop.QuarkPanFileManager') as manager:
            login.return_value.login_async = AsyncMock(return_value='demo=fake')
            manager.return_value.list_folder = AsyncMock(return_value=[])
            app.login.invoke()
            self.assertTrue(app.login_browser.instate(['disabled']))
            self.wait_idle()
            self.assertEqual(login.call_args.kwargs['channel'], 'msedge')
            self.assertIsNone(login.call_args.kwargs['proxy'])
            self.assertIsNone(manager.call_args.kwargs['proxy'])
            app.account.invoke()
            self.assertTrue(app.login_browser.instate(['readonly']))

    def test_phone_network_warning_does_not_end_login(self):
        app = self.app
        app.busy = True
        app.events.put(('login_issue', '登录请求过于频繁，请稍后再试。'))
        self.root.update()
        self.root.after_cancel(app.poll_id)
        try:
            app.poll()
            self.assertTrue(app.busy)
            self.assertIn('过于频繁', app.notice['text'])
        finally:
            app.busy = False

    def test_thread_count_updates_keep_average_speed_history(self):
        app = self.app
        self.root.after_cancel(app.poll_id)
        app.events.put(('progress', (1, 'demo', 1024, 4096)))
        app.events.put(('activity', ('2/4 线程', 'dl.quark.cn')))
        app.poll()
        self.assertIn('2/4 线程', app.node['text'])
        self.assertEqual(app.meter.base, 1024)

    def test_failed_verification_does_not_leave_verifying_label(self):
        app = self.app
        self.root.after_cancel(app.poll_id)
        app.events.put(('progress', (1, 'demo', 4096, 4096)))
        app.events.put(('mode', ('正在校验', 'dl.quark.cn')))
        app.events.put(('error', '本地 MD5 与网盘记录不一致。'))
        app.poll()
        self.assertNotIn('正在校验', app.node['text'])
        self.assertNotIn('登录前', app.node['text'])
        self.assertIn('校验未通过', app.stats['text'])
        self.assertIn('MD5', app.notice['text'])

    def test_lite_reports_unverified_video_and_continues_batch(self):
        import sys
        from test_media import movie
        from quark import QuarkPanFileManager
        dest = self.app.dest
        self.close_window()
        self.root = tk.Tk()
        self.root.withdraw()
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, 'frozen', True, create=True), \
                patch.object(sys, '_MEIPASS', tmp, create=True):
            marker = Path(tmp)/'playwright/driver/use-system-node'
            marker.parent.mkdir(parents=True)
            marker.touch()
            self.app = app = App(self.root)
        app.dest = dest
        app.client = QuarkPanFileManager(cookies='demo=fake')
        video = dict(row('a','episode.mp4'), size=len(movie()), md5='0'*32)
        doc = dict(row('b','episode.mkv'), md5='0'*32)
        other = row('c', 'notes.txt')
        app.display(ROOT, [video, doc, other])
        app.tree.selection_set('0','1','2')
        def handler(req):
            if req.method == 'POST':
                item = video if b'"a"' in req.content else doc if b'"b"' in req.content else other
                return success([dict(item, download_url=URL+item['fid'])])
            return httpx.Response(200, content=movie() if str(req.url).endswith('a') else b'123')
        with patch('desktop.messagebox.showwarning') as warning, \
                patch('httpx.AsyncClient',side_effect=lambda **kw:CLIENT(transport=httpx.MockTransport(handler),**kw)):
            app.download()
            self.wait_idle()
            self.assertEqual((app.dest/'episode.mp4').read_bytes(), movie())
            self.assertEqual((app.dest/'episode.mkv').read_bytes(), b'123')
            self.assertEqual((app.dest/'notes.txt').read_bytes(), b'123')
            self.assertIn('MD5', app.stats['text'])
            self.assertIn('episode.mp4', warning.call_args.args[1])
            self.assertIn('episode.mkv', warning.call_args.args[1])
            self.assertNotIn('MP4', warning.call_args.args[1])
            self.assertNotIn('传输完成', app.stats['text'])

    def test_declined_share_never_submitted(self):
        self.app.client = AsyncMock()
        with patch('desktop.messagebox.askyesno', return_value=False):
            self.app.confirm_share(('id','token',[row('a','file')]))
        self.app.client.save_share.assert_not_called()

    def test_chrome_connect_and_disconnect_without_playwright(self):
        from test_chrome import FakePort
        port = FakePort()
        self.app.close()
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root, bridge=port)
        self.assertTrue(self.app.route.instate(['disabled']))
        with patch.object(QuarkLogin,'login_async',side_effect=AssertionError('legacy login')):
            self.app.login.invoke()
            self.wait_idle()
        self.assertEqual(self.app.rows[0]['file_name'], 'example.bin')
        self.app.account.invoke()
        self.assertEqual(self.app.rows, [])
