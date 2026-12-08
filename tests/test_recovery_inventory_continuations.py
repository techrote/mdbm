"""Confirmed recovery mutations finish without dismissing newer user work."""
import hashlib

import pytest

import mdbm as m
from test_recovery_background_lifecycle import ControlledDiskQueue, drain
from test_recovery_inventory import config
from test_recovery_storage import bundle


def make_workspace(root):
    source=root/'0.md'; source.write_text('disk',encoding='utf-8')
    workspace=m.Workspace(config(root),source,restore=False)
    name='recovery-'+('a'*32)+'.json'
    workspace.store.write(name,bundle(root,['retained draft']))
    return workspace,source,name


def submit_mutation(workspace,name,operation,queue):
    archive=workspace.store.directory/name
    if operation=='unreadable':
        archive.write_bytes(b'{broken archive')
        workspace.inspect_recovery(name)
        assert workspace.overlays[-1].title=='Unreadable recovery snapshot'
        workspace.io_worker=queue
        workspace.overlay_action({'row':0})
    elif operation=='discard':
        metadata=workspace.store.recovery_metadata(name,workspace.files.max_bytes)
        workspace.io_worker=queue
        workspace._discard_recovery_snapshot(name,metadata,None,inventory=True)
    else:
        orphan=workspace.store.directory/('content-'+hashlib.sha256(b'orphan').hexdigest()+'.bin')
        orphan.write_bytes(b'orphan')
        workspace.io_worker=queue
        workspace.dispatch('recovery.cleanup')
        return orphan
    return archive


@pytest.mark.parametrize('operation',['discard','unreadable','cleanup'])
@pytest.mark.parametrize('change',['input','palette','root','edit','edit_scroll','view_scroll',
                                   'horizontal_scroll','tree_selection','tree_filter','tree_expansion'])
def test_recovery_mutation_completion_preserves_newer_dialog_or_workspace(tmp_path,operation,change):
    w,source,name=make_workspace(tmp_path); queue=ControlledDiskQueue()
    try:
        if change in ('edit_scroll','view_scroll'):
            source.write_text('disk\n\n'*40,encoding='utf-8')
            w.set_document(m.DocumentModel.loaded(w.files.load(source)),clear_recovery=False)
            w.parse_sync(40)
        source_text=source.read_text()
        removed=submit_mutation(w,name,operation,queue)
        assert queue.pending and removed.exists()
        if change=='input':
            w.request_text('Save As','keep-this-name.md',lambda value:None)
        elif change=='palette':
            w.open_palette(); w.overlays[-1].editor.insert('Save As')
        elif change=='root':
            other=tmp_path/'other'; other.mkdir(); w.change_root(other)
        elif change=='edit': w.doc.insert('new work ')
        elif change=='edit_scroll': w.scroll_tile(m.Tile.EDIT,1)
        elif change=='view_scroll': w.scroll_tile(m.Tile.VIEW,1)
        elif change=='horizontal_scroll': w.memories[m.Tile.EDIT].scroll_x+=1
        elif change=='tree_selection': w.tree_point({'row':1,'button':'left'})
        elif change=='tree_filter': w.memories[m.Tile.FILESYSTEM].filter='new query'
        else: w.memories[m.Tile.FILESYSTEM].expanded.add('subfolder')
        dialogs=list(w.overlays); doc=w.doc; files=w.files
        drain(w,queue)
        assert not removed.exists()  # The earlier explicit mutation still finishes.
        assert w.overlays==dialogs and w.doc is doc and w.files is files
        if dialogs and dialogs[-1].editor:
            assert dialogs[-1].editor.text==('keep-this-name.md' if change=='input' else 'Save As')
        assert source.read_text()==source_text
    finally: w.io_worker=None; w.store.close()


@pytest.mark.parametrize('operation',['discard','unreadable','cleanup'])
def test_current_mutation_completion_returns_to_updated_inventory(tmp_path,operation):
    w,source,name=make_workspace(tmp_path); queue=ControlledDiskQueue()
    try:
        removed=submit_mutation(w,name,operation,queue)
        drain(w,queue)
        assert not removed.exists()
        assert w.overlays[-1].title.startswith('Recovery inventory')
        assert source.read_text()=='disk'
    finally: w.io_worker=None; w.store.close()


@pytest.mark.parametrize('operation',['inspect','restore'])
def test_recovery_ownership_advisory_is_resolved_on_worker(tmp_path,monkeypatch,operation):
    w,source,name=make_workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    metadata=w.store.recovery_metadata(name,w.files.max_bytes)
    phase='controller'; probes=[]; original=w.store.can_modify_recovery
    def can_modify(*args,**kwargs):
        assert phase=='worker', 'Ownership advisory must not read leases on the controller'
        probes.append(args[0]); return original(*args,**kwargs)
    monkeypatch.setattr(w.store,'can_modify_recovery',can_modify)
    try:
        if operation=='inspect': w.inspect_recovery(name)
        else: w._restore_recovery_snapshot(name,metadata,None)
        for _ in range(20):
            if not queue.pending and not queue.results: break
            phase='worker'
            if queue.pending: queue.run_next()
            phase='controller'; w._poll_io()
        assert probes
        if operation=='inspect':
            assert w.overlays[-1].title=='Recovery snapshot' and w.doc.text=='disk'
        else:
            assert w.doc.text=='retained draft' and not (w.store.directory/name).exists()
        assert source.read_text()=='disk'
    finally: w.io_worker=None; w.store.close()
