"""Interactive recovery discovery must not hold the first frame or new intent."""
import json
import threading
import time

import pytest

import mdbm as m
from test_recovery_background_lifecycle import ControlledDiskQueue, drain
from test_recovery_inventory import config
from test_recovery_storage import bundle


def make_workspace(root, **kwargs):
    source=root/'0.md'
    source.write_text('disk',encoding='utf-8')
    directory=root/'.mdbm'; directory.mkdir(exist_ok=True)
    name='recovery-'+('a'*32)+'.json'
    (directory/name).write_text(json.dumps(bundle(root,['retained unsaved work'])),encoding='utf-8')
    workspace=m.Workspace(config(root),source,defer_recovery=True,**kwargs)
    return workspace,source,name


def test_interactive_constructor_defers_archive_scan_and_first_frame(tmp_path,monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(m.StateStore,'recovery_inventory',
                      lambda *args,**kwargs:pytest.fail('Constructor must not scan recovery archives'))
        workspace,source,name=make_workspace(tmp_path)
        try:
            assert workspace.doc.text=='disk'
            assert workspace._startup_recovery_pending and not workspace.overlays
            assert workspace.frame(80,24).width==80
            assert (workspace.store.directory/name).exists()
        finally: workspace.store.close()


def test_deferred_scan_offers_current_candidate_once_without_reading_on_controller(tmp_path,monkeypatch):
    workspace,source,name=make_workspace(tmp_path)
    queue=ControlledDiskQueue(); workspace.io_worker=queue
    try:
        phase='controller'; calls=[]
        original=workspace.store.recovery_metadata
        mutable=workspace.store.can_modify_recovery
        def metadata(*args,**kwargs):
            assert phase=='worker'
            calls.append(args[0]); return original(*args,**kwargs)
        def can_modify(*args,**kwargs):
            assert phase=='worker'
            return mutable(*args,**kwargs)
        monkeypatch.setattr(workspace.store,'recovery_metadata',metadata)
        monkeypatch.setattr(workspace.store,'can_modify_recovery',can_modify)
        workspace._start_startup_recovery(); workspace._start_startup_recovery()
        assert len(queue.pending)==1 and not calls and not workspace.overlays
        workspace.frame(80,24)
        phase='worker'; queue.run_next()
        phase='controller'; workspace._poll_io()
        assert calls==[name]
        assert workspace.overlays[-1].title=='Unsaved recovery found'
        assert workspace.doc.text=='disk' and source.read_text()=='disk'
        assert workspace._startup_recovery_cancel is None
    finally:
        workspace.io_worker=None; workspace.store.close()


@pytest.mark.parametrize('change',['edit','cursor','selection','new_buffer','activate','layout',
                                   'new_dialog','command','root','closing','shutdown'])
def test_late_startup_offer_cannot_displace_newer_workspace_intent(tmp_path,change):
    workspace,source,name=make_workspace(tmp_path)
    queue=ControlledDiskQueue(); workspace.io_worker=queue
    try:
        workspace._start_startup_recovery()
        queue.run_next()  # Found a candidate, but its completion is not published yet.
        if change=='edit': workspace.doc.insert('new typing')
        elif change=='cursor': workspace.doc.cursor=1
        elif change=='selection': workspace.doc.anchor=0
        elif change=='new_buffer': workspace.new_document()
        elif change=='activate': workspace.activate_document(workspace.active_document_id)
        elif change=='layout': workspace.set_layout('focus',m.Tile.FILESYSTEM)
        elif change=='new_dialog': workspace.open_palette()
        elif change=='command': workspace.dispatch('edit.copy')
        elif change=='root': workspace.change_root(tmp_path/'..')
        elif change=='closing': workspace._closing=True
        else: workspace._shutting_down=True
        previous=tuple(workspace.overlays); doc=workspace.doc
        workspace._cancel_obsolete_startup_recovery()
        workspace._poll_io()
        assert tuple(workspace.overlays)==previous
        assert workspace.doc is doc
        assert (workspace.store.directory/name).exists()
        assert source.read_text()=='disk'
    finally:
        workspace.io_worker=None; workspace.store.close()


def test_cancelled_startup_scan_releases_disk_queue_for_a_new_file_save(tmp_path,monkeypatch):
    workspace,source,name=make_workspace(tmp_path)
    entered=threading.Event(); release=threading.Event(); saved=threading.Event()
    original=workspace.store.recovery_metadata
    controller=threading.get_ident(); calls=[]
    def stalled_metadata(*args,**kwargs):
        calls.append(threading.get_ident()); entered.set()
        assert release.wait(5), 'Test failed to release the controlled disk read'
        return original(*args,**kwargs)
    monkeypatch.setattr(workspace.store,'recovery_metadata',stalled_metadata)
    worker=m.SerialIOWorker(); workspace.io_worker=worker
    try:
        workspace._start_startup_recovery()
        assert entered.wait(5)
        assert workspace.frame(80,24).height==24
        workspace.doc.insert('new ')
        workspace.save(after=saved.set)
        workspace._cancel_obsolete_startup_recovery()
        assert workspace._startup_recovery_cancel.is_set()
        release.set()
        deadline=time.monotonic()+5
        while not saved.is_set() and time.monotonic()<deadline:
            workspace._poll_io()
            saved.wait(.005)
        assert saved.is_set() and source.read_text()=='new disk'
        assert calls and all(ident!=controller for ident in calls)
        assert not workspace.overlays
        assert (workspace.store.directory/name).exists()
        worker.close()
        workspace._poll_io(worker)
    finally:
        release.set(); worker.close(); workspace.io_worker=None; workspace.store.close()


def test_startup_scan_cancellation_stops_before_inspecting_more_archives(tmp_path,monkeypatch):
    workspace,source,name=make_workspace(tmp_path)
    cancelled=threading.Event(); calls=[]
    for index in range(40):
        path=workspace.store.directory/('recovery-'+f'{index:032x}'+'.json')
        path.write_text(json.dumps(bundle(tmp_path/'other',[str(index)])),encoding='utf-8')
    original=workspace.store.recovery_metadata
    def metadata(*args,**kwargs):
        calls.append(args[0]); result=original(*args,**kwargs)
        cancelled.set(); return result
    monkeypatch.setattr(workspace.store,'recovery_metadata',metadata)
    try:
        with pytest.raises(m.CancelledWork):
            workspace._find_recovery(workspace.store,workspace.files.root,workspace.files.max_bytes,
                                     source,cancelled.is_set)
        assert len(calls)==1
        assert len(list(workspace.store.directory.glob('recovery-*.json')))==41
    finally: workspace.store.close()


def test_inventory_cancellation_is_checked_while_enumerating_entries(tmp_path,monkeypatch):
    store=m.StateStore(tmp_path/'state')
    try:
        names=[]
        for index in range(50):
            path=store.directory/('recovery-'+f'{index:032x}'+'.json')
            path.write_bytes(b'{}'); names.append(path)
        visits=[]
        def paths():
            for path in names:
                visits.append(path)
                yield path
        monkeypatch.setattr(store,'_snapshot_paths',paths)
        with pytest.raises(m.CancelledWork):
            store.recovery_inventory(cancelled=lambda:len(visits)>=4)
        assert len(visits)==4
        assert all(path.exists() for path in names)
    finally: store.close()


def test_failed_deferred_scan_remains_nonfatal_and_inventory_is_retryable(tmp_path,monkeypatch):
    workspace,source,name=make_workspace(tmp_path)
    queue=ControlledDiskQueue(); workspace.io_worker=queue
    def fail(*args,**kwargs): raise OSError('temporary archive enumeration failure')
    try:
        monkeypatch.setattr(workspace.store,'recovery_inventory',fail)
        workspace._start_startup_recovery(); drain(workspace,queue)
        assert not workspace.overlays and workspace.doc.text=='disk'
        assert workspace.notice_error and 'Recovery inventory can retry' in workspace.notice
        assert any('temporary archive enumeration failure' in item for item in workspace.diagnostics)
        assert (workspace.store.directory/name).exists()
    finally:
        workspace.io_worker=None; workspace.store.close()


def test_no_restore_never_schedules_startup_scan(tmp_path):
    workspace,_,_=make_workspace(tmp_path,restore=False)
    queue=ControlledDiskQueue(); workspace.io_worker=queue
    try:
        workspace._start_startup_recovery()
        assert not workspace._startup_recovery_pending and not queue.pending
    finally:
        workspace.io_worker=None; workspace.store.close()


def test_many_unreadable_archives_have_bounded_startup_diagnostics(tmp_path):
    workspace,source,name=make_workspace(tmp_path,restore=False)
    try:
        (workspace.store.directory/name).unlink()
        for index in range(70):
            (workspace.store.directory/('recovery-'+f'{index:032x}'+'.json')).write_bytes(b'{broken')
        match,diagnostics=workspace._find_recovery(workspace.store,tmp_path,4096,source)
        assert match is None and len(diagnostics)==33
        assert diagnostics[-1]=='Recovery inventory: 38 additional unreadable archives retained.'
        assert len(list(workspace.store.directory.glob('recovery-*.json')))==70
    finally: workspace.store.close()
