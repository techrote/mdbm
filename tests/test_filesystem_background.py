"""Directory discovery stays off the input loop and belongs to its snapshot."""
import threading
from pathlib import Path

import pytest

import mdbm as m


class ControlledTree:
    def __init__(self):
        self.requests=[];self.cancelled=[];self.result=None
    def request(self,*job):self.requests.append(job)
    def cancel(self,request_id):self.cancelled.append(request_id)
    def poll(self):result=self.result;self.result=None;return result
    def complete(self,job):
        ident,files,expanded=job
        self.result=(ident,m.scan_filesystem_tree(files,expanded))


def completion(worker):
    with worker.condition:
        assert worker.condition.wait_for(lambda:worker.result is not None,timeout=5)
    return worker.poll()


def test_scanner_retains_rooted_sorting_expansion_and_private_exclusions(tmp_path):
    for name in ('z.md','A.md'):(tmp_path/name).touch()
    for name in ('folder','.git','.mdbm','.venv'):(tmp_path/name).mkdir()
    (tmp_path/'folder'/'inside.md').touch()
    rows,diagnostics=m.scan_filesystem_tree(m.SafeFiles(tmp_path),frozenset({'folder'}))
    assert [(path.relative_to(tmp_path).as_posix(),depth) for path,depth,*_ in rows]==[
        ('folder',0),('folder/inside.md',1),('A.md',0),('z.md',0)]
    assert not diagnostics


@pytest.mark.parametrize('nesting',[0,1,4,32])
def test_scanner_global_row_cap_also_stops_ancestor_siblings(tmp_path,monkeypatch,nesting):
    files=m.SafeFiles(tmp_path); expanded=set(); children={}; directory=tmp_path
    for _ in range(nesting):
        child=directory/'nested'
        children[directory]=[(child,True,False),(directory/'later.md',False,False)]
        expanded.add(child.relative_to(tmp_path).as_posix()); directory=child
    children[directory]=[(directory/f'{index:05}.md',False,False) for index in range(20000)]
    visited=[]
    def entries(path,cancelled=None):
        visited.append(path); return children[path]
    monkeypatch.setattr(files,'entries',entries)
    rows,diagnostics=m.scan_filesystem_tree(files,frozenset(expanded))
    assert len(rows)==20000
    assert rows[-1]==(directory/f'{19999-nesting:05}.md',nesting,False,False)
    assert all(path.name!='later.md' for path,*_ in rows)
    assert len(visited)==nesting+1 and not diagnostics


def test_cancellation_is_checked_even_when_entries_are_hidden(tmp_path,monkeypatch):
    visited=[];calls=0
    class Entry:name='.git'
    class Scan:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def __iter__(self):
            for index in range(1000):
                visited.append(index);yield Entry()
    monkeypatch.setattr(m.os,'scandir',lambda path:Scan())
    def cancelled():
        nonlocal calls
        calls+=1;return calls==3
    with pytest.raises(m.CancelledWork):m.SafeFiles(tmp_path).entries(tmp_path,cancelled)
    assert calls==3 and len(visited)<=129


def test_tree_worker_replaces_obsolete_read_and_pending_request(tmp_path,monkeypatch):
    entered=threading.Event();release=threading.Event()
    original=m.scan_filesystem_tree
    def held(files,expanded,cancelled=None):
        if 'old' in expanded:
            entered.set();assert release.wait(5)
        return original(files,expanded,cancelled)
    monkeypatch.setattr(m,'scan_filesystem_tree',held)
    worker=m.FilesystemTreeWorker();files=m.SafeFiles(tmp_path)
    try:
        worker.request('old',files,frozenset({'old'}));assert entered.wait(5)
        worker.request('middle',files,frozenset({'middle'}))
        worker.request('latest',files,frozenset())
        assert worker.pending[0]=='latest'
        release.set();assert completion(worker)[0]=='latest'
    finally:release.set();worker.close()


