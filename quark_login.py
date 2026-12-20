"""QuarkPanTool local fork: ephemeral login only, no cookie file or profile reuse."""
import asyncio
import re
import time
import urllib.request
from urllib.parse import urlsplit

CONFIG_DIR = './config'
HOME = 'https://pan.quark.cn/'
API = 'https://drive-pc.quark.cn/1/clouddrive/'

# Quark scales the entire home page down to 80% on smaller displays. Reflow
# the outer card instead, leaving the cross-origin form and its inputs alone.
FIT_PHONE = """
@media (max-width: 1299px) {
  div[class*="HomeLayout--flex-wrap--"]:has(iframe.mobile-container) {
    transform: none !important; width: 100% !important; min-width: 0 !important; margin: 0 !important;
  }
  .first-screen:has(iframe.mobile-container) {
    width: 100% !important; padding: 0 !important; height: auto !important;
    flex-direction: column-reverse !important; align-items: center !important;
  }
  .first-screen > .right:has(iframe.mobile-container) {
    width: auto !important; height: auto !important; margin: 0 !important;
  }
  .right > div[class*="LoginComponent--modal--"]:has(iframe.mobile-container) {
    margin: 0 !important; left: auto !important;
  }
}
"""

PHONE_LAYOUT = """
div[class*="LoginComponent--modal--"]:has(iframe.mobile-container) {
  --phone-height: clamp(275px, 100vh - 170px, 410px);
  width: clamp(346px, 100vw - 32px, 530px) !important;
  height: auto !important; min-height: calc(var(--phone-height) + 195px) !important;
  margin-left: -130px !important; background-color: white !important;
}
div[class*="LoginComponent--modal-content--"]:has(iframe.mobile-container) {
  width: 100% !important; height: var(--phone-height) !important;
  padding-inline: 0 !important;
}
iframe.mobile-container[src^="https://uop.quark.cn/"] {
  display: block !important; margin-inline: auto !important;
  width: clamp(330px, 100vw - 48px, 460px) !important;
  height: var(--phone-height, 410px) !important;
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


def login_issue(url, kind, status):
    """Return only fixed notices. Do not inspect request data or response bodies."""
    if kind not in ('document', 'script', 'xhr', 'fetch') or not url.startswith('https://uop.quark.cn/'):
        return None
    if status is None:
        return '手机登录请求未完成，请检查网络或改用官网扫码。'
    if status == 429:
        return '登录请求过于频繁，请稍后再试。'
    if status >= 400:
        return f'手机登录服务返回 HTTP {status}，请稍后再试或扫码。'
    return None


class QuarkLogin:
    def __init__(self, headless: bool = False, slow_mo: int = 0, proxy=None, *, wide_login=False,
                 channel=None, report=None):
        if channel not in (None, 'chrome', 'msedge'):
            raise ValueError('Unsupported browser')
        self.channel = channel
        self.report = report
        self.last_issue = None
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
        for channel in ([self.channel] if self.channel else ['chrome', 'msedge']):
            try:
                return await pw.chromium.launch(
                    channel=channel, headless=self.headless, slow_mo=self.slow_mo,
                    chromium_sandbox=True, timeout=15000,
                    proxy=proxy, args=['--start-maximized']
                    + ([] if proxy else ['--no-proxy-server']),
                )
            except BrowserError:
                if self.channel:
                    name = 'Chrome' if channel == 'chrome' else 'Edge'
                    raise QuarkError(f'无法启动 {name}，请更新浏览器或切换为自动选择。') from None
                continue
        try:
            return await pw.firefox.launch(headless=self.headless, slow_mo=self.slow_mo, proxy=proxy,
                                           firefox_user_prefs={} if proxy else {'network.proxy.type': 0})
        except BrowserError:
            raise QuarkError('无法启动登录窗口。请安装或更新 Microsoft Edge 或 Chrome。') from None

    def watch_login(self, page):
        def notify(request, status=None):
            if status is None and request.failure == 'net::ERR_ABORTED':
                return
            message = login_issue(request.url, request.resource_type, status)
            if message:
                self.last_issue = message
                self.report(message)

        page.on('requestfailed', notify)
        page.on('response', lambda response: notify(response.request, response.status)
                if response.status >= 400 else None)

    async def load_home(self, page):
        from playwright.async_api import Error as BrowserError
        self.last_issue = None
        if self.report:
            self.watch_login(page)

        async def fit_login():
            # Only style the top-level Quark page, never the embedded sign-in document.
            if not page.url.startswith(HOME):
                return
            try:
                await page.add_style_tag(content=(PHONE_LAYOUT if self.wide_login else '') + FIT_PHONE)
            except BrowserError:
                if self.report and not page.is_closed():
                    self.report('无法调整登录区，请最大化浏览器或改用扫码。')

        await page.goto(HOME, wait_until='domcontentloaded', timeout=30000)
        # Reload replaces the entire document and discards the previous stylesheet.
        page.on('domcontentloaded', fit_login)
        await fit_login()

    async def login_async(self, cancelled=lambda: False):
        from playwright.async_api import Error as BrowserError, async_playwright
        self._cookie = None
        try:
            async with async_playwright() as pw:
                browser = await self.open_browser(pw)
                try:
                    ctx = await browser.new_context(accept_downloads=False, no_viewport=True)
                    page = await ctx.new_page()
                    await self.load_home(page)
                    for _ in range(1200):
                        if cancelled():
                            raise QuarkError('已取消登录。')
                        if not ctx.pages:
                            raise QuarkError(self.last_issue or '已取消登录。')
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
            raise QuarkError(self.last_issue or '登录窗口已关闭或夸克网页未加载，请重试。') from None

    def login(self):
        print('请在临时浏览器窗口选择手机登录或扫码。登录后窗口会自动关闭。')
        return asyncio.run(self.login_async())

    def get_cookies(self):
        return self._cookie or self.login()
