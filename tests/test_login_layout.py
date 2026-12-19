"""Use an offline page in the real temporary browser, without an account."""
import unittest
from unittest.mock import patch

from playwright.async_api import Browser, BrowserType

from quark_login import QuarkError, QuarkLogin


class LoginLayoutTests(unittest.IsolatedAsyncioTestCase):
    async def measure(self, **options):
        observed = {}
        launch = BrowserType.launch
        context = Browser.new_context

        async def record_launch(engine, **kwargs):
            observed['args'] = kwargs.get('args', [])
            return await launch(engine, **kwargs)

        async def instrument(browser, **kwargs):
            ctx = await context(browser, **kwargs)
            async def respond(route):
                if route.request.is_navigation_request() and route.request.url == 'https://pan.quark.cn/':
                    await route.fulfill(content_type='text/html', body=(
                        '<!DOCTYPE html><iframe class="mobile-container" width="330" height="275" '
                        'src="https://uop.quark.cn/mock"></iframe>'))
                else:
                    await route.fulfill(content_type='text/html', body='offline')
            await ctx.route('**/*', respond)
            return ctx

        async def record_layout(browser):
            frame = browser.contexts[0].pages[0].locator('iframe')
            observed['width'] = await frame.evaluate('el => el.clientWidth')
            return await close(browser)

        close = Browser.close
        with patch.object(BrowserType, 'launch', record_launch), \
                patch.object(Browser, 'new_context', instrument), \
                patch.object(Browser, 'close', record_layout):
            with self.assertRaisesRegex(QuarkError, '取消登录'):
                await QuarkLogin(headless=True, **options).login_async(cancelled=lambda: True)
        return observed

    async def test_default_preserves_native_phone_panel_and_system_scale(self):
        result = await self.measure()
        self.assertEqual(result['width'], 330)
        self.assertFalse(any(arg.startswith('--force-device-scale-factor') for arg in result['args']))
        self.assertIn('--no-proxy-server', result['args'])

    async def test_opt_in_preserves_wide_layout(self):
        result = await self.measure(wide_login=True)
        self.assertEqual(result['width'], 460)
