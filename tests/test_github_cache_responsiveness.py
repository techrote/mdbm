"""Rendering must never wait for disposable cache disk I/O."""
import threading

import pytest

import mdbm as m
from test_github_remote import FakeStore, make_workspace, file_data
from test_github_background import drain


@pytest.mark.parametrize('operation',['read','write'])
def test_memory_peek_completes_while_disk_operation_is_blocked(monkeypatch,operation):
    store=FakeStore();cache=m.GitHubCache(store)
    cache.put('cold','disk body');cache.put('visible','already visible')
    if operation=='read':
        with cache.lock:
            cache.memory_bytes-=cache.memory_sizes.pop('cold');cache.memory.pop('cold')
    entered=threading.Event();release=threading.Event();finished=threading.Event()
    original=getattr(store,operation)

    def blocked(*args,**kwargs):
        entered.set();assert release.wait(5)
        return original(*args,**kwargs)

    monkeypatch.setattr(store,operation,blocked)
    task=threading.Thread(target=(lambda:cache.get('cold')) if operation=='read'
                          else lambda:cache.put('new','new body'))
    observed=[]
    def peek():
        observed.append(cache.peek('visible'));observed.append(cache.peek('missing'))
        finished.set()
    reader=threading.Thread(target=peek)
    try:
        task.start();assert entered.wait(5)
        reader.start();assert finished.wait(5), 'Memory reads waited for held disk operation'
        assert observed[0]['body']=='already visible' and observed[1] is None
        assert not release.is_set()
    finally:
        release.set();task.join(5)
        if reader.ident is not None:reader.join(5)
        cache.close()
    assert not task.is_alive() and not reader.is_alive()


def test_close_fences_new_reads_and_waits_for_accepted_disk_publication(monkeypatch):
    store=FakeStore();cache=m.GitHubCache(store)
    entered=threading.Event();release=threading.Event();closed=threading.Event()
    barrier=threading.Event()
    original=store.write
    def blocked(*args):
        entered.set();assert release.wait(5);return original(*args)
    monkeypatch.setattr(store,'write',blocked)
    writer=threading.Thread(target=lambda:cache.put('accepted','body'))
    closer=threading.Thread(target=lambda:(cache.close(),closed.set()))
    try:
        writer.start();assert entered.wait(5)
        disk_lock=cache.disk_lock
        class ObservedBarrier:
            def __enter__(self):
                barrier.set();disk_lock.acquire()
            def __exit__(self,*unused):disk_lock.release()
        monkeypatch.setattr(cache,'disk_lock',ObservedBarrier())
        closer.start()
        # Closed is observable before the disk barrier finishes, so UI reads
        # cannot revive state while shutdown waits for the accepted writer.
        assert barrier.wait(5)
        assert cache.closed and cache.peek('accepted') is None and not closed.is_set()
        release.set();writer.join(5);closer.join(5)
        assert closed.is_set() and cache.store is None
        before=dict(store.records);cache.put('late','refused')
        assert store.records==before and cache._name('accepted') in store.records
    finally:
        release.set();writer.join(5)
        if closer.ident is not None:closer.join(5)


def test_directory_memory_lookup_never_reads_disk(monkeypatch):
    store=FakeStore();writer=m.GitHubCache(store)
    loc=m.GitHubLocation('example','project','main','',True)
    key=m.github_cache_key('directory',loc,'')
    writer.put(key,[{'path':'README.md','directory':False}])
    client=m.GitHubClient(store)
    original=store.read
    monkeypatch.setattr(store,'read',lambda *args:pytest.fail('Memory-only directory touched disk'))
    assert client.cached_directory(loc,memory_only=True) is None
    monkeypatch.setattr(store,'read',original)
    assert client.cached_directory(loc)[0].path=='README.md'
    monkeypatch.setattr(store,'read',lambda *args:pytest.fail('Warm directory touched disk'))
    assert client.cached_directory(loc,memory_only=True)[0].path=='README.md'


def test_remote_tree_render_does_not_cold_load_disk_cache(tmp_path,monkeypatch):
    w=make_workspace(tmp_path)
    monkeypatch.setattr(w.github,'_request_json',lambda url,limit:
        file_data('# Remote') if '/contents/' in url else [{'type':'file','path':'README.md'}])
    w.open_target('https://github.com/example/project/blob/main/README.md')
    w.tree_cache=None
    with w.github.cache.lock:
        w.github.cache.memory.clear();w.github.cache.memory_sizes.clear();w.github.cache.memory_bytes=0
    monkeypatch.setattr(w.github.cache,'get',lambda *args:pytest.fail('Render tried a disk cache read'))
    assert w.tree_rows()==[]
    w.frame(80,24)


def test_cold_remote_tree_queues_cache_read_and_restores_rows_without_network(tmp_path,monkeypatch):
    w=make_workspace(tmp_path);w.github=m.GitHubClient(FakeStore())
    monkeypatch.setattr(w.github,'_request_json',lambda url,limit:
        file_data('# Remote') if '/contents/' in url else [{'type':'file','path':'README.md'}])
    w.open_target('https://github.com/example/project/blob/main/README.md')
    with w.github.cache.lock:
        w.github.cache.memory.clear();w.github.cache.memory_sizes.clear();w.github.cache.memory_bytes=0
    monkeypatch.setattr(w.github,'_request_json',lambda *args:pytest.fail('Intact disk cache should avoid network'))
    w.github_worker=m.GitHubIOWorker();w._invalidate_tree()
    try:
        assert w.tree_rows()==[] and w._pending_github
        drain(w)
        assert [row[0].name for row in w.tree_rows()]==['README.md']
        assert not w._pending_github
    finally:w.github.close();w.github_worker.close()
