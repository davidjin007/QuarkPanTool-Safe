"""QuarkPanTool local fork: ephemeral login only, no cookie file or profile reuse."""
import asyncio
import re
import time

from playwright.async_api import Error as BrowserError, async_playwright

CONFIG_DIR = './config'
HOME = 'https://pan.quark.cn/'
API = 'https://drive-pc.quark.cn/1/clouddrive/'


class QuarkError(Exception):
    """Only fixed, user-facing messages may be shown in the desktop app."""


class QuarkLogin:
    def __init__(self, headless: bool = False, slow_mo: int = 0):
        self.headless = headless
        self.slow_mo = slow_mo
        self._cookie = None

    @staticmethod
    def transfer_cookies(cookies_list):
        # These are shared between pan.quark.cn, drive-pc.quark.cn and download
        # hosts. Never broaden a host-only cookie or a path-restricted cookie.
        result = {}
        for c in cookies_list:
            if c.get('domain') != '.quark.cn' or c.get('path') != '/':
                continue
            expires = c.get('expires', -1)
            if expires != -1 and expires <= time.time():
                continue
            key, value = c['name'], c['value']
            if re.fullmatch(r'[A-Za-z0-9_.$-]+', key) and re.fullmatch(r'[!-:<-~]*', value):
                result[key] = value
        return result

    @staticmethod
    def dict_to_cookie_str(cookies_dict):
        return '; '.join(f'{k}={v}' for k, v in cookies_dict.items())

    async def open_browser(self, pw):
        for channel in ('msedge', 'chrome'):
            try:
                return await pw.chromium.launch(
                    channel=channel, headless=self.headless, slow_mo=self.slow_mo,
                    chromium_sandbox=True, timeout=15000,
                )
            except BrowserError:
                continue
        try:
            return await pw.firefox.launch(headless=self.headless, slow_mo=self.slow_mo)
        except BrowserError:
            raise QuarkError('无法启动登录窗口。请安装或更新 Microsoft Edge 或 Chrome。') from None

    async def login_async(self, cancelled=lambda: False):
        self._cookie = None
        try:
            async with async_playwright() as pw:
                browser = await self.open_browser(pw)
                try:
                    ctx = await browser.new_context(accept_downloads=False, no_viewport=True)
                    page = await ctx.new_page()
                    await page.goto(HOME, wait_until='domcontentloaded', timeout=30000)
                    for _ in range(1200):
                        if cancelled() or not ctx.pages:
                            raise QuarkError('已取消登录。')
                        values = self.transfer_cookies(await ctx.cookies(API + 'file/sort'))
                        if values.get('__puus') or values.get('__pus'):
                            # Allow the login redirect to finish setting the other cookies.
                            await asyncio.sleep(1)
                            values = self.transfer_cookies(await ctx.cookies(API + 'file/sort'))
                            if values.get('__puus') or values.get('__pus'):
                                self._cookie = self.dict_to_cookie_str(values)
                                return self._cookie
                        await asyncio.sleep(0.5)
                    raise QuarkError('十分钟内未检测到登录，请重新登录。')
                finally:
                    if browser.is_connected():
                        await browser.close()
        except BrowserError:
            raise QuarkError('登录窗口已关闭或夸克网页未加载，请重试。') from None

    def login(self):
        print('请在临时浏览器窗口选择手机登录或扫码。登录后窗口会自动关闭。')
        return asyncio.run(self.login_async())

    def get_cookies(self):
        return self._cookie or self.login()
