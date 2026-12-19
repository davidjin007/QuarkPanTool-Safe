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


def include_notices(bundle):
    licenses = bundle / 'licenses'
    licenses.mkdir()
    shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', licenses / 'Python.txt')
    for name in re.findall(r'^([\w-]+)==', (ROOT / 'windows.lock').read_text(), re.M):
        package = importlib.metadata.distribution(name)
        for item in package.files or []:
            if '.dist-info/' in str(item) and item.name.lower().startswith(('license','copying','notice')):
                shutil.copyfile(package.locate_file(item), licenses / f'{name}-{item.name}.txt')
    for name in ('README.md', 'LICENSE', 'windows.lock', 'SECURITY.md'):
        shutil.copyfile(ROOT / name, bundle / name)


def build(version):
    if platform.system() != 'Windows' or platform.machine() != 'AMD64':
        raise SystemExit('Use Windows x64')
    if not re.fullmatch(r'v\d+\.\d+\.\d+(?:-[a-z0-9.]+)?', version):
        raise SystemExit('Expected vX.Y.Z[-beta.N]')
    output = DIST / version
    archive = DIST / f'{APP}-{version}-windows-x64.zip'
    checksum = archive.with_suffix('.zip.sha256')
    if any(path.exists() for path in (output, archive, checksum)):
        raise SystemExit('Version already built. Choose a new version or move the previous local build.')
    subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=ROOT, check=True)
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as work:
        subprocess.run([
            sys.executable, '-m', 'PyInstaller', '--windowed', '--onedir', '--noupx',
            '--name', APP, '--icon', str(ROOT / 'favicon.ico'),
            '--add-data', f'{ROOT / "favicon.ico"};.', '--specpath', work, '--workpath', work,
            '--distpath', str(output), str(ROOT / 'desktop.py')
        ], cwd=ROOT, check=True)
    bundle = output / APP
    include_notices(bundle)
    subprocess.run([str(bundle / (APP + '.exe')), '--check'], cwd=output, timeout=120, check=True)
    with ZipFile(archive, 'x', ZIP_DEFLATED) as z:
        for file in sorted(bundle.rglob('*')):
            if file.is_file():
                z.write(file, file.relative_to(output))
    with archive.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    checksum.write_text(f'{digest}  {archive.name}\n', encoding='ascii')
    print(archive.name, digest)


if __name__ == '__main__':
    build(sys.argv[1])
