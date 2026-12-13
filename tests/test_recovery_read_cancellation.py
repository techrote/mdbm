"""Cancelled archive reads must release the disk lane without consuming recovery."""
import concurrent.futures
import contextlib
import json
import threading
import time

import pytest

import mdbm as m
from test_recovery_background_lifecycle import ControlledDiskQueue, drain
from test_recovery_inventory import config
from test_recovery_storage import bundle


def workspace_with_archive(root, *, legacy=False):
    source=root/'0.md'; source.write_text('disk',encoding='utf-8')
    workspace=m.Workspace(config(root),source,restore=False)
    name='recovery-'+('b'*32)+'.json'
    record=bundle(root,['retained '+('é😀\\"\n'*40000)])
    if legacy:
        (workspace.store.directory/name).write_text(json.dumps(record),encoding='utf-8')
    else: workspace.store.write(name,record)
    metadata=workspace.store.recovery_metadata(name,workspace.files.max_bytes)
    return workspace,source,name,metadata


def start_read(workspace,operation,name,metadata):
    if operation=='inventory': workspace.show_recovery_inventory()
    elif operation=='inspect': workspace.inspect_recovery(name)
    else: workspace._restore_recovery_snapshot(name,metadata,None)


@pytest.mark.parametrize('operation',['inventory','inspect','restore'])
def test_escape_cancels_queued_archive_read_before_any_disk_access(tmp_path,monkeypatch,operation):
    workspace,source,name,metadata=workspace_with_archive(tmp_path)
    queue=ControlledDiskQueue(); workspace.io_worker=queue
    try:
        start_read(workspace,operation,name,metadata)
        workspace.escape()
        def no_read(*args,**kwargs): pytest.fail('A cancelled queued read must not reach disk')
        with monkeypatch.context() as patch:
            patch.setattr(workspace.store,'_open_recovery_regular',no_read)
            patch.setattr(workspace.store,'_snapshot_paths',no_read)
            drain(workspace,queue)
        assert not workspace.overlays and workspace.doc.text=='disk'
        assert (workspace.store.directory/name).exists()
        assert source.read_text()=='disk'
        assert not workspace._recovery_reads
    finally:
        workspace.io_worker=None; workspace.store.close()


@pytest.mark.parametrize('change',['dialog','root','closing','shutdown'])
def test_obsolete_inventory_read_is_cancelled_by_the_controller(tmp_path,monkeypatch,change):
    workspace,source,name,metadata=workspace_with_archive(tmp_path)
    queue=ControlledDiskQueue(); workspace.io_worker=queue
    try:
        workspace.show_recovery_inventory()
        if change=='dialog': workspace.info('New intent','Keep this dialog')
        elif change=='root': workspace.files=m.SafeFiles(tmp_path.parent)
        elif change=='closing': workspace._closing=True
        else: workspace._shutting_down=True
        workspace._last_recovery_time=workspace._last_session_time=time.monotonic()
        workspace.tick_once()
        def no_read(*args,**kwargs): pytest.fail('An obsolete inventory must not enumerate archives')
        monkeypatch.setattr(workspace.store,'_snapshot_paths',no_read)
        drain(workspace,queue)
        assert not workspace._recovery_reads
        assert workspace.doc.text=='disk' and (workspace.store.directory/name).exists()
        assert not any(overlay.title=='Recovery operation failed' for overlay in workspace.overlays)
        if change=='dialog': assert workspace.overlays[-1].title=='New intent'
    finally:
        workspace.io_worker=None; workspace.store.close()


@pytest.mark.parametrize('operation',['metadata','inspect','restore'])
def test_cancelled_read_abandons_guard_wait_without_releasing_other_owner(tmp_path,operation):
    workspace,_,name,metadata=workspace_with_archive(tmp_path)
    entered=threading.Event(); cancelled=threading.Event(); attempts=0
    def is_cancelled():
        nonlocal attempts
        attempts+=1
        if attempts>=2: entered.set()
        return cancelled.is_set()
    def read():
        if operation=='metadata':
            return workspace.store.recovery_metadata(name,workspace.files.max_bytes,cancelled=is_cancelled)
        if operation=='inspect':
            return workspace.store.inspect_recovery_revision(name,workspace.files.max_bytes,cancelled=is_cancelled)
        return workspace.store.read_recovery(name,workspace.files.max_bytes,
                                            expected_metadata=metadata,cancelled=is_cancelled)
    pool=concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        with m.StateFileLock(workspace.store.directory/'recovery.guard',True):
            future=pool.submit(read)
            assert entered.wait(3), 'Read never reached its cancellable guard wait'
            cancelled.set()
            with pytest.raises(m.CancelledWork): future.result(timeout=3)
            with pytest.raises(OSError):
                m.StateFileLock(workspace.store.directory/'recovery.guard')
        assert (workspace.store.directory/name).exists()
        assert workspace.store.read_recovery(name,workspace.files.max_bytes)['documents'][0]['text']
    finally:
        cancelled.set(); pool.shutdown(wait=True,cancel_futures=True); workspace.store.close()


