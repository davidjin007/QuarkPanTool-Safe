"""Windows entry point for the user-installed QuarkPanTool Chrome edition."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk
import winreg

from chrome_link import HOST, ORIGIN, Port, host_config
from desktop import App, FONT, WHITE, PANEL, TEAL, INK, MUTED
from quark_login import HOME

REGKEY = r'Software\Google\Chrome\NativeMessagingHosts' + '\\' + HOST
ROOT = Path(sys.executable if getattr(sys,'frozen',False) else __file__).resolve().parent


def registration(path, enable):
    root = winreg.HKEY_CURRENT_USER
    try:
        current = winreg.QueryValue(root, REGKEY)
    except FileNotFoundError:
        current = None
    if current is not None and Path(current) != path:
        raise ValueError('请先在旧版所在目录撤销登记，再登记此版本。')
    if enable and current is None:
        winreg.SetValue(root, REGKEY, winreg.REG_SZ, str(path))
    if not enable and current is not None:
        winreg.DeleteKey(root, REGKEY)


def open_chrome(url):
    for key in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        base = os.getenv(key)
        if base:
            exe = Path(base) / 'Google/Chrome/Application/chrome.exe'
            if exe.is_file():
                subprocess.Popen([str(exe), url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return
    messagebox.showinfo('请在 Chrome 中打开', url)


def setup(root):
    root.title('QuarkPanTool   ·   Chrome 连接设置   ·   Beta 5')
    root.iconbitmap(str(Path(__file__).with_name('favicon.ico')))
    root.resizable(False,False)
    root.configure(bg=WHITE)
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('TButton', font=(FONT,10), padding=(12,6), background=PANEL, foreground=INK)
    style.configure('Primary.TButton', foreground=WHITE, background=TEAL)
    style.map('Primary.TButton',background=[('active','#005651')])
    panel = tk.Frame(root,bg=WHITE,padx=30,pady=24)
    panel.pack()
    def label(text, size=10, color=MUTED, bold=False):
        return tk.Label(panel,text=text,fg=color,bg=WHITE,justify='left',
                        font=(FONT,size,'bold' if bold else 'normal'))
    def buttons(items):
        line = tk.Frame(panel,bg=WHITE)
        line.pack(anchor='w',pady=(7,15))
        for title, action, primary in items:
            ttk.Button(line,text=title,command=action,
                       style='Primary.TButton' if primary else 'TButton').pack(side='left',padx=(0,10))

    def change(enable):
        path=ROOT/'native.json'
        try:
            if enable:
                if not getattr(sys,'frozen',False) or json.loads(path.read_text('utf8')) != host_config():
                    raise ValueError('请在完整解压的程序目录运行 QuarkPanTool.exe。')
                if not messagebox.askokcancel('登记本机程序',
                        '仅为当前用户登记 Chrome 扩展的通信程序。不会安装扩展或读取 Cookie。\n\n'
                        + str(path) + '\n\n以后可在此撤销登记。',parent=root):
                    return
            registration(path,enable)
            status.configure(text='登记完成，请加载扩展。' if enable else '已撤销本机登记。')
        except (ValueError,OSError) as e:
            messagebox.showerror('未更改登记',str(e) if type(e) is ValueError else
                                 '请检查文件是否齐全、目录和当前用户权限。', parent=root)

    def copy_path():
        root.clipboard_clear()
        root.clipboard_append(str(ROOT/'chrome'))
        status.configure(text='已复制扩展目录。在「加载已解压的扩展程序」窗口粘贴即可。')

    label('用常用 Chrome 登录夸克',16,INK,True).pack(anchor='w')
    label('首次设置一次即可。请把整个解压目录保留在固定位置。').pack(anchor='w',pady=(3,18))
    label('1    允许 Chrome 在此电脑上启动下载器',11,INK,True).pack(anchor='w')
    buttons([('登记本机程序',lambda:change(True),True), ('撤销登记',lambda:change(False),False)])
    label('2    在常用 Chrome 配置中加载扩展',11,INK,True).pack(anchor='w')
    label('打开 chrome://extensions/，启用开发者模式，选择「加载已解压的扩展程序」。\n'
          '选择解压目录中的 chrome 文件夹。请只加载自己核对过的扩展。').pack(anchor='w')
    buttons([('复制扩展目录',copy_path,False),('打开扩展管理',lambda:open_chrome('chrome://extensions/'),False)])
    label('3    登录后点击 Chrome 工具栏的 QuarkPanTool 扩展',11,INK,True).pack(anchor='w')
    label('在夸克官网完成登录，回到扩展启动的下载器，点击「读取我的网盘」。').pack(anchor='w')
    buttons([('打开夸克官网',lambda:open_chrome(HOME),False)])
    status=label('登录状态由 Chrome 保管。下载器不需要手机号、验证码或 Cookie。',10,TEAL)
    status.pack(anchor='w')


def main():
    args=sys.argv[1:]
    if args and args[0] not in (ORIGIN,'--check'):
        return 2
    ctypes.windll.user32.SetProcessDPIAware()
    root=tk.Tk()
    if args and args[0]==ORIGIN:
        root.withdraw()
        port=Port()
        app=App(root,bridge=port)
        if port.closed.is_set():
            app.close()
            return 0
        root.deiconify()
        root.mainloop()
    elif args==['--check']:
        root.withdraw()
        setup(root)
        root.update_idletasks()
        root.destroy()
        if json.loads((ROOT/'native.json').read_text('utf8')) != host_config():
            return 1
        if not (ROOT/'chrome/manifest.json').exists() or (Path(__file__).parent/'playwright').exists():
            return 1
    else:
        setup(root)
        root.mainloop()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
