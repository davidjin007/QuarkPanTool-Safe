import hashlib
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from desktop import Meter
from quark_login import QuarkError
from segments import ranges, MIN_SIZE

CLIENT = httpx.Client


class Ranges(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / 'test.bin'
        self.data = bytes(range(251)) * 5000
        self.assertGreater(len(self.data), MIN_SIZE)
        self.tag = '"version1"'
        self.requests = []
        self.progress = []
        self.threads = set()
        self.cancel = threading.Event()
        self.md5 = hashlib.md5(self.data, usedforsecurity=False).hexdigest()

    def handler(self, req):
        start, end = map(int,req.headers['range'][6:].split('-'))
        if end:
            self.threads.add(threading.get_ident())
            self.requests.append((start,end))
            time.sleep(.01)
        return httpx.Response(206, content=self.data[start:end+1],
                              headers={'Content-Range':f'bytes {start}-{end}/{len(self.data)}',
                                       'ETag': self.tag})

    def run_transfer(self, handler=None, pause=False, workers=4, **options):
        def report(done,total):
            self.progress.append(done)
            if pause and done >= 65536:
                self.cancel.set()
        with patch('segments.httpx.Client',side_effect=lambda **kw: CLIENT(
                transport=httpx.MockTransport(handler or self.handler), **kw)):
            return ranges('https://dl.quark.cn/data?sign=SECRET', {'cookie':'SECRET'},
                          self.target,'fid',len(self.data),self.md5,workers,None,report,
                          self.cancel.is_set,lambda *_:None, **options)

    def test_large_file_queue_has_more_work_without_extra_threads(self):
        from segments import lane_count
        self.assertEqual([lane_count(mib * MIN_SIZE) for mib in (1, 127, 128, 255, 256, 8192)],
                         [8, 8, 16, 16, 32, 32])
        changes = []
        with patch('segments.lane_count', return_value=32):
            self.assertTrue(self.run_transfer(activity=lambda label, host: changes.append(label)))
        self.assertEqual(len(self.requests), 32)
        self.assertLessEqual(len(self.threads), 4)
        self.assertEqual(changes, ['3/4 线程', '2/4 线程', '1/4 线程'])
        self.assertEqual(self.target.read_bytes(),self.data)

    def test_eight_lane_checkpoint_still_resumes_after_queue_upgrade(self):
        with self.assertRaises(QuarkError):
            self.run_transfer(pause=True,workers=1)
        paused = self.progress[-1]
        self.cancel.clear()
        self.requests.clear()
        with patch('segments.lane_count', return_value=32):
            self.assertTrue(self.run_transfer(workers=8))
        self.assertEqual(len(self.requests), 8)
        self.assertEqual(sum(b-a+1 for a,b in self.requests),len(self.data)-paused)
        self.assertEqual(self.target.read_bytes(), self.data)

    def test_fine_queue_resume_does_not_redownload_checked_bytes(self):
        with patch('segments.lane_count', return_value=32):
            with self.assertRaises(QuarkError):
                self.run_transfer(pause=True,workers=4)
            paused = self.progress[-1]
            self.cancel.clear()
            self.requests.clear()
            self.assertTrue(self.run_transfer(workers=2))
        self.assertEqual(sum(b-a+1 for a,b in self.requests),len(self.data)-paused)
        self.assertEqual(self.target.read_bytes(), self.data)

    def test_no_meter_drop_after_ten_minutes_at_constant_throughput(self):
        meter = Meter(0,0)
        for t in range(1, 901):
            self.assertIn('实时 500.0 KB/s', meter.read(t*500*1024, 1024**3, t))

    def test_real_worker_threads_and_exact_bytes(self):
        self.assertTrue(self.run_transfer())
        self.assertGreater(len(self.threads),1)
        self.assertLessEqual(len(self.threads),4)
        self.assertEqual(self.target.read_bytes(),self.data)
        self.assertEqual(self.progress, sorted(self.progress))
        self.assertEqual(list(self.target.parent.iterdir()),[self.target])

    def test_pause_then_resume_with_changed_worker_count(self):
        with self.assertRaises(QuarkError):
            self.run_transfer(pause=True,workers=1)
        self.assertFalse(self.target.exists())
        state = next(self.target.parent.glob('*.json'))
        self.assertNotIn('SECRET',state.read_text())
        paused = self.progress[-1]
        self.cancel.clear()
        self.requests.clear()
        self.assertTrue(self.run_transfer())
        self.assertEqual(sum(b-a+1 for a,b in self.requests), len(self.data)-paused)
        self.assertEqual(self.target.read_bytes(),self.data)

    def test_changed_identity_and_corrupt_part(self):
        with self.assertRaises(QuarkError):
            self.run_transfer(pause=True,workers=1)
        with next(self.target.parent.glob('*.part')).open('r+b') as f:
            f.write(b'bad')
        self.cancel.clear()
        self.requests.clear()
        self.assertTrue(self.run_transfer())
        self.assertIn(0,[a for a,b in self.requests])
        self.assertEqual(self.target.read_bytes(),self.data)

    def test_new_etag_restarts_without_md5(self):
        self.md5 = None
        with self.assertRaises(QuarkError):
            self.run_transfer(pause=True,workers=1)
        self.cancel.clear()
        self.tag = '"version2"'
        self.requests.clear()
        self.assertTrue(self.run_transfer())
        self.assertEqual(sum(b-a+1 for a,b in self.requests),len(self.data))

    def test_no_ranges_fallback(self):
        self.assertFalse(self.run_transfer(lambda req: httpx.Response(200,content=b'whole')))
        self.assertFalse(self.target.exists())

    def test_wrong_content_range(self):
        def handler(req):
            response = self.handler(req)
            if req.headers['range'] != 'bytes=0-0':
                response.headers['content-range'] = 'bytes 1-2/3'
            return response
        with self.assertRaises(QuarkError):
            self.run_transfer(handler)
        self.assertFalse(self.target.exists())

    def test_checksum_failure(self):
        self.md5 = '0'*32
        with self.assertRaisesRegex(QuarkError, 'MD5'):
            self.run_transfer()
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.target.parent.glob('*.json')))

    def test_keep_original_eight_workers_mkv_releases_lock_and_checkpoint(self):
        self.md5 = '0'*32
        self.target = self.target.with_name('episode.1080p.H.264.mkv')
        saved = []
        with patch('segments.lane_count', return_value=32):
            self.assertTrue(self.run_transfer(workers=8, recovered=saved.append, keep_original=True))
        self.assertEqual(len(self.requests), 32)
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertEqual(saved, [self.target.name])
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_keep_original_after_pause_only_downloads_remaining_bytes(self):
        self.md5 = '0'*32
        saved = []
        with self.assertRaises(QuarkError):
            self.run_transfer(pause=True, workers=1, recovered=saved.append, keep_original=True)
        self.assertFalse(self.target.exists())
        self.assertFalse(saved)
        paused = self.progress[-1]
        self.requests.clear()
        self.cancel.clear()
        self.assertTrue(self.run_transfer(workers=8, recovered=saved.append, keep_original=True))
        self.assertEqual(sum(b-a+1 for a,b in self.requests), len(self.data)-paused)
        self.assertEqual(saved, [self.target.name])
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_keep_original_rejects_web_error_in_range(self):
        self.md5 = '0'*32
        def handler(req):
            response = self.handler(req)
            if req.headers['range'] != 'bytes=0-0':
                response.headers['content-type'] = 'text/html'
            return response
        saved = []
        with self.assertRaisesRegex(QuarkError, '网页'):
            self.run_transfer(handler, recovered=saved.append, keep_original=True)
        self.assertFalse(self.target.exists())
        self.assertFalse(saved)

    def test_disk_damage_retains_good_ranges_for_retry(self):
        import segments
        original = segments.transfer
        def damage(*args, **kwargs):
            result = original(*args, **kwargs)
            with next(self.target.parent.glob('*.part')).open('r+b') as f:
                f.write(b'bad')
            return result
        with patch('segments.transfer', side_effect=damage), self.assertRaisesRegex(QuarkError, '本地分段'):
            self.run_transfer(keep_original=True, recovered=lambda _: self.fail('Damaged disk copy'))
        self.assertFalse(self.target.exists())
        self.requests.clear()
        self.assertTrue(self.run_transfer())
        self.assertEqual(self.requests, [(0, len(self.data)//8 - 1)])
        self.assertEqual(self.target.read_bytes(), self.data)

    def test_meter_ignores_resumed_bytes_and_stall(self):
        meter = Meter(1000000,0)
        self.assertIn('实时 1.0 KB/s',meter.read(1001024,1100000,1))
        for second in range(2,8):
            status = meter.read(1001024,1100000,second)
        self.assertIn('实时 0 B/s',status)