def test_cancelled_blob_restore_stops_at_a_chunk_and_preserves_all_material(tmp_path,monkeypatch):
    workspace,source,name,metadata=workspace_with_archive(tmp_path)
    cancelled=threading.Event(); reads=[]
    original=workspace.store._open_recovery_regular
    @contextlib.contextmanager
    def open_content(path,text=False):
        with original(path,text) as stream:
            if path.suffix!='.bin': yield stream; return
            class Stream:
                def read(self,size=-1):
                    reads.append(size); value=stream.read(size); cancelled.set(); return value
            yield Stream()
    before={path.name:path.read_bytes() for path in workspace.store.directory.iterdir()
            if path.suffix in ('.json','.bin')}
    try:
        monkeypatch.setattr(workspace.store,'_open_recovery_regular',open_content)
        with pytest.raises(m.CancelledWork):
            workspace.store.read_recovery(name,workspace.files.max_bytes,
                                          expected_metadata=metadata,cancelled=cancelled.is_set)
        assert reads==[65536]
        assert {path.name:path.read_bytes() for path in workspace.store.directory.iterdir()
                if path.suffix in ('.json','.bin')}==before
        with m.StateFileLock(workspace.store.directory/'recovery.guard'): pass
        assert source.read_text()=='disk'
    finally: workspace.store.close()


def test_cancelled_large_legacy_inventory_yields_to_a_new_file_save(tmp_path,monkeypatch):
    workspace,source,name,metadata=workspace_with_archive(tmp_path,legacy=True)
    entered=threading.Event(); release=threading.Event(); saved=threading.Event()
    cancelled_reads=[]; original=workspace.store._open_recovery_regular
    @contextlib.contextmanager
    def delayed_archive(path,text=False):
        with original(path,text) as stream:
            if path.name!=name or entered.is_set(): yield stream; return
            class Stream:
                def fileno(self): return stream.fileno()
                def read(self,size=-1):
                    cancelled_reads.append(size)
                    if len(cancelled_reads)==1:
                        entered.set()
                        assert release.wait(5), 'Test did not release the controlled archive read'
                    return stream.read(size)
            yield Stream()
    monkeypatch.setattr(workspace.store,'_open_recovery_regular',delayed_archive)
    worker=m.SerialIOWorker(); workspace.io_worker=worker
    try:
        workspace.show_recovery_inventory()
        assert entered.wait(5)
        workspace.escape(); workspace.doc.insert('new '); workspace.save(after=saved.set)
        release.set()
        deadline=time.monotonic()+5
        while not saved.is_set() and time.monotonic()<deadline:
            workspace._poll_io(); saved.wait(.005)
        assert saved.is_set() and source.read_text()=='new disk'
        assert cancelled_reads==[65536]
        assert not workspace.overlays and not workspace._recovery_reads
        assert (workspace.store.directory/name).exists()
    finally:
        release.set(); worker.close(); workspace._poll_io(worker)
        workspace.io_worker=None; workspace.store.close()


def test_confirmed_discard_is_not_cancelled_when_a_later_dialog_closes(tmp_path):
    workspace,source,name,metadata=workspace_with_archive(tmp_path)
    queue=ControlledDiskQueue(); workspace.io_worker=queue
    try:
        workspace._discard_recovery_snapshot(name,metadata,None)
        workspace.info('Later dialog','Unrelated'); workspace.escape()
        drain(workspace,queue)
        assert not (workspace.store.directory/name).exists()
        assert source.read_text()=='disk'
    finally:
        workspace.io_worker=None; workspace.store.close()


def test_rejected_read_submission_releases_its_cancellation_registration(tmp_path,monkeypatch):
    workspace,_,name,_=workspace_with_archive(tmp_path)
    try:
        monkeypatch.setattr(workspace,'submit_io',lambda *args,**kwargs:False)
        workspace.inspect_recovery(name)
        assert not workspace.overlays and not workspace._recovery_reads
        assert (workspace.store.directory/name).exists()
    finally: workspace.store.close()
