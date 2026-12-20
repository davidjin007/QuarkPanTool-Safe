"""Recovery fixtures have real MP4 box boundaries, no encoded user content."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from download import stream_file
from quark_login import QuarkError
from segments import ranges, MIN_SIZE


def box(kind, payload):
    return (len(payload) + 8).to_bytes(4, 'big') + kind + payload


def movie(payload=b'video', handler=b'vide'):
    track = box(b'mdia', box(b'hdlr', bytes(8) + handler + bytes(12)))
    return (box(b'ftyp', b'isom' + bytes(4) + b'isom') + box(b'mdat', payload)
            + box(b'moov', box(b'trak', track)))


class MediaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.target = self.folder / 'episode.mp4'
        self.url = 'https://dl.quark.cn/demo'
        self.saved = []

    async def single(self, data, *, expected=None, keep_original=False):
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=data))) as client:
            await stream_file(client, self.url, self.target, {}, expected or len(data),
                              '0'*32, lambda *_: None, lambda: False, recovered=self.saved.append,
                              keep_original=keep_original)

    async def test_keep_original_is_independent_of_extension_and_format(self):
        for name in ('剧集.S03E11.1080p.H.264.mkv', '字幕.ass', 'archive.tar.gz',
                     'file.Unknown', '无后缀', 'movie.MP4', 'sample.exe'):
            self.target = self.folder / name
            await self.single(b'synthetic bytes', keep_original=True)
            self.assertEqual(self.target.read_bytes(), b'synthetic bytes')
            self.assertEqual(self.saved[-1], name)
            if os.name == 'nt':
                self.assertIn('ZoneId=3', Path(str(self.target)+':Zone.Identifier').read_text())

    async def test_keep_original_rejects_incomplete_or_existing_file(self):
        with self.assertRaises(QuarkError):
            await self.single(b'short', expected=99, keep_original=True)
        self.assertFalse(self.target.exists())
        self.target.write_bytes(b'original')
        with self.assertRaises(FileExistsError):
            await self.single(b'new', keep_original=True)
        self.assertEqual(self.target.read_bytes(), b'original')
        self.assertFalse(self.saved)

    async def test_keep_original_requires_warning_callback(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=b'data'))) as client:
            with self.assertRaisesRegex(QuarkError, 'MD5'):
                await stream_file(client, self.url, self.target, {}, 4,
                                  '0'*32, lambda *_: None, lambda: False, keep_original=True)
        self.assertFalse(self.target.exists())

    async def test_single_disk_damage_still_blocks_original_name(self):
        import download
        original = download.can_retain
        def damage(temp, *args):
            temp.write_bytes(b'changed')
            return original(temp, *args)
        with patch('download.can_retain', side_effect=damage), self.assertRaisesRegex(QuarkError, '本地文件'):
            await self.single(b'example', keep_original=True)
        self.assertFalse(self.saved)
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_mismatched_mp4_keeps_original_name_and_warns(self):
        try:
            await self.single(movie())
        except QuarkError as exc:
            self.fail(f'Complete media was discarded: {exc}')
        self.assertEqual(self.target.read_bytes(), movie())
        self.assertEqual(self.saved, [self.target.name])
        if os.name == 'nt':
            self.assertIn('ZoneId=3', Path(str(self.target)+':Zone.Identifier').read_text())

    async def test_lite_recovery_does_not_change_strict_downloads(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=movie()))) as client:
            with self.assertRaisesRegex(QuarkError, 'MD5'):
                await stream_file(client, self.url, self.target, {}, len(movie()),
                                  '0'*32, lambda *_: None, lambda: False)
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_corrupt_container_or_wrong_length_remains_blocked(self):
        for data in (b'not a movie', movie()[:-1], movie(handler=b'soun'), movie(b'')):
            with self.subTest(length=len(data)), self.assertRaises(QuarkError):
                await self.single(data)
        with self.assertRaises(QuarkError):
            await self.single(movie(), expected=len(movie())+1)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertFalse(self.saved)

    async def test_no_recovery_for_executable_or_overwrite(self):
        self.target = self.folder / 'movie.mp4.exe'
        with self.assertRaises(QuarkError):
            await self.single(movie())
        self.assertFalse(self.target.exists())
        self.target = self.folder / 'movie.mp4'
        self.target.write_bytes(b'original')
        with self.assertRaises(FileExistsError):
            await self.single(movie())
        self.assertEqual(self.target.read_bytes(), b'original')
        self.assertFalse(self.saved)

    def test_parallel_recovery_removes_lock_and_state_after_close(self):
        data = movie(b'x'*MIN_SIZE)
        def handler(req):
            a,b = map(int,req.headers['range'][6:].split('-'))
            return httpx.Response(206, content=data[a:b+1], headers={
                'Content-Range': f'bytes {a}-{b}/{len(data)}', 'ETag':'"stable"'})
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch('segments.httpx.Client', return_value=client):
            try:
                ranges(self.url, {}, self.target, 'demo', len(data), '1'*32, 8, None,
                       lambda *_:None, lambda:False, lambda *_:None, recovered=self.saved.append)
            except QuarkError as exc:
                self.fail(f'Complete media was discarded: {exc}')
        self.assertEqual(self.saved, [self.target.name])
        self.assertEqual(self.target.read_bytes(), data)
        self.assertEqual(list(self.folder.iterdir()), [self.target])
