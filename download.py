"""QuarkPanTool fork. Restrict download requests, local paths and publication."""
import asyncio
import hashlib
import os
import re
import tempfile
from pathlib import Path, PureWindowsPath

import httpx

from quark_login import API, QuarkError
from media import is_video

# Retain the upstream QuarkPanTool 0ecfbb0 fallback only for file/download.
DESKTOP_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) quark-cloud-drive/2.5.56 Chrome/100.0.4896.160 '
              'Electron/18.3.5.12-a038f7b798 Safari/537.36 Channel/pckk_other_ch')


def api_data(response):
    if response.status_code == 401:
        raise QuarkError('登录已失效，请重新登录。')
    try:
        body = response.json()
    except ValueError:
        raise QuarkError(f'夸克返回了非预期内容（HTTP {response.status_code}）。') from None
    if not isinstance(body, dict):
        raise QuarkError('无法识别夸克的接口响应。')
    code = body.get('code', 0)
    if code == 31001:
        raise QuarkError('请重新登录夸克，再试一次。')
    if code == 23018:
        raise QuarkError('夸克仍限制此文件下载（23018），请使用官方客户端。')
    if code == 32003:
        raise QuarkError('网盘空间不足，请先检查已转存的文件。')
    if (response.status_code != 200 or body.get('status', 200) != 200
            or code != 0 or body.get('data') is None):
        safe_code = code if type(code) is int else '未知'
        raise QuarkError(f'请求未通过（HTTP {response.status_code}，夸克代码 {safe_code}）。请检查权限或提取码。')
    return body


def download_url(value):
    # Use the same URL parser as the transport, checking every redirect too.
    if not isinstance(value, str) or re.search(r'[\s\\\x00-\x1f\x7f]', value):
        raise QuarkError('下载地址格式异常。')
    try:
        url = httpx.URL(value)
    except (httpx.InvalidURL, ValueError):
        raise QuarkError('下载地址无法识别。') from None
    if (url.scheme != 'https' or url.port is not None or url.userinfo
            or not re.fullmatch(rb'(?:[a-z0-9-]+\.)*quark\.cn', url.raw_host)):
        raise QuarkError('已拦截非夸克 HTTPS 下载地址。')
    return url


def component(name):
    if (not isinstance(name, str) or not name or name.endswith(('.', ' '))
            or re.search(r'[\x00-\x1f<>:"/\\|?*\u202a-\u202e\u2066-\u2069]', name)
            or PureWindowsPath(name).drive
            or re.fullmatch(r'(?i)(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])',
                            name.split('.')[0].rstrip())
            or name.lower().startswith('.qpt-')
            or name.lower() in ('desktop.ini', 'autorun.inf')):
        raise QuarkError('文件名或目录名不适用于 Windows，已停止写入。')
    return name


def local_folder(root, parts):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    folder = root
    for part in parts:
        folder = folder / component(part)
        if folder.is_symlink() or getattr(folder, 'is_junction', lambda: False)():
            raise QuarkError('目标目录包含链接，请另选保存位置。')
        folder.mkdir(exist_ok=True)
        if folder.resolve() != folder or not folder.resolve().is_relative_to(root):
            raise QuarkError('目录超出保存位置。')
    return folder


def check_cancel(cancelled):
    if cancelled():
        raise QuarkError('操作已停止，之前完成的文件已保留。')


def mark_internet(temp):
    if os.name == 'nt':
        # Preserve the Windows Internet zone on NTFS, without the signed URL.
        try:
            with open(str(temp) + ':Zone.Identifier', 'w', encoding='ascii') as zone:
                zone.write('[ZoneTransfer]\nZoneId=3\n')
        except OSError:
            raise QuarkError('无法标记网络文件来源，请换用本地 NTFS 文件夹。') from None


def publish(temp, target):
    # Windows rename and POSIX hard-link both fail on an existing destination.
    if os.name == 'nt':
        os.rename(temp, target)
    else:
        os.link(temp, target)


def reject_error_page(response, target):
    kind = response.headers.get('content-type', '').split(';')[0].lower().strip()
    if (kind in ('text/html', 'application/json', 'application/xml', 'text/xml')
            and 'attachment' not in response.headers.get('content-disposition', '').lower()
            and target.suffix.lower() not in ('.htm', '.html', '.json', '.xml')):
        raise QuarkError('服务器返回了网页或错误信息，已放弃保存。')


