"""Build a source-identified Windows x64 evaluator with a private Python runtime.

Run on Windows with Python 3.14.10. The official embeddable archive is verified
against its published SHA-256 before extraction. No installation runs at launch.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

PYTHON_VERSION = '3.14.10'
PYTHON_ARCHIVE = f'python-{PYTHON_VERSION}-embed-amd64.zip'
PYTHON_URL = f'https://www.python.org/ftp/python/{PYTHON_VERSION}/{PYTHON_ARCHIVE}'
# https://www.python.org/downloads/release/python-31410/ (Windows embeddable x64)
PYTHON_SHA256 = '90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159'
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024


def sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def checked_extract(archive: Path, destination: Path) -> None:
    """Validate all members before writing anything, including drive syntax."""
    with zipfile.ZipFile(archive) as source:
        for member in source.infolist():
            raw = member.orig_filename
            path = PurePosixPath(raw)
            if (path.is_absolute() or '..' in path.parts or '\\' in raw
                    or ':' in raw or '\0' in raw or not path.parts
                    or (member.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError('Unsafe archive member: ' + member.filename)
        if sum(member.file_size for member in source.infolist()) > 200 * 1024 * 1024:
            raise ValueError('Embeddable archive exceeds the expanded size limit')
        source.extractall(destination)


def download_python(destination: Path) -> None:
    request = urllib.request.Request(PYTHON_URL, headers={'User-Agent': 'MDBM-portable-builder'})
    with urllib.request.urlopen(request, timeout=60) as response, destination.open('wb') as stream:
        count = 0
        while chunk := response.read(64 * 1024):
            count += len(chunk)
            if count > MAX_ARCHIVE_BYTES:
                raise ValueError('Embeddable download exceeds the size limit')
            stream.write(chunk)


def source_files(source: Path) -> tuple[str, list[Path]]:
    def git(*args: str) -> bytes:
        return subprocess.check_output(['git', '-C', str(source), *args])
    if git('status', '--porcelain', '--untracked-files=no').strip():
        raise ValueError('Build from a clean committed source tree')
    revision = git('rev-parse', 'HEAD').decode().strip()
    paths = [Path(os.fsdecode(name)) for name in git('ls-files', '-z').split(b'\0') if name]
    included = []
    for path in paths:
        if path.parts[0] in ('.github', 'tests', 'tools') or path.name == '.gitignore':
            continue
        if (source/path).is_symlink():
            raise ValueError('Source bundle does not admit symlinks: ' + str(path))
        included.append(path)
    for required in ('mdbm.py', 'mdbm.conf', '0Start.cmd', 'requirements.txt'):
        if Path(required) not in included:
            raise ValueError('Missing required source: ' + required)
    return revision, included


def build(source: Path, output: Path, embed_zip: Path | None = None) -> Path:
    if os.name != 'nt' or sys.version_info[:3] != (3, 14, 10):
        raise ValueError('Build with Windows x64 Python ' + PYTHON_VERSION)
    import struct
    if struct.calcsize('P') != 8:
        raise ValueError('Build with an x64 interpreter')
    source = source.resolve(); output = output.resolve()
    revision, paths = source_files(source)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='mdbm-portable-build-') as temporary:
        temporary = Path(temporary); app = temporary/'MDBM'; app.mkdir()
        runtime = app/'.runtime'; runtime.mkdir()
        archive = embed_zip.resolve() if embed_zip else temporary/PYTHON_ARCHIVE
        if embed_zip is None: download_python(archive)
        if sha256(archive) != PYTHON_SHA256:
            raise ValueError('Python archive SHA-256 does not match the published pin')
        checked_extract(archive, runtime)
        for relative in paths:
            target = app/relative; target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source/relative, target)
        wheels = temporary/'wheels'
        subprocess.run([sys.executable, '-m', 'pip', 'download', '--only-binary=:all:',
                        '--dest', str(wheels), '-r', str(source/'requirements.txt')], check=True)
        packages = runtime/'Lib'/'site-packages'
        subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-index', '--no-compile',
                        '--only-binary=:all:', '--find-links', str(wheels), '--target', str(packages),
                        '-r', str(source/'requirements.txt')], check=True)
        # Explicit application-local paths; registry, PYTHONPATH and user sites
        # cannot redirect the embedded interpreter's imports.
        (runtime/'python314._pth').write_text('python314.zip\n.\nLib/site-packages\n..\n', encoding='utf-8')
        (app/'PORTABLE-README.txt').write_text(
            'MDBM Windows x64 evaluator\n\n'
            'Extract the complete MDBM folder to a writable location.\n'
            'Open 0Start.cmd, preferably in Windows Terminal.\n'
            'Python and declared runtime dependencies are included. No setup,\n'
            'administrator access or network access is needed for local documents.\n'
            'GitHub browsing uses the network when requested.\n\n'
            'This is an experimental review candidate, not a release.\n'
            'Source commit: ' + revision + '\n'
            'Runtime: CPython ' + PYTHON_VERSION + ' x64\n'
            'Licenses remain with the runtime and installed dependency metadata.\n'
            'See PORTABLE-MANIFEST.json for exact source and package identities.\n', encoding='utf-8')
        dependencies = sorted(({'name': d.metadata['Name'], 'version': d.version}
                               for d in importlib.metadata.distributions(path=[str(packages)])),
                              key=lambda d: d['name'].casefold())
        files = {p.relative_to(app).as_posix(): sha256(p)
                 for p in sorted(app.rglob('*')) if p.is_file()}
        manifest = {'schema': 'mdbm-portable/1', 'source_commit': revision,
                    'python_version': PYTHON_VERSION, 'python_url': PYTHON_URL,
                    'python_sha256': PYTHON_SHA256, 'dependencies': dependencies,
                    'wheel_sha256': {p.name: sha256(p) for p in sorted(wheels.glob('*.whl'))},
                    'files': files}
        (app/'PORTABLE-MANIFEST.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
        destination = output/f'MDBM-Windows-x64-{revision[:12]}.zip'
        with zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            for path in sorted(app.rglob('*')):
                if path.is_file(): bundle.write(path, path.relative_to(temporary).as_posix())
        (output/(destination.name+'.sha256')).write_text(sha256(destination)+'  '+destination.name+'\n', encoding='ascii')
        print(destination)
        return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--output', type=Path, default=Path('dist'))
    parser.add_argument('--embed-zip', type=Path, help='Use an already downloaded, hash-verified runtime archive')
    args = parser.parse_args()
    build(args.source, args.output, args.embed_zip)


if __name__ == '__main__': main()
