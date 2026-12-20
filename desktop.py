"""QuarkPanTool for Windows. Explorer-style desktop client, no local server."""
import asyncio
import ctypes
import os
import queue
import sys
import threading
import time
from collections import deque
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import httpx

from quark import QuarkPanFileManager
from quark_login import QuarkError, QuarkLogin, system_proxy

INK, MUTED, TEAL, LINE, WHITE = '#142d38', '#506574', '#006d68', '#d7e0e5', '#ffffff'
PANEL, LIGHT, ERROR = '#f4f8fa', '#e2f5f1', '#a6261e'
FONT = 'Microsoft YaHei UI'
ROOT = [('0', '我的网盘')]
TITLE = 'QuarkPanTool   ·   夸克网盘下载器   ·   Beta 8'


def size_text(size):
    n = float(size or 0)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return f'{n:.1f} {unit}' if unit != 'B' else f'{n:.0f} B'
        n /= 1024


def date_text(value):
    try:
        stamp = int(value)
        if stamp > 10**11:
            stamp /= 1000
        return datetime.fromtimestamp(stamp).strftime('%Y-%m-%d  %H:%M') if stamp else '—'
    except (ValueError, TypeError, OSError, OverflowError):
        return '—'


def clipped(text, length=50):
    text = ' '.join(str(text).split())
    return text if len(text) <= length else text[:length // 2] + '…' + text[-length // 2:]


def failure(exc):
    # Never display raw transport errors, signed URLs, tokens or HTTP bodies.
    if isinstance(exc, QuarkError):
        return str(exc)
    if isinstance(exc, httpx.HTTPError):
        return '网络连接失败或超时，请检查网络后重试。'
    if isinstance(exc, FileExistsError):
        return '目标已存在，未覆盖。请更换保存位置。'
    if isinstance(exc, OSError):
        return '无法读写目标目录，请检查磁盘空间、路径长度和写入权限。'
    return '未能处理请求，请刷新或重新登录。若仍失败，请检查接口兼容性。'


class Meter:
    def __init__(self, done, now):
        self.base, self.started = done, now
        self.samples = deque([(now, done)])

    def read(self, done, total, now):
        self.samples.append((now, done))
        while len(self.samples) > 2 and self.samples[1][0] <= now-4:
            self.samples.popleft()
        start, first = self.samples[0]
        speed = max(0, done-first) / max(.01, now-start)
        average = max(0, done-self.base) / max(.01, now-self.started)
        eta = '—'
        if speed > 0 and done < total:
            seconds = int((total-done)/speed)
            eta = f'{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}'
        return f'实时 {size_text(speed)}/s    平均 {size_text(average)}/s    剩余 {eta}'


class App:
    def __init__(self, root, bridge=None):
        self.bridge = bridge
        self.lite = (bridge is None and getattr(sys, 'frozen', False)
                     and (Path(sys._MEIPASS)/'playwright/driver/use-system-node').is_file())
        self.recovered = []
        self.title = TITLE if bridge is None else 'QuarkPanTool   ·   Chrome 版   ·   Beta 5'
        if self.lite:
            self.title = 'QuarkPanTool   ·   夸克网盘下载器   ·   Beta 8.2 Lite'
        self.root = root
        self.client, self.busy, self.closing = None, False, False
        self.trail, self.rows = ROOT, []
        self.events = queue.SimpleQueue()
        self.cancelled = threading.Event()
        self.dest = Path.home() / 'Downloads' / 'QuarkPanTool'
        root.title(self.title)
        root.configure(bg=WHITE)
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.report_callback_exception = lambda typ, error, tb: self.status(failure(error), True)
        root.iconbitmap(str(Path(__file__).with_name('favicon.ico')))
        self.scale = max(1, root.winfo_fpixels('1i') / 96)
        px = self.px
        root.geometry(f'{px(860)}x{px(640)}')
        root.minsize(px(660), px(510))
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)
        self.styles()

        top = tk.Frame(root, bg=WHITE, padx=px(22), pady=px(14))
        top.grid(sticky='ew')
        self.logo(top)
        self.label(top, '夸克网盘下载器', 14, bold=True).pack(side='left', padx=px(10))
        self.account = self.button(top, '退出登录' if bridge is None else '断开网盘', self.logout)
        self.session = self.label(top, '临时会话', 10, color=MUTED)
        self.session.pack(side='right', padx=px(12))

        self.files = tk.Frame(root, bg=WHITE)
        self.files.grid(row=1, column=0, sticky='nsew')
        self.files.columnconfigure(0, weight=1)
        self.files.rowconfigure(1, weight=1)
        nav = tk.Frame(self.files, bg=PANEL, padx=px(20), pady=px(9))
        nav.grid(sticky='ew')
        self.back = self.button(nav, '上一级', lambda: self.navigate(self.trail[:-1]))
        self.back.pack(side='left')
        self.share = self.button(nav, '转存分享', self.preview)
        self.share.pack(side='right')
        self.refresh = self.button(nav, '刷新', lambda: self.navigate(self.trail))
        self.refresh.pack(side='right', padx=px(8))
        self.path = self.label(nav, '', 10, bold=True)
        self.path.pack(side='left', padx=px(10))

        listing = tk.Frame(self.files, bg=WHITE)
        listing.grid(sticky='nsew', padx=px(20))
        listing.rowconfigure(0, weight=1)
        listing.columnconfigure(0, weight=1)
        self.tree = tree = ttk.Treeview(listing, columns=('size', 'modified'), selectmode='extended')
        tree.heading('#0', text='名称', anchor='w')
        tree.column('#0', width=px(300), minwidth=px(140))
        tree.heading('size', text='大小', anchor='e')
        tree.column('size', width=px(116), stretch=False, anchor='e')
        tree.heading('modified', text='修改时间', anchor='center')
        tree.column('modified', width=px(180), stretch=False, anchor='center')
        scroll = ttk.Scrollbar(listing, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        self.empty = self.label(listing, '此文件夹为空', 11, color=MUTED)
        self.icons = [self.icon(False), self.icon(True)]
        tree.bind('<Double-1>', self.open_folder)
        tree.bind('<Return>', self.open_folder)
        tree.bind('<BackSpace>', lambda e: self.back.invoke())
        tree.bind('<<TreeviewSelect>>', lambda e: self.controls())
        tree.bind('<Control-a>', lambda e: tree.selection_set(tree.get_children()))
        self.summary = self.label(self.files, '', 9, color=MUTED)
        self.summary.grid(sticky='w', padx=px(23), pady=px(6))

        self.welcome = tk.Frame(root, bg=PANEL)
        self.welcome.grid(row=1, column=0, sticky='nsew')
        intro = tk.Frame(self.welcome, bg=PANEL)
        intro.place(relx=0.5, rely=0.47, anchor='center')
        self.label(intro, '从你的网盘下载文件', 19, bold=True).pack(pady=px(6))
        self.home = None
        self.wide_login = tk.BooleanVar(master=root, value=False)
        if bridge is None:
            self.label(intro, '在夸克官网扫码，或选择「手机登录」完成验证。', 11, color=MUTED).pack()
            self.login = self.button(intro, '登录夸克网盘', self.sign_in, primary=True)
            self.login.pack(pady=px(14), ipadx=px(20), ipady=px(3))
            settings = tk.Frame(intro, bg=PANEL)
            settings.pack(pady=(0, px(8)))
            self.label(settings, '临时窗口', 10, color=MUTED).pack(side='left')
            self.login_browser = ttk.Combobox(settings, values=['自动（优先 Chrome）', 'Edge', 'Chrome'],
                                              state='readonly', width=20, font=(FONT, 10))
            self.login_browser.current(0)
            self.login_browser.pack(side='left', padx=px(10))
            self.wide_toggle = tk.Checkbutton(
                settings, text='加宽手机登录区', variable=self.wide_login,
                font=(FONT, 10), bg=PANEL, activebackground=PANEL, fg=INK, cursor='hand2')
            self.wide_toggle.pack(side='left')
            self.label(intro, '登录仅本次有效。手机号和验证码只在官网输入。', 9, color=MUTED).pack()
        else:
            self.label(intro, '已连接当前 Chrome。登录过夸克可直接读取网盘。', 11, color=MUTED).pack()
            actions = tk.Frame(intro, bg=PANEL)
            actions.pack(pady=px(18))
            self.home = self.button(actions, '在 Chrome 打开夸克官网', self.open_home)
            self.home.pack(side='left', padx=px(6), ipady=px(3))
            self.login = self.button(actions, '读取我的网盘', self.sign_in, primary=True)
            self.login.pack(side='left', padx=px(6), ipady=px(3))
            self.label(intro, '账号验证只在官网进行。关闭下载器不会退出 Chrome 里的夸克账号。', 9, color=MUTED).pack()
        self.login.focus_set()

        bottom = tk.Frame(root, bg=WHITE, padx=px(22), pady=px(14))
        bottom.grid(row=2, column=0, sticky='ew')
        bottom.columnconfigure(1, weight=1)
        self.label(bottom, '保存到', 10, color=MUTED).grid(row=0, column=0, sticky='w')
        self.location = ttk.Entry(bottom, state='readonly', font=(FONT, 10), width=16)
        self.location.grid(row=0, column=1, sticky='ew', padx=px(10), ipady=px(5))
        self.show_folder()
        self.browse = self.button(bottom, '更改目录', self.choose_folder)
        self.browse.grid(row=0, column=2)
        self.start = self.button(bottom, '下载所选', self.download, True)
        self.start.grid(row=0, column=3, padx=(px(12), 0))
        options = tk.Frame(bottom, bg=WHITE)
        options.grid(row=1, column=0, columnspan=4, sticky='ew', pady=(px(8), 0))
        def choice(label, values, index, width):
            self.label(options, label, 10, color=MUTED).pack(side='left')
            widget = ttk.Combobox(options, values=values, state='readonly', width=width, font=(FONT, 10))
            widget.current(index)
            widget.pack(side='left', padx=(px(8),px(16)))
            return widget
        self.route = choice('网络', ['直连', '系统代理'] if bridge is None else ['跟随 Chrome'], 0, 12)
        self.workers = choice('线程', [1, 2, 4, 8], 2, 3)
        self.node_hint = '登录前可选网络模式' if bridge is None else '浏览器会话'
        self.node = self.label(options, self.node_hint, 9, color=MUTED)
        self.node.pack(side='right')
        self.stats = self.label(bottom, '实时 —    平均 —    剩余 —', 10, color=TEAL, bold=True)
        self.stats.grid(row=2, column=0, columnspan=4, sticky='w', pady=(px(6),0))
        self.meter = None
        self.progress = ttk.Progressbar(bottom, maximum=100, length=px(120))
        self.progress.grid(row=3, column=0, columnspan=4, sticky='ew', pady=(px(6), px(4)))
        self.notice = self.label(bottom, '', 10, color=MUTED)
        self.notice.grid(row=4, column=0, columnspan=3, sticky='w')
        self.stop = self.button(bottom, '停止', self.stop_job)
        self.stop.grid(row=4, column=3, sticky='e')
        bottom.rowconfigure(4, minsize=px(34))
        self.status('准备就绪')
        self.controls()
        self.poll_id = root.after(75, self.poll)

    def px(self, number):
        return round(number * self.scale)

    def styles(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('TButton', foreground=INK, background=WHITE, bordercolor=LINE,
                        lightcolor=WHITE, darkcolor=WHITE, font=(FONT, 10),
                        padding=(self.px(13), self.px(5)), width=-1)
        style.map('TButton', background=[('active', LIGHT)], foreground=[('disabled', '#849398')])
        style.configure('Primary.TButton', background=TEAL, bordercolor=TEAL, foreground=WHITE,
                        lightcolor=TEAL, darkcolor=TEAL, font=(FONT, 10, 'bold'))
        style.map('Primary.TButton', background=[('disabled', PANEL), ('active', '#005651')],
                  foreground=[('disabled', MUTED)], bordercolor=[('disabled', LINE)])
        style.configure('Treeview', rowheight=self.px(34), font=(FONT, 10), background=WHITE,
                        foreground=INK, borderwidth=0, fieldbackground=WHITE)
        style.map('Treeview', background=[('selected', LIGHT)], foreground=[('selected', INK)])
        style.configure('Treeview.Heading', font=(FONT, 10, 'bold'), foreground=MUTED,
                        background=WHITE, padding=self.px(7), relief='flat')
        style.configure('Horizontal.TProgressbar', background=TEAL, troughcolor=PANEL,
                        borderwidth=0, thickness=self.px(5))

    def logo(self, parent):
        px = self.px
        icon = tk.Canvas(parent, width=px(32), height=px(32), bg=TEAL, highlightthickness=0)
        icon.pack(side='left')
        for line in ((16, 6, 16, 20), (10, 14, 16, 20, 22, 14), (7, 21, 7, 25, 25, 25, 25, 21)):
            icon.create_line(*map(px, line), fill=WHITE, width=px(2), joinstyle='round')

    def icon(self, folder):
        px = self.px
        image = tk.PhotoImage(width=px(24), height=px(18))
        def rect(color, *coords):
            image.put(color, to=tuple(map(px, coords)))
        if folder:
            rect('#c78420', 1, 2, 9, 5)
            rect('#c78420', 1, 4, 19, 16)
            rect('#f4bb4d', 1, 6, 19, 16)
        else:
            rect('#6c91a6', 3, 1, 16, 17)
            rect('#e5f0f5', 4, 2, 15, 16)
            for y in (6, 9, 12):
                rect('#6c91a6', 6, y, 13, y + 1)
        return image

    def label(self, parent, text, size, *, bold=False, color=INK):
        return tk.Label(parent, text=text, fg=color, bg=parent['bg'], anchor='w',
                        font=(FONT, size, 'bold' if bold else 'normal'))

    def button(self, parent, text, command, primary=False):
        return ttk.Button(parent, text=text, command=command, cursor='hand2',
                          style='Primary.TButton' if primary else 'TButton')

    def controls(self):
        logged = bool(self.client)
        self.route.configure(state='disabled' if logged or self.busy or self.bridge is not None else 'readonly')
        if self.home is None:
            self.wide_toggle.configure(state='disabled' if logged or self.busy else 'normal')
            self.login_browser.configure(state='disabled' if logged or self.busy else 'readonly')
        else:
            self.home.configure(state='disabled' if self.busy else 'normal')
        self.workers.configure(state='disabled' if self.busy else 'readonly')
        ready = logged and not self.busy
        selected = len(self.tree.selection())
        for button, enabled in ((self.back, ready and len(self.trail) > 1), (self.refresh, ready),
                                (self.share, ready), (self.start, ready and selected),
                                (self.browse, not self.busy), (self.account, ready),
                                (self.login, not self.busy)):
            button.configure(state='normal' if enabled else 'disabled')
        self.summary.configure(text=f'共 {len(self.rows)} 项    ·    已选 {selected} 项    ·    双击打开文件夹，按 Ctrl 或 Shift 多选')
        if logged:
            self.welcome.grid_remove()
            self.files.grid()
            self.account.pack(side='right', before=self.session)
        else:
            self.files.grid_remove()
            self.welcome.grid()
            self.account.pack_forget()
        self.session.configure(text=('Chrome 会话' if self.bridge is not None else '临时会话')
                               if logged else ('已连接 Chrome' if self.bridge is not None else '未登录'))
        if self.busy and self.can_stop:
            self.stop.grid()
        else:
            self.stop.grid_remove()

    def status(self, text, error=False):
        state = '操作未完成' if error else '已登录' if self.client else '未登录'
        if self.busy:
            state = '处理中' if self.client else '等待登录'
        self.root.title(f'{self.title}   ·   {state}')
        self.notice.configure(text=clipped(text, 38), fg=ERROR if error else MUTED)

    def show_folder(self):
        self.location.configure(state='normal')
        self.location.delete(0, 'end')
        self.location.insert(0, str(self.dest))
        self.location.xview_moveto(1.0)
        self.location.configure(state='readonly')

    def choose_folder(self):
        where = filedialog.askdirectory(parent=self.root, mustexist=True, title='选择本地下载目录')
        if where:
            self.dest = Path(where)
            self.show_folder()

    def run(self, message, job, callback, can_stop=True):
        if self.busy:
            return
        self.busy, self.can_stop = True, can_stop
        self.recovered.clear()
        self.stop.configure(text='停止')
        self.stats.configure(text='实时 —    平均 —    剩余 —')
        self.cancelled.clear()
        self.progress['value'] = 0
        self.status(message)
        self.controls()

        def worker():
            try:
                self.events.put(('done', (callback, asyncio.run(job()))))
            except Exception as exc:
                self.events.put(('error', failure(exc)))
        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        self.poll_id = self.root.after(75, self.poll)
        if self.bridge is not None:
            if self.bridge.closed.is_set() and not self.busy:
                self.close()
                return
            if self.bridge.focus.is_set():
                self.bridge.focus.clear()
                self.root.deiconify()
                self.root.lift()
        now = time.monotonic()
        if self.meter and now - self.tick >= .5:
            self.tick = now
            self.stats.configure(text=self.meter.read(self.done, self.total, now))
        while not self.events.empty():
            event, result = self.events.get()
            if event == 'recovered':
                self.recovered.append(result)
                continue
            if event == 'login_issue':
                self.status(result, True)
                continue
            if event in ('mode', 'activity'):
                label, host = result
                self.node.configure(text=label + '   ' + clipped(host, 26))
                if event == 'mode':
                    self.meter = None
                continue
            if event == 'progress':
                idx, name, done, total = result
                if not self.meter or done < self.done or idx != self.index:
                    self.meter, self.tick = Meter(done, now), now
                self.done, self.total, self.index = done, total, idx
                self.progress['value'] = 100 * done / total if total else 0
                self.status(f'第 {idx} 个  {clipped(name, 17)}   {size_text(done)} / {size_text(total)}')
                continue
            self.meter = None
            self.busy = False
            if self.closing:
                self.close()
                return
            self.controls()
            if self.recovered:
                sample = '\n'.join(clipped(name, 64) for name in self.recovered[:5])
                messagebox.showwarning('已按原名保留，MD5 不符',
                    f'共 {len(self.recovered)} 个文件与网盘记录的 MD5 不一致。'
                    '本地复核一致，但内容仍可能有误。核实前请勿运行程序或脚本。\n\n' + sample, parent=self.root)
            if event == 'error':
                if self.cancelled.is_set() and self.stop['text'] == '暂停':
                    self.status('已暂停。保持原保存位置，再点「下载所选」可续传。')
                    self.stats.configure(text='已暂停   ·   不支持分段的文件将重新下载')
                    continue
                verifying = self.node['text'].startswith(('正在校验', '复核本地分段'))
                self.node.configure(text='已停止' if verifying else self.node_hint)
                self.stats.configure(text='校验未通过' if verifying else '传输未完成')
                self.progress['value'] = 0
                self.status(result, True)
                if not self.cancelled.is_set():
                    messagebox.showerror('操作未完成', result, parent=self.root)
            else:
                callback, value = result
                callback(value)

    def open_home(self):
        self.run('正在打开夸克官网…', lambda: asyncio.to_thread(self.bridge.call, 'home'),
                 lambda _: self.status('请在 Chrome 登录后，点击「读取我的网盘」。'), can_stop=False)

    def sign_in(self):
        use_proxy = self.route.current() == 1
        wide = self.wide_login.get()
        channel = (None, 'msedge', 'chrome')[self.login_browser.current()] if self.bridge is None else None
        async def login():
            if self.bridge is not None:
                client = QuarkPanFileManager(bridge=self.bridge)
                return client, await client.list_folder(cancelled=self.cancelled.is_set)
            proxy = system_proxy() if use_proxy else None
            browser = QuarkLogin(proxy=proxy, wide_login=wide, channel=channel,
                                 report=lambda msg: self.events.put(('login_issue', msg)))
            cookies = await browser.login_async(self.cancelled.is_set)
            client = QuarkPanFileManager(cookies=cookies, proxy=proxy)
            return client, await client.list_folder(cancelled=self.cancelled.is_set)
        def success(result):
            self.client, rows = result
            self.node.configure(text='自动检测分段与续传支持')
            self.display(ROOT, rows)
        self.run('通过 Chrome 读取网盘…' if self.bridge is not None else
                 '请在夸克官网选「手机登录」或扫码，完成后窗口会自动关闭。', login, success)

    def logout(self):
        self.client = None
        self.node.configure(text=self.node_hint)
        self.stats.configure(text='实时 —    平均 —    剩余 —')
        self.display(ROOT, [])
        self.progress['value'] = 0
        self.status('已断开，Chrome 登录状态未改变。' if self.bridge is not None else '已清除本次会话')

    def display(self, trail, rows):
        self.trail, self.rows = trail, rows
        self.path.configure(text=clipped('  /  '.join(name for _, name in trail), 20))
        self.tree.delete(*self.tree.get_children())
        for index, row in enumerate(rows):
            folder = bool(row.get('dir'))
            self.tree.insert('', 'end', iid=str(index), text=clipped(row['file_name'], 85),
                             image=self.icons[int(folder)],
                             values=('—' if folder else size_text(row.get('size')),
                                     date_text(row.get('updated_at'))))
        if rows:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.5, anchor='center')
        self.status('已读取网盘目录')
        self.controls()

    def navigate(self, trail):
        if not self.busy and self.client and trail:
            self.run('正在读取目录…', lambda: self.client.list_folder(trail[-1][0], self.cancelled.is_set),
                     lambda rows: self.display(trail, rows))

    def open_folder(self, event):
        if self.busy:
            return
        key = self.tree.focus() if event.keysym == 'Return' else self.tree.identify_row(event.y)
        if key:
            item = self.rows[int(key)]
            if item.get('dir'):
                self.navigate(self.trail + [(item['fid'], item['file_name'])])

    def preview(self):
        text = simpledialog.askstring('转存分享', '粘贴夸克分享链接，可包含提取码。先预览，再确认转存。', parent=self.root)
        if text:
            self.run('正在读取分享内容…', lambda: self.client.preview_share(text), self.confirm_share)

    def confirm_share(self, preview):
        rows = preview[2]
        samples = '\n'.join(clipped(row['file_name'], 42) for row in rows[:6])
        if len(rows) > 6:
            samples += '\n…'
        folder_id, name = self.trail[-1]
        self.status('已读取分享内容，尚未转存。')
        if messagebox.askyesno('确认转存到网盘', f'{samples}\n\n将全部 {len(rows)} 项转存到网盘「{name}」？'
                               '\n会占用网盘容量。转存后可选择文件下载。', parent=self.root, default='no'):
            self.run('正在转存，请勿重复提交…', lambda: self.client.save_share(preview, folder_id),
                     lambda _: self.navigate(self.trail), can_stop=False)

    def download(self):
        selected = [self.rows[int(key)] for key in self.tree.selection()]
        dest = self.dest
        self.client.workers = int(self.workers.get())
        self.client.mode = lambda label, host: self.events.put(('mode', (label, host)))
        self.client.activity = lambda label, host: self.events.put(('activity', (label, host)))
        self.client.recovered = (lambda name: self.events.put(('recovered', name))) if self.lite else None
        self.client.keep_original = self.lite
        last = 0
        def progress(idx, name, done, total):
            nonlocal last
            now = time.monotonic()
            if done in (0, total) or now - last >= 0.15:
                self.events.put(('progress', (idx, name, done, total)))
                last = now

        def finished(count):
            self.progress['value'] = 100
            if self.recovered:
                self.node.configure(text='已按原名保留')
                self.stats.configure(text=f'已保存 {count} 个文件，其中 {len(self.recovered)} 个文件的 MD5 不符')
                self.notice.configure(text='内容可能有误，核实前请勿运行程序或脚本。', fg=ERROR)
                self.root.title(f'{self.title}   ·   已保存，有校验警告')
                return
            self.stats.configure(text='传输完成')
            self.status(f'已下载 {count} 个文件。保存位置见上方。')
            self.root.title(f'{self.title}   ·   下载完成' if count else f'{self.title}   ·   空目录')

        self.run('正在准备下载…',
                 lambda: self.client.download_items(selected, dest, progress, self.cancelled.is_set), finished)
        self.stop.configure(text='暂停')

    def stop_job(self):
        self.cancelled.set()
        self.status('正在停止，请等待当前请求结束…')

    def close(self):
        if self.busy:
            if not self.can_stop:
                self.status('转存已提交，请等待结果。')
                return
            self.closing = True
            self.stop_job()
            return
        self.root.after_cancel(self.poll_id)
        self.client = None
        self.root.destroy()


def configure_runtime(internal, program_files):
    driver = internal / 'playwright/driver'
    node = driver / 'node.exe'
    if (driver/'use-system-node').is_file():
        if not program_files:
            raise QuarkError('无法定位系统 Node.js，请使用完整版。')
        node = program_files / 'nodejs/node.exe'
        if not node.is_file():
            raise QuarkError('轻量版需要 Program Files 下的 Node.js。请改用自带 Node.js 的完整版。')
    elif not node.is_file():
        raise QuarkError('安装包缺少 Node.js，请重新解压。')
    # Process-local only. Never search the working directory or PATH for a driver.
    os.environ['PLAYWRIGHT_NODEJS_PATH'] = str(node)
    os.environ.pop('NODE_OPTIONS', None)
    os.environ.pop('NODE_PATH', None)


def main():
    if os.name == 'nt':
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    if getattr(sys, 'frozen', False):
        folder = ctypes.create_unicode_buffer(260)
        result = ctypes.windll.shell32.SHGetFolderPathW(None, 0x26, None, 0, folder)
        try:
            configure_runtime(Path(sys._MEIPASS), Path(folder.value) if result == 0 and folder.value else None)
        except QuarkError as exc:
            root.withdraw()
            if sys.argv[1:] != ['--check']:
                messagebox.showerror('启动失败', str(exc), parent=root)
            root.destroy()
            sys.exit(1)
    if sys.argv[1:] == ['--check']:
        root.withdraw()
        try:
            app = App(root)
            root.update_idletasks()
            app.close()
            asyncio.run(check_network())
        except Exception:
            sys.exit(1)
        return
    app = App(root)
    if sys.argv[1:] == ['--login']:
        root.after(250, app.sign_in)
    root.mainloop()


async def check_phone_panel(page):
    """Open only the public phone tab. Never type or request a message."""
    await page.get_by_text('手机登录', exact=True).first.click(timeout=15000)
    frame = page.locator('iframe.mobile-container')
    form = page.frame_locator('iframe.mobile-container')
    for control in (form.get_by_placeholder('手机号', exact=True),
                    form.get_by_placeholder('短信验证码', exact=True),
                    form.get_by_text('获取短信验证码', exact=True).first):
        await control.wait_for(timeout=15000)
    fits = await frame.evaluate("""el => {
        const r = el.getBoundingClientRect();
        return Math.abs(r.width - el.offsetWidth) < 1 && r.left >= 0 && r.right <= innerWidth
            && r.top >= 0 && r.bottom <= innerHeight;
    }""")
    if not fits:
        raise QuarkError('手机登录区被缩放或裁切。')


async def check_network():
    """Opt-in packaging check using public resources, with no account or login."""
    import tempfile
    from playwright.async_api import async_playwright
    from download import stream_file
    from quark_login import HOME
    async with async_playwright() as pw:
        login = QuarkLogin(headless=True)
        browser = await login.open_browser(pw)
        try:
            context = await browser.new_context(accept_downloads=False, viewport={'width': 1024, 'height': 640})
            page = await context.new_page()
            await login.load_home(page)
            await page.get_by_text('扫码登录', exact=False).first.wait_for(timeout=15000)
            await check_phone_panel(page)
        finally:
            await browser.close()
    with tempfile.TemporaryDirectory() as temp:
        target = Path(temp) / 'favicon.ico'
        async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
            await stream_file(client, HOME + 'favicon.ico', target, {}, None, None,
                              lambda *_: None, lambda: False)
        if target.read_bytes()[:4] != b'\x00\x00\x01\x00':
            raise QuarkError('没有收到预期的图标内容。')


if __name__ == '__main__':
    main()
