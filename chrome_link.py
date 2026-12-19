"""Chrome Native Messaging client. No TCP listener or account credentials."""
import asyncio
import base64
import itertools
import json
import os
import queue
import struct
import threading

import httpx

from quark_login import QuarkError

ORIGIN = 'chrome-extension://hkmndceakaipacjmfaabdmmfmpfadccb/'
HOST = 'com.quarkpantool.desktop'
DISCONNECTED = '已与 Chrome 断开。请在 Chrome 中重新点击扩展图标。'


def host_config():
    return dict(name=HOST, description='QuarkPanTool desktop', path='QuarkPanTool.exe',
                type='stdio', allowed_origins=[ORIGIN])


def frame(payload):
    raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
    if len(raw) >= 1024*1024:
        raise QuarkError('请求过大，请减少本次选择的项目。')
    return struct.pack('<I', len(raw)) + raw


def read_frame(read):
    def exact(n):
        data = bytearray()
        while len(data) < n:
            block = read(n-len(data))
            if not block:
                raise EOFError
            data.extend(block)
        return data
    length, = struct.unpack('<I', exact(4))
    if not 0 < length <= 4*1024*1024:
        raise ValueError
    return json.loads(exact(length))


class Port:
    def __init__(self):
        if os.name == 'nt':
            import msvcrt
            for fd in (0, 1):
                msvcrt.setmode(fd, os.O_BINARY)
        self.sequence = itertools.count(1)
        self.pending = {}
        self.closed = threading.Event()
        self.focus = threading.Event()
        self.lock = threading.Lock()
        self.output = threading.Lock()
        threading.Thread(target=self.listen, daemon=True).start()
        self.send(dict(op='ready'))

    def listen(self):
        try:
            while True:
                msg = read_frame(lambda n: os.read(0,n))
                if msg.get('focus') is True:
                    self.focus.set()
                    continue
                with self.lock:
                    slot = self.pending.get(msg['id'])
                if slot:
                    slot.put(msg)
        except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError):
            pass
        finally:
            with self.lock:
                self.closed.set()
                for slot in self.pending.values():
                    slot.put(None)

    def send(self, message):
        data = memoryview(frame(message))
        try:
            with self.output:
                while data:
                    n = os.write(1,data)
                    if not n:
                        raise BrokenPipeError
                    data = data[n:]
        except OSError:
            raise QuarkError(DISCONNECTED) from None

    def call(self, op, **kwargs):
        slot = queue.SimpleQueue()
        with self.lock:
            if self.closed.is_set():
                raise QuarkError(DISCONNECTED)
            key = next(self.sequence)
            self.pending[key] = slot
        try:
            self.send(dict(op=op, id=key, **kwargs))
            msg = slot.get(timeout=40)
            if not msg:
                raise QuarkError(DISCONNECTED)
            if msg.get('error'):
                raise QuarkError('Chrome 请求失败。请检查夸克登录状态、扩展站点权限和网络。')
            return msg['result']
        except queue.Empty:
            raise QuarkError('Chrome 响应超时。请关闭此窗口后重新连接。') from None
        finally:
            with self.lock:
                self.pending.pop(key, None)


def request_message(req):
    message = {'method': req.method, 'url': str(req.url)}
    if req.method == 'POST':
        message['body'] = json.loads(req.content)
    for name, key in [('range','range'), ('if-range','etag')]:
        if name in req.headers:
            message[key] = req.headers[name]
    return message


class PipeStream(httpx.SyncByteStream, httpx.AsyncByteStream):
    def __init__(self, port, key):
        self.port, self.key = port, key

    def pull(self):
        value = self.port.call('read',stream=self.key)['chunk']
        return base64.b64decode(value, validate=True)

    def __iter__(self):
        while chunk := self.pull():
            yield chunk

    async def __aiter__(self):
        while chunk := await asyncio.to_thread(self.pull):
            yield chunk

    def close(self):
        if self.key:
            key, self.key = self.key, None
            try:
                self.port.call('close',stream=key)
            except QuarkError:
                pass

    async def aclose(self):
        await asyncio.to_thread(self.close)


class ChromeTransport(httpx.BaseTransport, httpx.AsyncBaseTransport):
    def __init__(self, port):
        self.port = port

    def handle_request(self, request):
        meta = self.port.call('open', **request_message(request))
        if 'json' in meta:
            return httpx.Response(meta['status'], json=meta['json'])
        return httpx.Response(meta['status'], headers=meta['headers'],
                              stream=PipeStream(self.port, meta['stream']))

    async def handle_async_request(self, request):
        return await asyncio.to_thread(self.handle_request, request)
