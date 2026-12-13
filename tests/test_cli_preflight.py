"""Headless exports fail before source I/O or exporting an unrelated fallback."""
import pytest

import mdbm as m


@pytest.mark.parametrize('size', ['80', '0x24', '401x24', '80x121', '100000x100000'])
def test_invalid_snapshot_dimensions_rejected_before_config_or_source_work(monkeypatch, capsys, size):
    monkeypatch.setattr(m, 'load_config', lambda *args, **kwargs:
                        pytest.fail('Invalid snapshot reached configuration/source preparation'))
    assert m.main(['https://github.com/example/project/blob/main/README.md', '--snapshot', size]) == 2
    output = capsys.readouterr()
    assert not output.out and ('snapshot expects' in output.err or 'Snapshot bounds' in output.err)


def config_file(tmp_path):
    config = tmp_path/'mdbm.conf'
    config.write_text('schema="mdbm-config/1.0"\n[application]\nroot="."\n'
                      'max_file_mib=1\nstate_directory=".mdbm"\n', encoding='utf-8')
    return config


@pytest.mark.parametrize('kind', ['invalid-utf8', 'too-large', 'missing-parent'])
def test_snapshot_refuses_failed_explicit_local_source_instead_of_exporting_welcome(tmp_path, capsys, kind):
    config = config_file(tmp_path)
    source = tmp_path/'document.md'
    contents = b'\xff' if kind == 'invalid-utf8' else b'x'*(1024*1024+1) if kind == 'too-large' else b'content'
    if kind == 'missing-parent': source = tmp_path/'absent-parent'/'document.md'
    else: source.write_bytes(contents)
    assert m.main([str(source), '--config', str(config), '--safe-theme', '--snapshot', '80x24']) == 2
    output = capsys.readouterr()
    assert not output.out and 'MDBM:' in output.err
    assert not (tmp_path/'.mdbm').exists()
    if kind != 'missing-parent': assert source.read_bytes() == contents
    else: assert not source.parent.exists()


def test_diagnostics_still_describes_unreadable_input_without_exporting_a_frame(tmp_path, capsys):
    config = config_file(tmp_path); source = tmp_path/'invalid.md'; source.write_bytes(b'\xff')
    assert m.main([str(source), '--config', str(config), '--safe-theme', '--diagnostics']) == 0
    output = capsys.readouterr()
    assert 'File not opened:' in output.out and 'UTF-8' in output.out and not output.err
    assert not (tmp_path/'.mdbm').exists() and source.read_bytes() == b'\xff'


def test_snapshot_of_new_document_in_existing_folder_remains_supported(tmp_path, capsys):
    config = config_file(tmp_path); source = tmp_path/'new-document.md'
    assert m.main([str(source), '--config', str(config), '--safe-theme', '--snapshot', '80x24']) == 0
    output = capsys.readouterr()
    assert len(output.out.splitlines()) == 24 and 'new-document.md' in output.out and not output.err
    assert not source.exists() and not (tmp_path/'.mdbm').exists()
