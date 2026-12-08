"""Remote reads are bounded, independent of saves, and owned by their context."""
import threading
import time

import pytest

import mdbm as m
from test_github_remote import file_data, make_workspace
from test_background_io import settle


def drain(w):
    worker=w.github_worker
    deadline=time.monotonic()+10
    while worker.busy():
        with worker.condition:
            assert worker.condition.wait_for(
                lambda:worker.results or (not worker.running and not worker.pending),
                max(0,deadline-time.monotonic())), 'GitHub worker did not finish'
        w._poll_io(worker)
        assert time.monotonic()<deadline


@pytest.fixture
def remote_workspace(tmp_path,monkeypatch):
    w=make_workspace(tmp_path)
    entered=threading.Event(); release=threading.Event(); calls=[]
    def request(url,limit):
        calls.append(url)
        if '/contents/' in url:
            entered.set(); assert release.wait(5)
            return file_data('# Remote\n\n## Section\n')
        return []
    monkeypatch.setattr(w.github,'_request_json',request)
    w.github_worker=m.GitHubIOWorker()
    yield w,entered,release,calls
    release.set(); drain(w)
    w.github.close(); w.github_worker.close()
    if w.io_worker: w.io_worker.close()


def remote(path='README.md',fragment=''):
    return m.GitHubLocation('example','project','main',path,False,fragment)


@pytest.mark.parametrize('action',['typing','selection','modal','tab'])
def test_remote_completion_preserves_newer_user_context(remote_workspace,action):
    w,entered,release,_=remote_workspace
    w.set_layout('focus',m.Tile.EDIT)
    original=w.doc
    w.open_github_location(remote())
    assert entered.wait(5)
    if action=='typing': w.handle_text('newer edit ')
    elif action=='selection': w.doc.cursor=10; w.doc.anchor=3
    elif action=='modal': w.request_text('Keep this dialog','draft',lambda text:None)
    else: w.new_document(); w.handle_text('another document')
    current=w.doc; focus=w.layout.focus
    release.set(); drain(w)
    assert w.doc is current and w.layout.focus==focus
    state=next(st for st in w.documents if st.github)
    assert state.doc.readonly and state.doc.text.startswith('# Remote')
    if action=='typing': assert original.text.startswith('newer edit ')
    if action=='modal': assert w.overlays[-1].title=='Keep this dialog'


def test_multiple_remote_opens_keep_all_documents_and_activate_latest(remote_workspace):
    w,entered,release,_=remote_workspace
    w.open_github_location(remote('one.md'))
    assert entered.wait(5)
    w.open_github_location(remote('two.md'))
    w.open_github_location(remote('three.md'))
    release.set(); drain(w)
    assert [st.github.path for st in w.documents if st.github]==['one.md','two.md','three.md']
    assert w._active_state().github.path=='three.md'
    assert not w._pending_github


def test_local_navigation_wins_over_pending_remote(remote_workspace,tmp_path):
    w,entered,release,_=remote_workspace
    w.open_github_location(remote())
    assert entered.wait(5)
    path=tmp_path/'local.md'; path.write_text('# Local',encoding='utf-8')
    w.open_path(path)
    current=w.doc
    release.set(); drain(w)
    assert w.doc is current and w.doc.path==path
    assert len([st for st in w.documents if st.github])==1


def test_remote_does_not_publish_into_new_workspace(remote_workspace,tmp_path):
    w,entered,release,_=remote_workspace
    w.open_github_location(remote())
    assert entered.wait(5)
    destination=tmp_path/'other'; destination.mkdir()
    w.change_root(destination)
    current=w.doc
    release.set(); drain(w)
    assert w.files.root==destination and w.doc is current
    assert not any(st.github for st in w.documents)


def test_refresh_does_not_resurrect_closed_document(remote_workspace):
    w,entered,release,_=remote_workspace
    release.set(); w.open_github_location(remote()); drain(w)
    ident=w.active_document_id
    entered.clear(); release.clear()
    w.refresh_github(); assert entered.wait(5)
    w.close_document(ident)
    release.set(); drain(w)
    assert w._state_by_id(ident) is None
    assert not any(st.github for st in w.documents)


def test_refresh_preserves_tree_focus_and_selection(remote_workspace):
    w,entered,release,_=remote_workspace
    release.set(); w.open_github_location(remote()); drain(w)
    w.set_layout('focus',m.Tile.FILESYSTEM)
    w.doc.cursor=8; w.doc.anchor=2
    w.refresh_github(); drain(w)
    assert w.layout.focus==m.Tile.FILESYSTEM
    assert (w.doc.cursor,w.doc.anchor)==(8,2)


def test_network_queue_is_bounded_and_repeated_opens_are_deduplicated(remote_workspace):
    w,entered,release,calls=remote_workspace
    w.open_github_location(remote('one.md')); assert entered.wait(5)
    w.open_github_location(remote('one.md'))
    assert len(w._pending_github)==1
    for index in range(12): w.open_github_location(remote(f'next-{index}.md'))
    assert len(w._pending_github)==8
    assert 'full' in w.notice and w.notice_error
    release.set(); drain(w)
    assert len([st for st in w.documents if st.github])==8
    assert sum('/contents/one.md' in url for url in calls)==1


def test_save_completes_while_github_network_is_blocked(remote_workspace,tmp_path):
    w,entered,release,_=remote_workspace
    path=tmp_path/'local.md'; path.write_text('old',encoding='utf-8')
    w.open_path(path); w.doc.insert('new ')
    w.io_worker=m.SerialIOWorker()
    w.open_github_location(remote()); assert entered.wait(5)
    w.save(); settle(w)
    assert path.read_text(encoding='utf-8')=='new old' and not w.doc.dirty
    assert not release.is_set() and w.github_worker.busy()
    release.set(); drain(w)


def test_shutdown_discards_remote_results_and_queued_reads(remote_workspace):
    w,entered,release,calls=remote_workspace
    w.open_github_location(remote('one.md')); assert entered.wait(5)
    w.open_github_location(remote('two.md'))
    w._shutting_down=True; w.github.close(); w.github_worker.close()
    assert not w.github_worker.pending
    release.set(); drain(w)
    assert not any(st.github for st in w.documents)
    assert not any('/contents/two.md' in url for url in calls)


def test_fragment_open_uses_preview_worker_without_synchronous_parse(remote_workspace,monkeypatch):
    w,entered,release,_=remote_workspace
    w.worker=m.PreviewWorker()
    monkeypatch.setattr(w,'parse_sync',lambda *args:pytest.fail('remote open parsed on controller'))
    try:
        w.open_github_location(remote(fragment='section')); assert entered.wait(5)
        release.set(); drain(w)
        assert w._pending_fragment is not None
        deadline=time.monotonic()+5
        while w._pending_fragment:
            with w.worker.condition:
                assert w.worker.condition.wait_for(lambda:w.worker.result is not None,
                                                    max(0,deadline-time.monotonic()))
            w.tick_once()
        assert w.doc.cursor>0 and w.layout.focus==m.Tile.VIEW
    finally: w.worker.close(); w.worker=None
