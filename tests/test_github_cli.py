"""CLI network startup cannot delay terminal setup or leak state ownership."""
import pytest

import mdbm as m
from test_github_remote import file_data


def config_file(tmp_path):
    path=tmp_path/'mdbm.conf'
    path.write_text('schema = "mdbm-config/1.0"\n[application]\nroot = "."\nstate_directory = ".mdbm"\n',encoding='utf-8')
    return path


def test_interactive_cli_defers_url_read_until_workspace_run(tmp_path,monkeypatch):
    seen=[]
    monkeypatch.setattr(m.sys.stdin,'isatty',lambda:True)
    monkeypatch.setattr(m.sys.stdout,'isatty',lambda:True)
    monkeypatch.setattr(m.GitHubClient,'_request_json',lambda *args:pytest.fail('network before terminal setup'))
    def run(w,*,initial_github):
        seen.append(w)
        assert initial_github.key==('example','project','main','README.md',False)
        assert not any(st.github for st in w.documents)
        assert w.store.owns_lock
    monkeypatch.setattr(m.Workspace,'run',run)
    assert m.main(['--config',str(config_file(tmp_path)),'--no-restore',
                   'https://github.com/example/project/blob/main/README.md'])==0
    assert len(seen)==1 and not seen[0].store.owns_lock and seen[0].github.cache.closed


def test_nonterminal_cli_rejects_interactive_url_without_network(tmp_path,monkeypatch):
    monkeypatch.setattr(m.sys.stdin,'isatty',lambda:False)
    monkeypatch.setattr(m.GitHubClient,'_request_json',lambda *args:pytest.fail('network before terminal check'))
    assert m.main(['--config',str(config_file(tmp_path)),'--no-restore',
                   'https://github.com/example/project/blob/main/README.md'])==2
    store=m.StateStore(tmp_path/'.mdbm')
    try: assert store.owns_lock
    finally: store.close()


def test_invalid_url_does_not_create_state(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'StateStore',lambda *args:pytest.fail('state created for invalid URL'))
    assert m.main(['--config',str(config_file(tmp_path)),
                   'https://github.com:invalid/example/project'])==2


def test_remote_snapshot_still_fetches_and_renders_without_state(tmp_path,monkeypatch,capsys):
    def request(client,url,limit):
        if '/contents/' in url: return file_data('# Snapshot remote marker\n')
        return []
    monkeypatch.setattr(m.GitHubClient,'_request_json',request)
    assert m.main(['--config',str(config_file(tmp_path)),'--snapshot','100x30',
                   'https://github.com/example/project/blob/main/README.md'])==0
    assert 'Snapshot remote marker' in capsys.readouterr().out
    assert not (tmp_path/'.mdbm').exists()
