"""Moving/trashing files must respect in-flight opens and document identity."""
import threading
import time
import pytest
import mdbm as m


@pytest.mark.parametrize('directory',[False,True])
@pytest.mark.parametrize('operation',['move','trash'])
def test_pending_open_reserves_file_and_parent_directory(workspace,tmp_path,monkeypatch,directory,operation):
    w=workspace; folder=tmp_path/'folder'; folder.mkdir()
    source=folder/'note.md'; source.write_text('original',encoding='utf-8')
    selected=folder if directory else source
    w.tree_cache=[(selected,0,directory,False)]
    w.memories[m.Tile.FILESYSTEM].row=0
    entered=threading.Event(); release=threading.Event(); original=w.files.load
    def held(path):
        entered.set(); assert release.wait(5)
        return original(path)
    monkeypatch.setattr(w.files,'load',held)
    trashed=[];monkeypatch.setattr(w.files,'trash',lambda path:trashed.append(path))
    w.io_worker=m.SerialIOWorker()
    try:
        w.open_path(source,focus_edit=False)
        assert entered.wait(5)
        with pytest.raises(m.MDBMError,match='pending file operations'):
            if operation=='move':
                w.rename_selected(); w.overlays[-1].accept('moved')
            else:
                w.trash_selected(); w.overlays[-1].actions[0][1]()
        assert source.read_text(encoding='utf-8')=='original'
        assert not (tmp_path/'moved').exists() and not trashed
    finally:
        release.set();w.io_worker.close()
        while w.io_worker.busy():w._poll_io()
        w.io_worker=None
    assert w._state_by_path(source) is not None
    assert w._state_by_path(source).doc.text=='original'


@pytest.mark.parametrize('directory',[False,True])
def test_move_refuses_destination_owned_by_an_open_buffer(workspace,tmp_path,directory):
    w=workspace
    if directory:
        source=tmp_path/'folder';source.mkdir();(source/'note.md').write_text('source')
        destination=tmp_path/'new-folder';open_path=destination/'other.md'
    else:
        source=tmp_path/'source.md';source.write_text('source')
        destination=tmp_path/'missing.md';open_path=destination
    other=m.DocumentModel('unpublished text',open_path);other.insert('unsaved ')
    other_state=w._append_document(other)
    w.tree_cache=[(source,0,directory,False)];w.memories[m.Tile.FILESYSTEM].row=0
    w.rename_selected()
    with pytest.raises(m.MDBMError,match='another open document'):
        w.overlays[-1].accept(str(destination))
    assert source.exists() and not destination.exists()
    assert other_state.doc is other and other.dirty and other.path==open_path


def test_move_completion_cannot_target_replaced_workspace(workspace,tmp_path):
    w=workspace; source=tmp_path/'one.md'; source.write_text('source')
    w.tree_cache=[(source,0,False,False)]
    w.rename_selected(); accept=w.overlays[-1].accept
    other=tmp_path/'another';other.mkdir();w.files=m.SafeFiles(other)
    with pytest.raises(m.MDBMError,match='workspace changed'):
        accept('renamed.md')
    assert source.read_text()=='source' and not (other/'renamed.md').exists()


def test_trash_rechecks_clean_buffer_edited_while_another_affected_save_runs(workspace,tmp_path,monkeypatch):
    from test_recovery_background_lifecycle import ControlledDiskQueue, drain
    w=workspace; folder=tmp_path/'folder'; folder.mkdir()
    first=folder/'one.md'; first.write_text('one',encoding='utf-8')
    second=folder/'two.md'; second.write_text('two',encoding='utf-8')
    w.open_path(first); selected=w._active_state(); selected.doc.insert('save this ')
    w.open_path(second); other=w._active_state()
    w.tree_cache=[(folder,0,True,False)]; w.memories[m.Tile.FILESYSTEM].row=0
    queue=ControlledDiskQueue(); w.io_worker=queue
    trashed=[]; monkeypatch.setattr(w.files,'trash',lambda path:trashed.append(path))
    try:
        w.trash_selected(); w.overlay_action({'row':0})
        assert w.overlays[-1].title=='Unsaved changes'
        w.overlay_action({'row':0})
        assert selected.id in w._pending_saves
        w.activate_document(other.id); w.doc.insert('NEW WORK ')
        drain(w,queue)
        assert not trashed and w.doc is other.doc and other.doc.dirty
        assert w.overlays[-1].title=='Unsaved changes'
        w.overlay_action({'row':2})
        assert not trashed and second.read_text(encoding='utf-8')=='two'
        assert first.read_text(encoding='utf-8')=='save this one'
    finally: w.io_worker=None
