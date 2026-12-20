"""Only the Lite package should need a local Node runtime."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_windows
import desktop
from quark_login import QuarkError


class LiteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.full = root / 'full'
        self.lite = root / 'lite'
        self.driver = Path('_internal/playwright/driver')
        for file in ['node.exe', 'package/cli.js', 'package/lib/coreBundle.js',
                     'package/lib/vite/traceViewer/index.html', 'package/types/types.d.ts',
                     'package/LICENSE', 'package/ThirdPartyNotices.txt']:
            dest = self.full / self.driver / file
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b'sample')
        self.system_node = root / 'Program Files/nodejs/node.exe'
        self.system_node.parent.mkdir(parents=True)
        self.system_node.write_bytes(b'fixture')

    def test_lite_keeps_driver_and_notices_without_duplicate_runtime(self):
        build_windows.make_lite(self.full, self.lite)
        self.assertTrue((self.full/self.driver/'node.exe').is_file())
        driver = self.lite/self.driver
        self.assertFalse((driver/'node.exe').exists())
        self.assertFalse((driver/'package/lib/vite').exists())
        self.assertFalse((driver/'package/types').exists())
        for name in ('cli.js', 'lib/coreBundle.js', 'LICENSE', 'ThirdPartyNotices.txt'):
            self.assertEqual((driver/'package'/name).read_bytes(), b'sample')
        with self.assertRaises(FileExistsError):
            build_windows.make_lite(self.full, self.lite)

    def test_packaged_node_selection_ignores_unrelated_path_overrides(self):
        build_windows.make_lite(self.full, self.lite)
        with patch.dict(os.environ, PLAYWRIGHT_NODEJS_PATH='untrusted.exe'):
            for bundle, expected in [(self.lite, self.system_node), (self.full, self.full/self.driver/'node.exe')]:
                desktop.configure_runtime(bundle/'_internal', self.system_node.parent.parent)
                self.assertEqual(os.environ['PLAYWRIGHT_NODEJS_PATH'], str(expected))

    def test_missing_node_offers_full_package_without_path_search(self):
        build_windows.make_lite(self.full, self.lite)
        with self.assertRaisesRegex(QuarkError, '完整版'):
            desktop.configure_runtime(self.lite/'_internal', self.lite/'empty')

    def test_lite_only_build_produces_no_full_zip_and_checks_lite_exe(self):
        import shutil
        from zipfile import ZipFile
        dest = self.full.parent/'dist'
        dest.mkdir()
        checks = []
        def external(cmd, **kwargs):
            if 'PyInstaller' in cmd:
                folder = Path(cmd[cmd.index('--distpath')+1])/'QuarkPanTool'
                shutil.copytree(self.full, folder)
                (folder/'QuarkPanTool.exe').write_bytes(b'test')
            elif '--check' in cmd:
                checks.append(Path(cmd[0]))
        with patch.object(build_windows, 'DIST', dest), patch('build_windows.include_notices'), \
                patch('build_windows.subprocess.run', side_effect=external):
            build_windows.build('v1.0.0', lite_only=True)
        self.assertEqual(checks,[dest/'v1.0.0-lite/QuarkPanTool/QuarkPanTool.exe'])
        self.assertEqual(len(list(dest.glob('*.zip'))), 1)
        with ZipFile(dest/'QuarkPanTool-v1.0.0-windows-x64-lite.zip') as archive:
            self.assertIn('QuarkPanTool/_internal/playwright/driver/use-system-node', archive.namelist())
            self.assertNotIn('QuarkPanTool/_internal/playwright/driver/node.exe', archive.namelist())
