import io
import subprocess
import sys
import struct
import unittest
from pathlib import Path
from unittest.mock import patch

import chrome_link


class NativeTests(unittest.TestCase):
    def test_multithread_transfer_and_disconnect_over_real_pipes(self):
        with subprocess.Popen(['node','tests/simulate_chrome.mjs'], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as chrome:
            try:
                subprocess.run([sys.executable,'-X','utf8','tests/pipe_download.py'],
                               stdin=chrome.stdout,stdout=chrome.stdin,check=True,timeout=25)
                self.assertEqual(chrome.wait(timeout=5),0)
            finally:
                if chrome.poll() is None:
                    chrome.kill()

    def test_partial_frame_and_limits(self):
        encoded=chrome_link.frame({'op':'home','text':'夸克'})
        stream=io.BytesIO(encoded)
        self.assertEqual(chrome_link.read_frame(lambda n:stream.read(min(2,n)))['text'],'夸克')
        with self.assertRaises(EOFError):
            chrome_link.read_frame(io.BytesIO(encoded[:-1]).read)
        with self.assertRaises(ValueError):
            chrome_link.read_frame(io.BytesIO(struct.pack('<I',0xffffffff)).read)

    def test_registration_requires_own_target_and_can_be_revoked(self):
        import chrome_app
        db={}
        def reg_set(*args):
            db[args[1]]=args[-1]
        def reg_query(root, name):
            if name not in db:
                raise FileNotFoundError
            return db[name]
        def reg_delete(root,name):
            del db[name]
        with patch('chrome_app.winreg.SetValue',reg_set), patch('chrome_app.winreg.QueryValue',reg_query), \
             patch('chrome_app.winreg.DeleteKey',reg_delete):
            target=Path('test-only/native.json').absolute()
            chrome_app.registration(target,True)
            self.assertEqual(list(db.values()), [str(target)])
            chrome_app.registration(target,False)
            self.assertEqual(db,{})
            db[chrome_app.REGKEY]='some-other-install'
            for enable in (True,False):
                with self.assertRaises(ValueError):
                    chrome_app.registration(target,enable)
            self.assertEqual(list(db.values()),['some-other-install'])
