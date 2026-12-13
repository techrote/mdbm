"""Remote sources remain separate from explicitly created, recoverable local copies."""
import pytest

import mdbm as m
from test_github_remote import github_workspace
from test_github_background import remote_workspace, remote, drain


@pytest.mark.parametrize('directory',[False,True])
def test_local_copy_is_independent_and_uses_ordinary_save_as(github_workspace,tmp_path,directory):
    w,calls=github_workspace
    w.open_target('https://github.com/example/project' if directory else
                  'https://github.com/example/project/blob/main/README.md')
    source=w._active_state(); original=source.doc.text
    source.doc.cursor=min(8,len(original)); source.doc.anchor=2
    before=list(tmp_path.iterdir()); requests=len(calls)
    assert next(item for item in w.menu_items('File') if item.command=='file.local_copy').enabled
    w.dispatch('file.local_copy')
    copied=w._active_state()
    assert copied is not source and copied.github is None
    assert copied.doc.text==original and copied.doc.path is None
    assert not copied.doc.readonly and copied.doc.dirty
    assert (copied.doc.cursor,copied.doc.anchor)==(source.doc.cursor,source.doc.anchor)
    assert w.layout.focus==m.Tile.EDIT
    assert list(tmp_path.iterdir())==before and len(calls)==requests
    assert not next(item for item in w.menu_items('File') if item.command=='file.local_copy').enabled
    copied.doc.anchor=None; copied.doc.cursor=0; copied.doc.insert('local edit\n')
    w.save()
    assert w.overlays[-1].title=='Save As'
    w.overlays[-1].accept('local-copy.md')
    assert (tmp_path/'local-copy.md').read_text(encoding='utf-8')==copied.doc.text
    assert not copied.doc.dirty and copied.doc.path==tmp_path/'local-copy.md'
    assert source.doc.text==original and source.doc.readonly and not source.doc.dirty
    w.activate_document(source.id); w.refresh_github()
    assert copied.doc.text.startswith('local edit\n') and len(calls)>requests


@pytest.mark.parametrize('text',['','# Draft\n\n界 🙂\n'])
def test_unpublished_copy_is_dirty_and_included_in_recovery(workspace,text):
    w=workspace
    w.set_document(m.DocumentModel(text)); w.doc.readonly=True
    source=w._active_state(); source.github=remote()
    w.copy_github_to_local(); copied=w._active_state()
    record=w.recovery_data()
    assert copied.doc.dirty and record is not None
    assert len(record['documents'])==1
    saved=record['documents'][0]
    assert saved['document_id']==copied.id and saved['path'] is None
    assert saved['text']==text and saved['digest']!=saved['baseline']
    w.close_document()
    assert w.overlays[-1].title=='Unsaved changes'
    assert source.doc.readonly and source.github is not None


def test_local_copy_requires_remote_source(workspace):
    before=list(workspace.documents)
    with pytest.raises(m.MDBMError,match='GitHub document'): workspace.copy_github_to_local()
    assert workspace.documents==before


@pytest.mark.parametrize('action',['new','local','remote','copy'])
def test_pending_remote_open_reserves_slot_for_all_document_creation(
        remote_workspace,tmp_path,monkeypatch,action):
    w,entered,release,_=remote_workspace
    if action=='copy':
        w._active_state().github=remote('source.md'); w.doc.readonly=True
    monkeypatch.setattr(m,'MAX_OPEN_DOCUMENTS',2)
    w.open_github_location(remote('pending.md')); assert entered.wait(5)
    path=tmp_path/'local.md'; path.write_text('# Local',encoding='utf-8')
    operation={'new':w.new_document,'local':lambda:w.open_path(path),
               'remote':lambda:w.open_github_location(remote('other.md')),
               'copy':w.copy_github_to_local}[action]
    with pytest.raises(m.MDBMError,match='At most 2'): operation()
    assert len(w.documents)==1
    release.set(); drain(w)
    assert len(w.documents)==2 and any(st.github.path=='pending.md' for st in w.documents if st.github)


def test_refresh_of_existing_remote_does_not_reserve_an_additional_slot(
        remote_workspace,monkeypatch):
    w,entered,release,_=remote_workspace
    release.set(); w.open_github_location(remote()); drain(w)
    monkeypatch.setattr(m,'MAX_OPEN_DOCUMENTS',3)
    release.clear(); entered.clear()
    w.refresh_github(); assert entered.wait(5)
    w.new_document(); local=w.doc
    release.set(); drain(w)
    assert len(w.documents)==3 and w.doc is local

