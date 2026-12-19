"""Bounded parallel range requests with validated, credential-free checkpoints."""
import hashlib
import json
import os
import re
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path

import httpx

from quark_login import QuarkError
from download import check_cancel, download_url, publish, mark_internet

MIN_SIZE = 1024 * 1024
LANES = 8


@contextmanager
def request(client, url, headers, start, end, etag=None):
    headers = {**headers, 'Accept-Encoding': 'identity', 'Range': f'bytes={start}-{end}'}
    if etag:
        headers['If-Range'] = etag
    for _ in range(6):
        url = download_url(url)
        with client.stream('GET', url, headers=headers, follow_redirects=False) as response:
            if response.has_redirect_location:
                url = str(url.join(response.headers['location']))
                continue
            yield response
            return
    raise QuarkError('下载重定向次数过多。')


def validate(response, start, end, size, etag):
    h = response.headers
    if (response.status_code != 206 or h.get('content-range') != f'bytes {start}-{end}/{size}'
            or h.get('content-length', str(end-start+1)) != str(end-start+1)
            or h.get('content-encoding', 'identity').lower() != 'identity'
            or (etag and h.get('etag') != etag)):
        raise QuarkError(f'分段响应异常（HTTP {response.status_code}），未合并文件。请刷新后重试。')


@contextmanager
def exclusive(path):
    # Lock a separate byte so workers can write all ranges, including byte 0.
    if path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
        raise QuarkError('续传锁文件异常。')
    with path.open('a+b') as lock:
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise QuarkError('另一个任务正在下载此文件。') from None
        yield


def ranges(url, headers, target, fid, size, checksum, workers, proxy, report, cancelled, mode, bridge=None):
    if size < MIN_SIZE:
        return False
    if workers not in (1, 2, 4, 8):
        raise QuarkError('请选择 1、2、4 或 8 个下载线程。')
    check_cancel(cancelled)
    options = {'proxy': proxy}
    if bridge is not None:
        from chrome_link import ChromeTransport
        options = {'transport': ChromeTransport(bridge)}
    with httpx.Client(trust_env=False, timeout=30, **options) as client:
        with request(client, url, headers, 0, 0) as probe:
            if probe.status_code in (200, 400, 403, 405, 416, 501):
                return False
            validate(probe, 0, 0, size, None)
            etag = probe.headers.get('etag', '')
            if not re.fullmatch(r'"[!#-~]+"', etag):
                etag = None
            if not checksum and not etag:
                return False
            sample = probe.iter_bytes(2)
            if len(next(sample, b'')) != 1 or next(sample, b''):
                raise QuarkError('无法验证服务器分段能力。')
            host = probe.url.host

        key = json.dumps([fid, target.name, size, checksum or etag, LANES])
        stem = '.qpt-' + hashlib.sha256(key.encode()).hexdigest()[:32]
        base = target.parent / stem
        lockfile = base.with_suffix('.lock')
        with exclusive(lockfile):
            part = base.with_suffix('.part')
            state = base.with_suffix('.json')
            for path in (part, state):
                if path.is_symlink() or (path.exists() and
                        (not path.is_file() or path.stat().st_nlink != 1)):
                    raise QuarkError('续传文件路径异常，请换用空目录。')
            transfer(client, url, headers, part, state, size, etag, workers,
                     report, cancelled, mode, host)
            check_cancel(cancelled)
            if checksum:
                mode('正在校验', host)
                digest = hashlib.md5(usedforsecurity=False)
                with part.open('rb') as f:
                    while data := f.read(1024 * 1024):
                        check_cancel(cancelled)
                        digest.update(data)
                if digest.hexdigest() != checksum.lower():
                    state.unlink(missing_ok=True)
                    raise QuarkError('校验失败，未发布文件。下次将从头下载。')
            if part.stat().st_size != size:
                raise QuarkError('文件长度异常，未发布文件。')
            check_cancel(cancelled)
            mark_internet(part)
            publish(part, target)
            part.unlink(missing_ok=True)
            state.unlink(missing_ok=True)
        lockfile.unlink(missing_ok=True)
        return True


def transfer(client, url, headers, part, state, size, etag, workers,
             report, cancelled, mode, host):
    bounds = [(size * i // LANES, size * (i+1) // LANES) for i in range(LANES)]
    offsets = [0] * LANES
    hashes = [hashlib.sha256() for _ in bounds]
    if not part.exists():
        part.touch(exist_ok=False)
    elif state.exists() and state.stat().st_size < 4096:
        try:
            saved = json.loads(state.read_bytes())
        except (ValueError, RecursionError):
            saved = []
        if isinstance(saved, list) and len(saved) == LANES:
            mode('检查续传数据', host)
            with part.open('rb') as f:
                for i, (start, stop) in enumerate(bounds):
                    item = saved[i]
                    if not (isinstance(item, list) and len(item) == 2 and
                            type(item[0]) is int and 0 < item[0] <= stop-start):
                        continue
                    f.seek(start)
                    digest = hashlib.sha256()
                    left = item[0]
                    while left:
                        check_cancel(cancelled)
                        data = f.read(min(left, 1024 * 1024))
                        if not data:
                            break
                        left -= len(data)
                        digest.update(data)
                    if left == 0 and digest.hexdigest() == item[1]:
                        offsets[i], hashes[i] = item[0], digest

    pending = [i for i, (a,b) in enumerate(bounds) if offsets[i] != b-a]
    mode(f'{min(workers,len(pending))} 线程' + (' · 续传' if sum(offsets) else ''), host)
    report(sum(offsets), size)
    mutex = threading.Lock()
    failed = threading.Event()
    last = sum(offsets)

    def checkpoint():
        nonlocal last
        with tempfile.NamedTemporaryFile(dir=state.parent, mode='w', delete=False) as f:
            json.dump([[n, h.hexdigest()] for n, h in zip(offsets, hashes)], f)
        try:
            os.replace(f.name, state)
        finally:
            Path(f.name).unlink(missing_ok=True)
        last = sum(offsets)

    def worker(i):
        if failed.is_set():
            return
        check_cancel(cancelled)
        start, stop = bounds[i]
        pos = start + offsets[i]
        with request(client, url, headers, pos, stop-1, etag) as response:
            validate(response, pos, stop-1, size, etag)
            with part.open('r+b', buffering=0) as out:
                out.seek(pos)
                for chunk in response.iter_bytes(16 * 1024):
                    if failed.is_set():
                        return
                    check_cancel(cancelled)
                    if pos + len(chunk) > stop:
                        raise QuarkError('分段超出预期大小。')
                    if out.write(chunk) != len(chunk):
                        raise QuarkError('磁盘写入不完整。')
                    pos += len(chunk)
                    with mutex:
                        hashes[i].update(chunk)
                        offsets[i] += len(chunk)
                        report(sum(offsets), size)
                        if sum(offsets) - last >= 1024 * 1024:
                            checkpoint()
            if pos != stop:
                raise QuarkError('分段传输不完整，请重试续传。')

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(worker, i) for i in pending]
            try:
                for job in as_completed(futures):
                    job.result()
            finally:
                failed.set()
    finally:
        checkpoint()
