"""Recovery identities must never turn remote tabs into writable remote targets."""
import hashlib

import pytest

import mdbm as m
from test_github_remote import file_data, make_workspace
from test_recovery_background_lifecycle import ControlledDiskQueue


def open_remote(workspace,monkeypatch):
    def get(url,limit):
        if '/contents/README.md' in url: return file_data('# Remote reference\n')
        return [{'type':'file','path':'README.md'}]
    monkeypatch.setattr(workspace.github,'_request_json',get)
    workspace.open_target('https://github.com/example/project/blob/main/README.md')
    state=workspace._active_state()
    assert state.github is not None and state.doc.readonly
    return state


def colliding_recovery(workspace,state):
    text='recovered local unsaved work'
    item={'document_id':state.id,'path':None,'text':text,
          'digest':hashlib.sha256(text.encode()).hexdigest(),
          'baseline':hashlib.sha256(b'').hexdigest(),'fingerprint':None}
    return {'schema':'mdbm-recovery/2.0','root':str(workspace.files.root),
            'documents':[item],'active_document':state.id,'timestamp':1}


def test_untitled_recovery_id_collision_preserves_remote_and_saves_local_copy(tmp_path,monkeypatch):
    workspace=make_workspace(tmp_path)
    remote=open_remote(workspace,monkeypatch)
    before=remote.doc; location=remote.github; count=len(workspace.documents)
    recovered=colliding_recovery(workspace,remote)
    workspace.restore_recovery_bundle(recovered)
    local=workspace._active_state()
    assert len(workspace.documents)==count+1 and local.id!=remote.id
    assert remote.doc is before and remote.doc.readonly and remote.github==location
    assert local.github is None and not local.doc.readonly and local.doc.dirty
    destination=tmp_path/'recovered.md'
    workspace.perform_save(destination,None)
    assert destination.read_text()=='recovered local unsaved work'
    assert not local.doc.dirty and remote.doc is before


def test_recovery_collision_respects_capacity_without_replacing_remote(tmp_path,monkeypatch):
    workspace=make_workspace(tmp_path)
    workspace._active_state().placeholder=False  # A retained user buffer uses its slot.
    remote=open_remote(workspace,monkeypatch)
    identities=[(state.id,state.doc,state.github) for state in workspace.documents]
    monkeypatch.setattr(m,'MAX_OPEN_DOCUMENTS',len(workspace.documents))
    with pytest.raises(m.MDBMError,match='open-document limit'):
        workspace.restore_recovery_bundle(colliding_recovery(workspace,remote))
    assert [(state.id,state.doc,state.github) for state in workspace.documents]==identities
    assert remote.doc.readonly and not remote.doc.dirty


def test_pending_remote_refresh_cannot_overwrite_recovered_local_text(tmp_path,monkeypatch):
    workspace=make_workspace(tmp_path)
    remote=open_remote(workspace,monkeypatch)
    queue=ControlledDiskQueue(); workspace.github_worker=queue
    try:
        monkeypatch.setattr(workspace.github,'_request_json',
            lambda url,limit:file_data('# Refreshed reference\n') if '/contents/README.md' in url else [])
        workspace.refresh_github()
        assert len(queue.pending)==1
        workspace.restore_recovery_bundle(colliding_recovery(workspace,remote))
        local=workspace._active_state(); text=local.doc.text
        queue.run_next(); workspace._poll_io(queue)
        assert workspace._active_state() is local and local.doc.text==text and local.doc.dirty
        assert local.github is None and not local.doc.readonly
        assert remote.doc.text=='# Refreshed reference\n' and remote.doc.readonly
    finally: workspace.github_worker=None


def test_restarted_remote_session_restores_colliding_local_archive_separately(tmp_path,monkeypatch):
    first=make_workspace(tmp_path,persist=True)
    archive='recovery-'+('b'*32)+'.json'
    try:
        remote=open_remote(first,monkeypatch)
        location=remote.github; remote_id=remote.id
        first.persist_session()
        first.store.write(archive,colliding_recovery(first,remote))
    finally: first.store.close()
    second=make_workspace(tmp_path,persist=True,restore=True)
    try:
        assert second.overlays[-1].title=='Unsaved recovery found'
        assert second._state_by_id(remote_id).github==location
        second.overlays[-1].actions[0][1]()
        local=second._active_state()
        assert local.id!=remote_id and local.github is None and local.doc.dirty
        assert not local.doc.readonly
        retained=second._state_by_id(remote_id)
        assert retained.github==location and retained.doc.readonly
        assert retained.doc.text=='# Remote reference\n'
        assert not (second.store.directory/archive).exists()
        saved=second.store.read_recovery(second.store.recovery_name,4096)
        assert len(saved['documents'])==1 and saved['documents'][0]['text']==local.doc.text
    finally: second.store.close()
