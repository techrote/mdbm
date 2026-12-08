"""Theme/config discovery must not block on a named pipe or special file."""
import os
import errno
from pathlib import Path
import subprocess
import sys

import pytest

import mdbm as m


@pytest.mark.skipif(os.name != 'posix' or not hasattr(os, 'mkfifo'), reason='POSIX named pipes')
@pytest.mark.parametrize('mode', ['configuration', 'theme', 'catalog'])
def test_named_pipe_resource_read_fails_promptly_and_preserves_fallback(tmp_path, mode):
    resource = tmp_path/('mdbm.conf' if mode == 'configuration' else 'blocked.theme')
    os.mkfifo(resource)
    program = '''import pathlib, sys
sys.path.insert(0, sys.argv[1])
import mdbm as m
path=pathlib.Path(sys.argv[2]); mode=sys.argv[3]
print('entering resource read', flush=True)
if mode=='configuration':
    config=m.load_config(path)
    assert any('regular file' in item for item in config.diagnostics), config.diagnostics
    assert config.get('appearance','theme')==m.DEFAULT_CONFIG['appearance']['theme']
elif mode=='theme':
    try: m.ThemeCompiler.read(path)
    except m.ThemeError as exc: assert 'regular file' in str(exc), str(exc)
    else: raise AssertionError('Named pipe was admitted as a theme')
else:
    catalog=m.ThemeCatalog([path.parent])
    assert 'minimal' in catalog.compiled
    assert any('regular file' in item for item in catalog.diagnostics), catalog.diagnostics
print('resource returned', flush=True)
'''
    try:
        result = subprocess.run([sys.executable, '-I', '-c', program, str(m.APP_DIR), str(resource), mode],
                                capture_output=True, text=True, timeout=3)
    except subprocess.TimeoutExpired as exc:
        pytest.fail('Resource read blocked on a named pipe: '+repr(exc.stdout))
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout.splitlines() == ['entering resource read', 'resource returned']
    assert resource.exists()


def test_regular_and_symlinked_configuration_and_theme_files_keep_working(tmp_path):
    config = tmp_path/'source.conf'
    config.write_text('schema="mdbm-config/1.0"\n[appearance]\ntheme="minimal"\n', encoding='utf-8')
    theme = tmp_path/'source.theme'
    theme.write_text('schema="md-editor-theme/1.1"\nid="resource-probe"\n', encoding='utf-8')
    expected = {'schema': 'md-editor-theme/1.1', 'id': 'resource-probe'}
    assert m.load_config(config).get('appearance', 'theme') == 'minimal'
    assert m.ThemeCompiler.read(theme) == expected
    config_link = tmp_path/'linked.conf'; theme_link = tmp_path/'linked.theme'
    try:
        config_link.symlink_to(config); theme_link.symlink_to(theme)
    except OSError:
        pytest.skip('This host cannot create symlinks')
    assert m.load_config(config_link).get('appearance', 'theme') == 'minimal'
    assert m.ThemeCompiler.read(theme_link) == expected


def test_regular_resource_reads_keep_configured_byte_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(m, 'MAX_THEME_BYTES', 64)
    config = tmp_path/'large.conf'; config.write_bytes(b'#'+b'x'*100)
    theme = tmp_path/'large.theme'; theme.write_bytes(b'#'+b'x'*100)
    assert any('configuration exceeds' in item for item in m.load_config(config).diagnostics)
    with pytest.raises(m.ThemeError, match='exceeds'):
        m.ThemeCompiler.read(theme)


@pytest.mark.skipif(os.name != 'posix' or not hasattr(os, 'mkfifo'), reason='POSIX FIFO replacement')
def test_resource_replaced_by_fifo_after_stat_cannot_block_and_descriptor_closes(tmp_path, monkeypatch):
    resource = tmp_path/'raced.theme'; resource.write_text('id="old"\n')
    original = os.open; descriptors = []
    def replace_before_open(path, flags, *args, **kwargs):
        if Path(path) == resource:
            assert flags & os.O_NONBLOCK, 'A FIFO replacement could block before descriptor validation'
            resource.unlink(); os.mkfifo(resource)
            descriptor = original(path, flags, *args, **kwargs)
            descriptors.append(descriptor)
            return descriptor
        return original(path, flags, *args, **kwargs)
    monkeypatch.setattr(os, 'open', replace_before_open)
    with pytest.raises(m.ThemeError, match='regular files'):
        m.ThemeCompiler.read(resource)
    assert len(descriptors) == 1
    with pytest.raises(OSError) as error:
        os.fstat(descriptors[0])
    assert error.value.errno == errno.EBADF
