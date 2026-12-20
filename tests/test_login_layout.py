"""Use an offline page in the real temporary browser, without an account."""
import unittest
from unittest.mock import AsyncMock, Mock, patch

from playwright.async_api import Browser, BrowserType

from quark_login import QuarkError, QuarkLogin


class LoginLayoutTests(unittest.IsolatedAsyncioTestCase):
    def test_packaged_startup_reports_missing_runtime_before_opening_login(self):
        import os
        import sys
        import tempfile
        import desktop
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, 'frozen', True, create=True), \
                patch.object(sys, '_MEIPASS', tmp, create=True), patch.object(sys, 'argv', ['app','--check']), \
                patch.dict(os.environ, PLAYWRIGHT_NODEJS_PATH='untrusted.exe'), \
                patch('desktop.check_network', new_callable=AsyncMock):
            with self.assertRaises(SystemExit) as ex:
                desktop.main()
            self.assertNotEqual(ex.exception.code, 0)

    async def test_packaging_check_rejects_clipped_sms_panel_and_does_not_send(self):
        from desktop import check_phone_panel
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            browser = await QuarkLogin(headless=True).open_browser(pw)
            try:
                page = await browser.new_page(viewport={'width':800, 'height':520})
                await page.set_content("""<button>手机登录</button>
                    <iframe class="mobile-container" style="transform:scale(.8)"
                      srcdoc='<input placeholder="手机号"><input placeholder="短信验证码">
                        <button onclick="parent.sent=true">获取短信验证码</button>'></iframe>""")
                with self.assertRaises(QuarkError):
                    await check_phone_panel(page)
                await page.locator('iframe').evaluate('e => e.style.transform="none"')
                await check_phone_panel(page)
                self.assertFalse(await page.evaluate('Boolean(window.sent)'))
            finally:
                await browser.close()

    async def test_network_error_survives_window_close_and_resets_on_retry(self):
        warnings = []
        auth = QuarkLogin(report=warnings.append)
        for status in [429, 200]:
            page = Mock()
            page.goto = AsyncMock()
            page.url = 'https://pan.quark.cn/'
            page.add_style_tag = AsyncMock()
            await auth.load_home(page)
            response = dict(c.args for c in page.on.call_args_list)['response']
            response(Mock(status=status, request=Mock(url='https://uop.quark.cn/test', resource_type='xhr')))
            if status == 429:
                self.assertIn('过于频繁', auth.last_issue)
                self.assertEqual(warnings, [auth.last_issue])
            else:
                self.assertIsNone(auth.last_issue)

    async def test_auto_prefers_chrome_then_falls_back_to_edge(self):
        from playwright.async_api import Error
        pw = Mock()
        pw.chromium.launch = AsyncMock(side_effect=[Error('unavailable'), 'edge'])
        self.assertEqual(await QuarkLogin().open_browser(pw), 'edge')
        self.assertEqual([c.kwargs['channel'] for c in pw.chromium.launch.call_args_list],
                         ['chrome', 'msedge'])

    async def test_explicit_edge_never_silently_switches_browser(self):
        from playwright.async_api import Error
        pw = Mock()
        pw.chromium.launch = AsyncMock(side_effect=Error('private information'))
        with self.assertRaisesRegex(QuarkError, 'Edge'):
            await QuarkLogin(channel='msedge').open_browser(pw)
        self.assertEqual(pw.chromium.launch.await_count, 1)

    def test_phone_errors_disclose_only_fixed_messages(self):
        from quark_login import login_issue
        url = 'https://uop.quark.cn/path?private=redacted'
        self.assertEqual(login_issue(url, 'xhr', 429), '登录请求过于频繁，请稍后再试。')
        self.assertIn('网络', login_issue(url, 'document', None))
        self.assertIn('403', login_issue(url, 'fetch', 403))
        for ignored in [(url, 'xhr', 200), (url, 'image', 404),
                        ('https://uop.quark.cn.example.com/', 'xhr', 403)]:
            self.assertIsNone(login_issue(*ignored))

    async def measure(self, *, narrow=False, reload_page=False, compact=False, **options):
        observed = {}
        launch = BrowserType.launch
        context = Browser.new_context

        async def record_launch(engine, **kwargs):
            observed['args'] = kwargs.get('args', [])
            observed['channel'] = kwargs.get('channel')
            return await launch(engine, **kwargs)

        async def instrument(browser, **kwargs):
            if narrow:
                kwargs.update(no_viewport=False, viewport={'width': 800, 'height': 520})
            if compact:
                kwargs.update(no_viewport=False, viewport={'width': 420, 'height': 480},
                              device_scale_factor=1.5)
            ctx = await context(browser, **kwargs)
            async def respond(route):
                if route.request.is_navigation_request() and route.request.url == 'https://pan.quark.cn/':
                    await route.fulfill(content_type='text/html', body=(
                        '<!DOCTYPE html><style>body{margin:0}'
                        '.first-screen{display:flex;justify-content:space-between;width:1296px}'
                        '.left{width:700px}iframe{border:none}</style>'
                        '<div class="HomeLayout--flex-wrap--test" style="transform-origin:0 0;'
                        'transform:scale(.8);min-width:960px"><div class="first-screen">'
                        '<div class="left"></div><div class="right">'
                        '<div class="LoginComponent--modal--sample" style="overflow:hidden">'
                        '<div style="height:150px"></div>'
                        '<div class="LoginComponent--modal-content--test">'
                        '<iframe class="mobile-container" width="330" height="275" '
                        'src="https://uop.quark.cn/mock"></iframe></div></div></div></div></div>'))
                else:
                    await route.fulfill(content_type='text/html', body=(
                        '<!DOCTYPE html><style>body{margin:0}aside{position:fixed;inset:0;'
                        'margin:auto;width:360px;height:120px}</style><aside>Offline dialog</aside>'))
            await ctx.route('**/*', respond)
            return ctx

        async def record_layout(browser):
            page = browser.contexts[0].pages[0]
            if reload_page:
                await page.reload()
            frame = page.locator('iframe')
            observed['width'] = await frame.evaluate('el => el.clientWidth')
            observed['box'] = await frame.bounding_box()
            if compact:
                dialog = page.frame_locator('iframe').locator('aside')
                observed['visible'] = await dialog.evaluate("""el => {
                    const r = el.getBoundingClientRect();
                    return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight;
                }""")
            return await close(browser)

        close = Browser.close
        with patch.object(BrowserType, 'launch', record_launch), \
                patch.object(Browser, 'new_context', instrument), \
                patch.object(Browser, 'close', record_layout):
            with self.assertRaisesRegex(QuarkError, '取消登录'):
                await QuarkLogin(headless=True, **options).login_async(cancelled=lambda: True)
        return observed

    async def test_small_window_shows_whole_phone_frame_at_native_width(self):
        for wide, width in [(False, 330), (True, 460)]:
            result = await self.measure(narrow=True, wide_login=wide)
            box = result['box']
            self.assertEqual(box['width'], width)
            self.assertGreaterEqual(box['x'], 0)
            self.assertLessEqual(box['x'] + box['width'], 800)

    async def test_manual_edge_choice_keeps_direct_route(self):
        result = await self.measure(channel='msedge')
        self.assertEqual(result['channel'], 'msedge')
        self.assertIn('--no-proxy-server', result['args'])

    async def test_default_preserves_native_phone_panel_and_system_scale(self):
        result = await self.measure()
        self.assertEqual(result['width'], 330)
        self.assertFalse(any(arg.startswith('--force-device-scale-factor') for arg in result['args']))
        self.assertIn('--no-proxy-server', result['args'])

    async def test_opt_in_preserves_wide_layout(self):
        result = await self.measure(wide_login=True)
        self.assertEqual(result['width'], 460)

    async def test_wide_does_not_override_system_dpi(self):
        result = await self.measure(wide_login=True)
        self.assertFalse(any(arg.startswith('--force-device-scale-factor') for arg in result['args']))

    async def test_reloading_home_keeps_width_and_native_scale(self):
        for wide, width in ((True, 460), (False, 330)):
            with self.subTest(wide=wide):
                result = await self.measure(narrow=True, wide_login=wide, reload_page=True)
                self.assertEqual(result['box']['width'], width)

    async def test_compact_wide_frame_and_inner_dialog_fit(self):
        result = await self.measure(compact=True, wide_login=True)
        box = result['box']
        self.assertGreaterEqual(box['x'], 0)
        self.assertLessEqual(box['x'] + box['width'], 420)
        self.assertLessEqual(box['y'] + box['height'], 480)
        self.assertTrue(result['visible'])
