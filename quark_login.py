"""QuarkPanTool local fork: ephemeral login only, no cookie file or profile reuse."""
import asyncio
import re
import time
import urllib.request
from urllib.parse import urlsplit

CONFIG_DIR = './config'
HOME = 'https://pan.quark.cn/'
API = 'https://drive-pc.quark.cn/1/clouddrive/'

# Only resize the outer Quark login panel. Leave the embedded page untouched.
PHONE_LAYOUT = """
div[class*="LoginComponent--modal--"]:has(iframe.mobile-container) {
  width: 530px !important; height: auto !important; min-height: 600px !important;
  margin-left: -130px !important; background-color: white !important;
}
div[class*="modal-content"]:has(iframe.mobile-container) {
  width: 100% !important; height: 410px !important;
}
iframe.mobile-container[src^="https://uop.quark.cn/"] {
  width: 460px !important; height: 410px !important;
}
@media (max-width: 980px) {
  div[class*="LoginComponent--modal--"]:has(iframe.mobile-container) {
    left: calc(62.5vw - 920px); z-index: 5;
  }
}
"""


def system_proxy():
    value = getattr(urllib.request, 'getproxies_registry', lambda: {})().get('https', '')
    url = urlsplit(value)
    if url.scheme != 'http' or not url.hostname or url.username or url.password or not url.port:
        raise QuarkError('未发现可用的 Windows 手动 HTTP 代理，请选择直连。')
    return value


class QuarkError(Exception):
    """Only fixed, user-facing messages may be shown in the desktop app."""


class QuarkLogin:
    def __init__(self, headless: bool = False, slow_mo: int = 0, proxy=None, *, wide_login=False):
        self.wide_login = wide_login
        self.proxy = proxy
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
        from playwright.async_api import Error as BrowserError
        proxy = {'server': self.proxy} if self.proxy else None
        for channel in ('msedge', 'chrome'):
            try:
                return await pw.chromium.launch(
                    channel=channel, headless=self.headless, slow_mo=self.slow_mo,
                    chromium_sandbox=True, timeout=15000,
                    proxy=proxy, args=['--start-maximized']
                    + (['--force-device-scale-factor=1'] if self.wide_login else [])
                    + ([] if proxy else ['--no-proxy-server']),
                )
            except BrowserError:
                continue
        try:
            return await pw.firefox.launch(headless=self.headless, slow_mo=self.slow_mo, proxy=proxy,
                                           firefox_user_prefs={} if proxy else {'network.proxy.type': 0})
        except BrowserError:
            raise QuarkError('无法启动登录窗口。请安装或更新 Microsoft Edge 或 Chrome。') from None

    async def login_async(self, cancelled=lambda: False):
        from playwright.async_api import Error as BrowserError, async_playwright
        self._cookie = None
        try:
            async with async_playwright() as pw:
                browser = await self.open_browser(pw)
                try:
                    ctx = await browser.new_context(accept_downloads=False, no_viewport=True)
                    page = await ctx.new_page()
                    await page.goto(HOME, wait_until='domcontentloaded', timeout=30000)
                    if self.wide_login and urlsplit(page.url).hostname == 'pan.quark.cn':
                        try:
                            await page.add_style_tag(content=PHONE_LAYOUT)
                        except BrowserError:
                            pass  # Keep the official layout if style changes are blocked.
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