def test_blocked_enumeration_does_not_block_typing_frames_or_saves(workspace,tmp_path,monkeypatch):
    w=workspace;entered=threading.Event();release=threading.Event()
    original=w.files.entries
    def held(*args,**kwargs):
        entered.set();assert release.wait(5);return original(*args,**kwargs)
    monkeypatch.setattr(w.files,'entries',held)
    w.tree_worker=m.FilesystemTreeWorker();w.io_worker=m.SerialIOWorker()
    w._invalidate_tree();w.memories[m.Tile.FILESYSTEM].row=7
    try:
        first=w.frame(100,30)
        assert entered.wait(5) and 'Loading filesystem' in first.plain()
        assert w.memories[m.Tile.FILESYSTEM].row==7
        assert not any(hit.command=='tree.point' for hit in w.hits)
        w.handle_text('still editable ')
        assert w.doc.text.startswith('still editable ')
        assert 'Loading filesystem' in w.frame(100,30).plain()
        destination=tmp_path/'saved.md'
        w.perform_save(destination,None)
        with w.io_worker.condition:
            assert w.io_worker.condition.wait_for(lambda:w.io_worker.results,timeout=5)
        w._poll_io()
        assert destination.read_text(encoding='utf-8')==w.doc.text
        assert not release.is_set(), 'Saving required the directory read to finish'
        # Save completion invalidates the old directory snapshot and its read.
        assert w._tree_request is None
        release.set();w.tree_rows();completion_result=completion(w.tree_worker)
        # The polling owner, rather than the worker, applies completion.
        w.tree_worker.result=completion_result;w._poll_tree()
        assert w.tree_cache is not None
        assert destination in [row[0] for row in w.tree_cache]
    finally:
        release.set();w.tree_worker.close();w.io_worker.close()
        w.tree_worker=None;w.io_worker=None


@pytest.mark.parametrize('change',['root','expanded','remote','shutdown','request'])
def test_obsolete_tree_completion_cannot_replace_current_navigation(workspace,tmp_path,change):
    w=workspace;worker=ControlledTree();w.tree_worker=worker;w._invalidate_tree()
    assert w.tree_rows()==[]
    job=worker.requests[-1];worker.complete(job)
    if change=='root':
        other=tmp_path/'other';other.mkdir();w.files=m.SafeFiles(other)
    elif change=='expanded':w.memories[m.Tile.FILESYSTEM].expanded.add('new-folder')
    elif change=='remote':w._active_state().github=m.GitHubLocation('example','project','main','README.md',False)
    elif change=='shutdown':w._shutting_down=True
    else:w._invalidate_tree();w.tree_rows()
    w._poll_tree()
    assert w.tree_cache is None
    if change=='request':assert w._tree_request[0]==worker.requests[-1][0]


def test_tree_refresh_cancels_pending_read_and_retries_error_explicitly(workspace):
    w=workspace;worker=ControlledTree();w.tree_worker=worker;w._invalidate_tree()
    w.tree_rows();old=worker.requests[-1]
    w.refresh_tree();assert old[0] in worker.cancelled
    w.tree_rows();new=worker.requests[-1]
    worker.result=(new[0],'permission denied');w._poll_tree()
    assert w.tree_cache==[] and 'permission denied' in w.notice
    w.tree_rows();assert len(worker.requests)==2  # No per-frame failure loop.
    w.refresh_tree();w.tree_rows();assert len(worker.requests)==3


def test_tree_worker_shutdown_drops_late_results(tmp_path,monkeypatch):
    entered=threading.Event();release=threading.Event()
    def held(*args):
        entered.set();assert release.wait(5);return [],[]
    monkeypatch.setattr(m,'scan_filesystem_tree',held)
    worker=m.FilesystemTreeWorker();files=m.SafeFiles(tmp_path)
    try:
        worker.request('old',files,frozenset());assert entered.wait(5)
        worker.close();worker.request('late',files,frozenset())
        assert worker.pending is None
        release.set();worker.thread.join(5)
        assert not worker.thread.is_alive() and worker.poll() is None
    finally:release.set();worker.close()
