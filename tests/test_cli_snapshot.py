"""Headless output has an explicit encoding, independent of terminal locale."""
import io
import os
from pathlib import Path
import subprocess
import sys

import mdbm as m


def arguments(root):
    source=root/'a spaced name 雪.md'
    source.write_text('# SNAPSHOT_ARGUMENT_OK\n\nUTF-8: café 雪\n\nControl: \x1b retained\n',encoding='utf-8')
    return [str(source),'--config',str(root/'absent.conf'),'--safe-theme',
            '--snapshot','80x24','--no-restore']


def assert_snapshot(snapshot):
    assert len(snapshot.splitlines())==24
    assert 'SNAPSHOT_ARGUMENT_OK' in snapshot
    assert 'café' in snapshot and '雪' in snapshot
    assert '\x1b' not in snapshot


def test_redirected_snapshot_is_utf8_even_with_ascii_stdout(tmp_path):
    environment=os.environ.copy();environment['PYTHONIOENCODING']='ascii'
    completed=subprocess.run([sys.executable,str(Path(m.__file__).resolve()),*arguments(tmp_path)],
        cwd=tmp_path,env=environment,capture_output=True,timeout=15)
    assert completed.returncode==0,completed.stderr.decode('utf-8',errors='replace')
    assert_snapshot(completed.stdout.decode('utf-8'))
    assert not (tmp_path/'.mdbm').exists()


def test_snapshot_supports_text_only_embedding_stream(tmp_path,monkeypatch):
    output=io.StringIO();monkeypatch.setattr(sys,'stdout',output)
    assert m.main(arguments(tmp_path))==0
    assert_snapshot(output.getvalue())
    assert not (tmp_path/'.mdbm').exists()
