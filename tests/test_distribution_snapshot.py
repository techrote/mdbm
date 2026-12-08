"""Portable source identity must survive worktree edits during downloads."""
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import types
import zipfile

import pytest


spec = importlib.util.spec_from_file_location(
    'snapshot_builder', Path(__file__).resolve().parents[1]/'tools'/'build_windows_portable.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def git(root, *arguments):
    return subprocess.check_output(['git', '-C', str(root), *arguments])


def committed_source(tmp_path):
    source = tmp_path/'source space 雪'; source.mkdir()
    git(source, 'init', '--quiet')
    git(source, 'config', 'core.autocrlf', 'false')
    git(source, 'config', 'user.name', 'Portable fixture')
    git(source, 'config', 'user.email', 'portable@example.invalid')
    files = {'mdbm.py': b'print("captured source")\n', 'mdbm.conf': b'schema="mdbm-config/1.0"\n',
             '0Start.cmd': b'@echo off\npython mdbm.py %*\n',
             'requirements.txt': b'captured-package==1.0\n',
             'themes/Unicode 雪.theme': b'{"captured": true}\n'}
    for name, data in files.items():
        path = source/name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    git(source, 'add', '.')
    git(source, 'commit', '--quiet', '-m', 'Original source')
    return source, files


def test_portable_build_uses_captured_source_and_requirements_after_worktree_changes(tmp_path, monkeypatch):
    source, files = committed_source(tmp_path)
    revision = git(source, 'rev-parse', 'HEAD').decode().strip()
    original = tmp_path/'embed.zip'
    with zipfile.ZipFile(original, 'w') as archive:
        archive.writestr('python.exe', b'fixture executable; never invoked')
        archive.writestr('python314._pth', b'python314.zip\n.\n')
    monkeypatch.setattr(builder, 'PYTHON_SHA256', hashlib.sha256(original.read_bytes()).hexdigest())
    # Only host prerequisites and external downloads/pip are substituted. The
    # real Git capture, source copying, manifest hashing and ZIP assembly run.
    monkeypatch.setattr(builder, 'os', types.SimpleNamespace(name='nt', fsdecode=os.fsdecode))
    monkeypatch.setattr(builder, 'sys', types.SimpleNamespace(version_info=(3, 14, 10), executable=sys.executable))

    def download(destination):
        shutil.copyfile(original, destination)
        (source/'mdbm.py').write_bytes(b'print("edited while downloading")\n')
        (source/'requirements.txt').write_bytes(b'unrelated-package==9.9\n')
        (source/'themes'/'Unicode 雪.theme').write_bytes(b'{"captured": false}\n')

    consumed_requirements = []

    def pip(command, **kwargs):
        if command[0] == 'git':
            return subprocess.run(command, **kwargs)
        consumed_requirements.append(Path(command[command.index('-r')+1]).read_bytes())
        flag = '--dest' if 'download' in command else '--target'
        Path(command[command.index(flag)+1]).mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(builder, 'download_python', download)
    monkeypatch.setattr(builder, 'subprocess', types.SimpleNamespace(
        check_output=subprocess.check_output, run=pip))
    bundle = builder.build(source, tmp_path/'output')
    with zipfile.ZipFile(bundle) as archive:
        for relative, expected in files.items():
            if relative.endswith('.cmd'):
                expected = expected.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
            assert archive.read('MDBM/'+relative) == expected
        import json
        manifest = json.loads(archive.read('MDBM/PORTABLE-MANIFEST.json'))
    assert manifest['source_commit'] == revision
    assert consumed_requirements == [files['requirements.txt']]*2


def test_source_capture_rejects_uncommitted_changes(tmp_path):
    source, _ = committed_source(tmp_path)
    (source/'mdbm.py').write_text('edited\n')
    with pytest.raises(ValueError, match='clean committed source'):
        builder.source_files(source)


def test_source_capture_rejects_committed_symlink_even_when_checked_out_as_regular_file(tmp_path):
    source, _ = committed_source(tmp_path)
    git(source, 'config', 'core.symlinks', 'false')
    # This is Git's normal symlink checkout on platforms without symlink
    # support. A filesystem-only is_symlink check silently admits its target.
    (source/'linked.txt').write_bytes(b'mdbm.py')
    blob = git(source, 'hash-object', '-w', 'linked.txt').decode().strip()
    git(source, 'update-index', '--add', '--cacheinfo', '120000,'+blob+',linked.txt')
    git(source, 'commit', '--quiet', '-m', 'Symlink record')
    assert not git(source, 'status', '--porcelain').strip()
    assert not (source/'linked.txt').is_symlink()
    with pytest.raises(ValueError, match='symlink'):
        builder.source_files(source)