def can_retain(temp, target, size, recovered, keep_original):
    # A warning sink is mandatory. Preserve MP4-only behaviour for older callers.
    return callable(recovered) and (keep_original or (
        target.suffix.lower() == '.mp4' and is_video(temp, size)))


async def stream_file(client, value, target, headers, expected, checksum, report, cancelled,
                      recovered=None, *, keep_original=False):
    url = download_url(value)
    for _ in range(6):
        check_cancel(cancelled)
        async with client.stream('GET', url, headers={**headers, 'Accept-Encoding': 'identity'},
                                 follow_redirects=False) as response:
            if response.has_redirect_location:
                url = download_url(str(url.join(response.headers['location'])))
                continue
            if response.status_code != 200 or response.headers.get('content-range'):
                raise QuarkError(f'未收到完整文件（HTTP {response.status_code}），请刷新后重试。')
            reject_error_page(response, target)
            if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                raise QuarkError('下载响应编码异常，已放弃保存。')
            length = response.headers.get('content-length')
            if expected is None:
                if not length or not length.isdecimal():
                    raise QuarkError('下载响应缺少文件大小。')
                expected = int(length)
            if length is not None and (not length.isdecimal() or int(length) != expected):
                raise QuarkError('服务器报告的大小与网盘记录不一致，请刷新后重试。')
            digest = hashlib.md5(usedforsecurity=False) if checksum else None
            written = 0
            temp = None
            try:
                with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.part', delete=False) as out:
                    temp = Path(out.name)
                    async for chunk in response.aiter_bytes(16 * 1024):
                        check_cancel(cancelled)
                        written += len(chunk)
                        if written > expected:
                            raise QuarkError('文件超出预期大小，已停止下载。')
                        out.write(chunk)
                        if digest:
                            digest.update(chunk)
                        report(written, expected)
                check_cancel(cancelled)
                if written != expected:
                    raise QuarkError('文件长度不符，未保存。请刷新后重试。')
                mismatch = digest is not None and digest.hexdigest() != checksum.lower()
                if mismatch:
                    if not can_retain(temp, target, expected, recovered, keep_original):
                        raise QuarkError('下载内容的 MD5 与网盘记录不一致，未保存。请刷新核对文件。')
                    # Confirm the disk copy still matches the received stream.
                    with temp.open('rb') as f:
                        disk = hashlib.md5(usedforsecurity=False)
                        while data := f.read(1024 * 1024):
                            check_cancel(cancelled)
                            disk.update(data)
                    if disk.digest() != digest.digest():
                        raise QuarkError('本地文件与接收数据不一致，未保存。')
                    check_cancel(cancelled)
                mark_internet(temp)
                publish(temp, target)
                if mismatch:
                    recovered(target.name)
                return
            finally:
                if temp is not None:
                    temp.unlink(missing_ok=True)
    raise QuarkError('下载重定向次数过多。')


