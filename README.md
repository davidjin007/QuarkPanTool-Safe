# QuarkPanTool · Windows 下载版

这是 [ihmily/QuarkPanTool](https://github.com/ihmily/QuarkPanTool/tree/0ecfbb0152da0d3364bbee32cbf30a1b0ab31b4a) 的非官方改造版，沿用 [Apache 2.0](LICENSE)。本版新增中文桌面窗口，重写了登录和下载流程。仓库名中的 Safe 表示改造目标，不代表独立安全认证。

## Beta 7 · 独立登录版

[下载 Windows x64 测试包](https://github.com/davidjin007/QuarkPanTool-Safe/releases/tag/v0.1.0-beta.7)。沿用 Beta 4 的独立窗口。完整解压到新目录，保留同级 `_internal`，双击 `QuarkPanTool.exe`。无需扩展、登记本机程序或管理员权限。测试包未签名，请核对 SHA-256。

Beta 7 保留系统显示比例，勾选「加宽手机登录区」也不会强制切换到 100%。加宽时登录框随可用空间调整，整页刷新后自动恢复所选布局。若只刷新了验证组件，外层布局保持不变。本版只调整外层页面，无法保证官网验证成功或短信送达。需要回退时可单独解压 [Beta 6](https://github.com/davidjin007/QuarkPanTool-Safe/releases/tag/v0.1.0-beta.6)。

1. 点「登录夸克网盘」。默认先尝试启动 Chrome，无法启动再试 Edge。也可从「临时窗口」手选浏览器。只使用本次新开的临时窗口，不复用日常浏览器里的会话。默认直连。
2. 在夸克官网点「手机登录」。窗口较窄时，程序会重新排列外层内容，避免手机登录框跟着整页缩小或右侧被裁切。仍显示不全时可关闭登录窗口，勾选「加宽手机登录区」重开。本人在官网完成验证，或使用夸克 App 扫码。
3. 出现「验证失败」时先看下载器底部有没有网络或 HTTP 错误。出现 429 请稍后再试，避免反复发送。若官网已经提示发送成功但未收到，请检查短信拦截或联系夸克。程序无法确认短信送达。反馈只需要浏览器、失败步骤和提示文字，请勿发送账号、验证码或完整截图。

下载、续传和本地构建见下方「独立版使用说明」。Beta 5 扩展版仍可单独使用。不要将两个版本解压到同一目录。

### Beta 6 和 Beta 7 下载速度与分段

- 原来每个分段下载任务固定分 8 段。当各连接速度不一致，快线程可能提前用完可领取的任务。新版对新任务按文件大小分段，低于 128 MiB 分 8 段，128 MiB 到不足 256 MiB 分 16 段，达到 256 MiB 分 32 段。线程上限不变。旧版断点继续按 8 段恢复，测试新策略请用新的空目录从头下载。
- 「2/4 线程」表示设置上限为 4，目前最多有 2 段能同时下载，包含可能正在等待网络的线程。「4/4」不保证每条连接都在传数据。分段数量增加会多发一些范围请求，不能保证提速。进度靠近末尾时并行任务仍会减少。
- 比较速度时请保持同一文件、网络和线程数，记录降速时的完成百分比、实时速度和线程显示。续传数据核验和最终校验属于本地操作。显示「单连接」时不会使用分段队列。

## Beta 5 · 常用 Chrome 登录版

[下载 Windows x64 测试包](https://github.com/davidjin007/QuarkPanTool-Safe/releases/tag/v0.1.0-beta.5)。这个版本使用 Chrome 扩展和本机通信，不包含 Playwright。安装包未签名。扩展只需在你登录夸克的那份 Chrome 个人资料中加载一次。

### 第一次设置

1. 将 ZIP 完整解压到自己可控的固定目录，保留同级的 `_internal`、`native.json` 和 `chrome`。先核对 SHA-256。不要在 ZIP 内直接运行。
2. 双击 `QuarkPanTool.exe`，点「登记本机程序」并确认。它只在当前 Windows 用户下登记本程序路径，不安装扩展。点「复制扩展目录」。
3. 在平时用的 Chrome 地址栏输入 `chrome://extensions/`，开启「开发者模式」，点「加载已解压的扩展程序」，粘贴刚才的路径，选择含有 `manifest.json` 的 **chrome** 文件夹。核对扩展 ID 为 `hkmndceakaipacjmfaabdmmfmpfadccb`。如 Chrome 由组织管理且不允许加载，请联系管理员。
4. 在同一个 Chrome 个人资料中打开[夸克网盘](https://pan.quark.cn/)，按官网要求完成登录。点工具栏拼图图标中的「QuarkPanTool · 连接桌面下载器」，再在新打开的下载窗口点「读取我的网盘」。如果已经登录，可直接点击扩展。之后从扩展启动即可。

### 使用和恢复

- 直接双击 EXE 打开的是设置页。下载器由扩展启动。连接成功后请保持 Chrome 运行。账号变化或退出时，先断开下载器再重新连接，避免向错误的账号转存。
- 如果显示未连接，请确认加载的扩展与 EXE 版本相同，登记路径没有移动。升级或搬迁前先在旧目录点「撤销登记」，再移除旧扩展。若旧目录已丢失，可恢复原目录后撤销。卸载时同样先撤销登记，在 Chrome 移除扩展，再处理程序目录。
- 文件请求跟随 Chrome 网络和站点权限。扩展不读取或导出 Cookie。Chrome 的 Cookie 限制、站点权限或夸克对第三方请求的限制可能导致读取失败。若登录失效，请在同一个 Chrome 个人资料里重新登录。无需复制 Cookie、验证码或打开调试端口。
- 仍支持多选、文件夹下载、分享预览与确认转存、实时速度、分段和续传。选同一文件和原保存位置可尝试续传。仅支持直接返回文件内容的夸克 HTTPS 地址，遇重定向拒绝跟随。网页下载受账号权限限制，若出现 23018 请用官方客户端。Chrome 版不会模拟其他客户端身份。
- 二次开发入口为 `chrome_app.py`、`chrome_link.py` 和 `chrome/`。本机登记、连接权限和隐私边界见 [SECURITY.md](SECURITY.md)。

### Chrome 版构建

Windows x64、CPython 3.13、Node.js 24 和 uv。先选择未使用过的版本号。脚本只打包和执行隔离测试，不写注册表、不安装扩展、不登录账号。构建不调用 Beta 4 的 Playwright 布局专用测试。

```powershell
uv venv --python 3.13 --no-project .venv
uv pip sync --python .venv/Scripts/python.exe --only-binary :all: --require-hashes chrome-windows.lock
.venv/Scripts/python.exe build_windows.py v0.1.0-beta.5 --chrome
```

## 独立版使用说明（Beta 7、Beta 6 和 Beta 4）

[Beta 4 发布页](https://github.com/davidjin007/QuarkPanTool-Safe/releases/tag/v0.1.0-beta.4) 提供独立临时登录版。与 Chrome 版分开保存。

1. 从[本仓库 Releases](https://github.com/davidjin007/QuarkPanTool-Safe/releases) 下载 Windows x64 ZIP。解压整个目录，保留 `_internal`，双击 `QuarkPanTool.exe`。需要已安装的 Edge 或 Chrome。测试版未签名，无需管理员权限。
2. 点「登录夸克网盘」。在新开的 [夸克官网](https://pan.quark.cn/) 选择「手机登录」，输入手机号和短信验证码，或使用夸克 App 扫码。只在官网输入信息。成功后登录窗口会自动关闭，下载器显示「我的网盘」。
3. 双击文件夹进入，选中文件或文件夹，按 Ctrl 或 Shift 多选。通过「更改目录」选择本地 NTFS 文件夹，然后点「下载所选」。默认路径是用户主目录下的 `Downloads\QuarkPanTool`。进度条显示当前文件进度。首次使用建议先试一个小文件。
4. 对他人分享的授权文件，先进入目标网盘目录，点「转存分享」，粘贴链接和提取码。支持 `?pwd=1234` 或「提取码 1234」。确认后会转存全部项目，占用网盘容量。完成后再选文件下载。自己的文件可直接选取。
5. 点「退出登录」或关闭下载器即丢弃本地会话。下次使用需要重新登录。

### 下载和登录设置

- 默认直连，临时登录浏览器、网盘接口和下载使用相同的网络模式。可在登录前选「系统代理」，使用 Windows 手动配置的 HTTP 代理。暂不支持 PAC、认证代理或 SOCKS。直连仍受系统路由、TUN 或 VPN 影响，不指定出口地区。
- 单文件默认 4 线程，可选 1、2、4、8。至少 1 MiB 的文件先检查字节范围支持。若既无强 ETag 也无有效 MD5，或不支持分段，则回退单连接，从头下载。显示传输模式、节点域名、最近约 4 秒的实时速度、本次平均速度和当前文件剩余时间。线程数是并发上限，无法保证提速。
- 分段任务点「暂停」后，保持保存路径不变，重新选中同一文件点「下载所选」。重启后也能续传，可以更换线程数。批量下载请只选择未完成的文件，保持各文件所在的本地目录一致。单连接模式和旧版本的临时文件不能续传。
- Beta 4 登录窗口默认最大化，保留官网原始布局和系统缩放。仅在显示不全时，关闭临时登录窗口并勾选「加宽手机登录区」重新登录，可使用 Beta 3 的加宽布局。滑块验证由官网处理。若拖动后提示验证失败，请避免连续请求短信，可改用同一窗口的官网扫码登录。不要把验证码、Cookie 或二维码发给他人。

### 限制与恢复

- 下载使用当前账号。遇到 23018 时，按上游逻辑，用桌面客户端的 User-Agent 重试一次下载地址请求。若仍被拒绝，请使用官方客户端。不能保证速度、文件大小上限或接口长期可用。下载地址仅接受 HTTPS 的 quark.cn 及子域，其他 CDN 会被拒绝。
- 顺序下载，保留子目录。遇到同名文件、非法路径、网络重试后仍失败或校验不符时，批次会停止，保留之前完成的文件。换空目录或只选择未完成的项目重试。停止操作会等待当前网络请求结束。强制结束进程可能留下随机名的 `.part` 文件。
- 转存请求提交后无法在本工具中撤回。如遇超时或报错，先刷新网盘，确认已转存的内容再重试。
- 不读取旧版 Cookie 文件。程序不会清除旧版本留在别处的凭证或浏览器配置。详见 [安全说明](SECURITY.md)。
- 上游命令行入口 `python quark.py` 仍保留转存、生成分享、切换目录等操作。批量输入请自行创建本地 `url.txt`，每行一条链接。命令行会读写本地配置及分享记录。日常下载推荐桌面入口。

### 独立版源码与复核

基线为上游 main 的 `0ecfbb0152da0d3364bbee32cbf30a1b0ab31b4a`。保留上游提交历史和许可证。登录在 `quark_login.py`，接口在 `quark.py`，下载与落盘在 `download.py`，窗口在 `desktop.py`。本项目不会自动更新。

Windows x64、CPython 3.13、Node.js 24、PowerShell 和 uv 环境下，进入本仓库运行以下命令。

```powershell
uv venv --python 3.13 --no-project .venv
uv pip sync --python .venv/Scripts/python.exe --index-url https://pypi.org/simple --only-binary :all: --require-hashes windows.lock
.venv/Scripts/python.exe -m unittest discover -s tests -v
.venv/Scripts/python.exe desktop.py
```

本地构建使用新版本号，例如以下命令。脚本先做离线测试，再打包、执行联网自检并生成 ZIP 和 SHA-256 文件。不会推送仓库或发布 Release。

```powershell
.venv/Scripts/python.exe build_windows.py v0.1.0-beta.7
```

`desktop.py --check` 和 `QuarkPanTool.exe --check` 会创建隐藏窗口，在独立的无头浏览器里检查夸克登录页，并用下载模块取回官网公开图标到临时目录。Beta 6 起还会切换到「手机登录」，检查手机号框、验证码框、获取按钮和外框尺寸。自检不填手机号、不发送短信、不操作滑块，也不验证登录后下载。返回 0 表示检查通过。普通启动不会自动联网登录，`--login` 可以直接打开登录页。

维护时通过 `git fetch upstream main` 检查上游变化，在本地分支审查。修改依赖后重新生成带哈希的 Windows 锁文件，再做离线测试、联网自检和授权小文件实测。发布时只上传新版本 ZIP 和校验文件，保留旧版便于回退。不要提交本地数据或浏览器配置。
