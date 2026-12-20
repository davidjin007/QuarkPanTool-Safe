"""Build from the locked virtual environment. Does not publish or replace releases."""
import hashlib
import importlib.metadata
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
DIST = ROOT / 'dist'
APP = 'QuarkPanTool'


def include_notices(bundle, lock='windows.lock'):
    licenses = bundle / 'licenses'
    licenses.mkdir()
    shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', licenses / 'Python.txt')
    for name in re.findall(r'^([\w-]+)==', (ROOT / lock).read_text(), re.M):
        package = importlib.metadata.distribution(name)
        for item in package.files or []:
            if '.dist-info/' in str(item) and item.name.lower().startswith(('license','copying','notice')):
                shutil.copyfile(package.locate_file(item), licenses / f'{name}-{item.name}.txt')
    for name in ('README.md', 'LICENSE', lock, 'SECURITY.md'):
        shutil.copyfile(ROOT / name, bundle / name)


def make_lite(bundle, destination):
    driver = Path('_internal/playwright/driver')
    excluded = {driver: {'node.exe'}, driver/'package': {'types'}, driver/'package/lib': {'vite'}}

    def skip(folder, names):
        return excluded.get(Path(folder).relative_to(bundle), set())

    shutil.copytree(bundle, destination, ignore=skip)
    (destination/driver/'use-system-node').touch(exist_ok=False)


def build(version, chrome=False, with_lite=False, lite_only=False):
    if platform.system() != 'Windows' or platform.machine() != 'AMD64':
        raise SystemExit('Use Windows x64')
    if not re.fullmatch(r'v\d+\.\d+\.\d+(?:-[a-z0-9.]+)?', version):
        raise SystemExit('Expected vX.Y.Z[-beta.N]')
    output = DIST / version
    archive = DIST / f'{APP}-{version}-windows-x64.zip'
    checksum = archive.with_suffix('.zip.sha256')
    paths = [] if lite_only else [output, archive, checksum]
    if with_lite or lite_only:
        if chrome:
            raise SystemExit('Lite requires the Playwright build')
        lite = DIST / (version + '-lite')
        lite_zip = DIST / f'{APP}-{version}-windows-x64-lite.zip'
        paths.extend([lite, lite_zip, lite_zip.with_suffix('.zip.sha256')])
    if any(path.exists() for path in paths):
        raise SystemExit('Version already built. Choose a new version or move the previous local build.')
    if chrome:
        from chrome_link import ORIGIN, host_config, frame
        import json
        suites = [p.stem for p in sorted((ROOT/'tests').glob('test_*.py'))
                  if p.name != 'test_login_layout.py']  # Beta 4 Playwright-only test
        subprocess.run([sys.executable, '-X', 'utf8', '-c',
                        "import sys,unittest; sys.path.insert(0,'tests'); unittest.main(module=None)",
                        *suites], cwd=ROOT, check=True)
        subprocess.run(['node', '--test', 'tests/extension.test.mjs'], cwd=ROOT, check=True)
    else:
        subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=ROOT, check=True)
    with tempfile.TemporaryDirectory() as work:
        staging = Path(work)/'staging' if lite_only else output
        staging.mkdir(parents=True)
        subprocess.run([
            sys.executable, '-m', 'PyInstaller', '--onedir', '--noupx',
            *(['--console','--hide-console','hide-early','--exclude-module','playwright']
              if chrome else ['--windowed']),
            '--name', APP, '--icon', str(ROOT / 'favicon.ico'),
            '--add-data', f'{ROOT / "favicon.ico"};.', '--specpath', work, '--workpath', work,
            '--distpath', str(staging), str(ROOT / ('chrome_app.py' if chrome else 'desktop.py'))
        ], cwd=ROOT, check=True)
        if lite_only:
            make_lite(staging/APP, lite/APP)
            output, archive = lite, lite_zip
    bundle = output / APP
    include_notices(bundle, 'chrome-windows.lock' if chrome else 'windows.lock')
    if chrome:
        (bundle / 'native.json').write_text(json.dumps(host_config(),indent=2), encoding='utf8')
        (bundle / 'chrome').mkdir()
        for name in ('manifest.json','session.mjs','worker.js','help.html'):
            shutil.copyfile(ROOT/'chrome'/name, bundle/'chrome'/name)
    subprocess.run([str(bundle / (APP + '.exe')), '--check'], cwd=output, timeout=120, check=True)
    if chrome:
        result = subprocess.run([str(bundle/(APP+'.exe')), ORIGIN, '--parent-window=0'],
                                cwd=bundle,input=b'', capture_output=True, timeout=20, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.stdout != frame({'op':'ready'}) or result.stderr:
            raise RuntimeError('Native messaging startup failed')
    write_zip(output, archive)
    if with_lite and not lite_only:
        make_lite(bundle, lite/APP)
        subprocess.run([str(lite/APP/(APP+'.exe')), '--check'], cwd=lite, timeout=120, check=True)
        write_zip(lite, lite_zip)


def write_zip(output, archive):
    bundle = output / APP
    checksum = archive.with_suffix('.zip.sha256')
    with ZipFile(archive, 'x', ZIP_DEFLATED, compresslevel=9) as z:
        for file in sorted(bundle.rglob('*')):
            if file.is_file():
                z.write(file, file.relative_to(output))
    with archive.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    checksum.write_text(f'{digest}  {archive.name}\n', encoding='ascii')
    print(archive.name, digest)


if __name__ == '__main__':
    build(sys.argv[1], chrome='--chrome' in sys.argv[2:], with_lite='--with-lite' in sys.argv[2:],
          lite_only='--lite-only' in sys.argv[2:])