class DownloadMixin:
    activity = None
    recovered = None
    keep_original = False

    def network(self, **options):
        if self.bridge is not None:
            from chrome_link import ChromeTransport
            return httpx.AsyncClient(trust_env=False, transport=ChromeTransport(self.bridge), **options)
        return httpx.AsyncClient(trust_env=False, proxy=self.proxy, **options)

    async def list_folder(self, fid='0', cancelled=lambda: False):
        result, seen = [], set()
        for page in range(1, 10001):
            check_cancel(cancelled)
            body = await self.get_sorted_file_list(
                fid, page=str(page), size='100', fetch_total='1', sort='file_type:asc,file_name:asc')
            rows = body['data']['list']
            meta = body.get('metadata') or {}
            total = int(meta.get('_total', -1))
            for row in rows:
                if not row['fid'] or row['fid'] in seen:
                    raise QuarkError('网盘目录发生变化，请刷新后重试。')
                seen.add(row['fid'])
                result.append(row)
            if total >= 0 and len(result) >= total:
                return result
            if total < 0 and len(rows) < int(meta.get('_size', 100)):
                return result
            if not rows:
                break
        raise QuarkError('未能完整列出目录，请刷新后重试。')

    async def download_one(self, client, row, folder, report, cancelled, folders_map=None):
        params = dict(pr='ucpro', fr='pc', sys='win32', ve='2.5.56', ut='', guid='')
        check_cancel(cancelled)
        headers = httpx.Headers(self.headers)
        headers['accept'] = 'application/json, text/plain, */*'
        payload = {'fids': [row['fid']]}
        response = await client.post(API + 'file/download', params=params, json=payload, headers=headers)
        try:
            body = response.json()
        except ValueError:
            body = None
        if (self.bridge is None and response.status_code in (200, 400, 403) and isinstance(body, dict)
                and body.get('code') == 23018):
            check_cancel(cancelled)
            headers['user-agent'] = DESKTOP_UA
            response = await client.post(API + 'file/download', params=params, json=payload, headers=headers)
        items = api_data(response)['data']
        if not isinstance(items, list) or len(items) != 1:
            raise QuarkError('没有取得文件下载地址。')
        info = items[0]
        name = component(row.get('file_name', info.get('file_name')))
        if folders_map is not None:
            parent = info.get('pdir_fid')
            parts = []
            while parent in folders_map:
                if len(parts) >= 100:
                    raise QuarkError('目录重复或嵌套过深。')
                parts.append(folders_map[parent]['file_name'])
                parent = folders_map[parent]['pdir_fid']
            folder = local_folder(folder, reversed(parts))
        target = folder / name
        if os.path.lexists(target):
            raise QuarkError('存在同名文件，请另选空目录或先移走同名文件。')
        if (info.get('fid', row['fid']) != row['fid'] or info.get('file_name', name) != name
                or row.get('dir') or info.get('dir')):
            raise QuarkError('文件信息有变化，请先刷新。')
        size = row.get('size', info.get('size'))
        if not str(size).isdecimal() or int(size) != int(info.get('size', size)):
            raise QuarkError('文件大小缺失或有变化，请先刷新。')
        # Keep the original spelling for compatibility with existing checkpoint keys.
        checksums = [value for value in (row.get('md5'), info.get('md5'))
                     if isinstance(value, str) and re.fullmatch('[a-fA-F0-9]{32}', value)]
        if len({value.lower() for value in checksums}) > 1:
            raise QuarkError('文件列表和下载接口的 MD5 不一致，尚未下载。请刷新文件列表。')
        checksum = checksums[0] if checksums else None
        from segments import ranges
        if await asyncio.to_thread(ranges, info['download_url'], self.headers, target, row['fid'], int(size),
                                   checksum, self.workers, self.proxy, report, cancelled, self.mode,
                                   self.bridge, self.activity, self.recovered, keep_original=self.keep_original):
            return
        self.mode('单连接', download_url(info['download_url']).host)
        report(0, int(size))
        await stream_file(client, info['download_url'], target, self.headers,
                          int(size), checksum, report, cancelled, self.recovered, keep_original=self.keep_original)

    async def download_items(self, rows, destination, report, cancelled=lambda: False):
        # Iterate every sibling even when a folder at the same level is empty.
        pending = [(row, ()) for row in reversed(rows)]
        visited, count = set(), 0
        async with self.network(timeout=30) as client:
            while pending:
                check_cancel(cancelled)
                row, parts = pending.pop()
                name = component(row['file_name'])
                if row.get('dir'):
                    if row['fid'] in visited or len(parts) >= 100:
                        raise QuarkError('目录重复或嵌套过深，已停止。')
                    visited.add(row['fid'])
                    child = parts + (name,)
                    local_folder(destination, child)
                    children = await self.list_folder(row['fid'], cancelled)
                    pending.extend((r, child) for r in reversed(children))
                    continue
                folder = local_folder(destination, parts)
                report(count + 1, name, 0, int(row.get('size', 0)))
                def progress(done, total):
                    report(count + 1, name, done, total)
                for attempt in range(2):
                    try:
                        await self.download_one(client, row, folder, progress, cancelled)
                        break
                    except httpx.TransportError:
                        if attempt:
                            raise
                        await asyncio.sleep(1)
                count += 1
        return count
