"""Input dialogs keep their document or rooted workspace during async work."""
import pytest

import mdbm as m
from test_github_remote import make_workspace
from test_recovery_background_lifecycle import ControlledDiskQueue


@pytest.mark.parametrize('command,value',[('edit.find','needle'),('edit.goto','2')])
def test_save_conflict_cannot_redirect_find_or_goto(tmp_path,command,value):
    first=tmp_path/'first.md'; second=tmp_path/'second.md'
    first.write_text('needle first\nsecond\nthird',encoding='utf-8')
    second.write_text('needle second\nnext',encoding='utf-8')
    w=make_workspace(tmp_path)
    w.set_document(m.DocumentModel.loaded(w.files.load(first))); a=w._active_state()
    w.open_path(second); b=w._active_state()
    w.activate_document(a.id); w.doc.insert('changed ')
    queue=ControlledDiskQueue(); w.io_worker=queue
    w.save(); first.write_text('external first',encoding='utf-8')
    w.activate_document(b.id); w.dispatch(command); w.handle_text(value)
    before=(a.doc.cursor,a.doc.anchor,b.doc.cursor,b.doc.anchor)
    queue.run_next(); w._poll_io()
    assert w._active_state() is a and w.overlays[-1].title=='File conflict'
    w.handle_key('escape','input.escape'); w.handle_key('enter','input.enter')
    assert (a.doc.cursor,a.doc.anchor,b.doc.cursor,b.doc.anchor)==before
    assert w.notice_error and 'document changed' in w.notice


@pytest.mark.parametrize('command',['edit.find','edit.goto'])
def test_document_input_rejects_replaced_source(tmp_path,command):
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel('old source'))
    w.dispatch(command); w.handle_text('2' if command=='edit.goto' else 'needle')
    w.set_document(m.DocumentModel('needle\nnewer source'))
    before=(w.doc.cursor,w.doc.anchor,w.doc.generation)
    w.handle_key('enter','input.enter')
    assert (w.doc.cursor,w.doc.anchor,w.doc.generation)==before
    assert w.notice_error and 'document changed' in w.notice


@pytest.mark.parametrize('change',['replacement','close'])
def test_save_as_does_not_publish_a_replacement_or_closed_document(tmp_path,change):
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel('old source'))
    w.save(True); w.handle_text('copy.md')
    if change=='replacement': w.set_document(m.DocumentModel('new source'))
    else: w._drop_document_states([w.active_document_id])
    current=w.doc; before=(current.text,current.path,current.digest)
    w.handle_key('enter','input.enter')
    assert not (tmp_path/'copy.md').exists()
    assert (current.text,current.path,current.digest)==before and w.notice_error


def test_save_as_still_saves_its_original_inactive_document(tmp_path):
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel('source'))
    w.doc.insert('unsaved '); source=w._active_state()
    w.save(True); w.handle_text('copy.md')
    other=w._append_document(m.DocumentModel('other tab'))
    w.handle_key('enter','input.enter')
    assert w._active_state() is other and other.doc.text=='other tab'
    assert (tmp_path/'copy.md').read_text(encoding='utf-8')==source.doc.text
    assert source.doc.path==tmp_path/'copy.md' and not source.doc.dirty


@pytest.mark.parametrize('command,value',[
    ('file.open','note.md'),('file.open_github','note.md'),('file.mkdir','created'),
])
def test_root_change_save_completion_cannot_retarget_relative_input(tmp_path,command,value):
    source=tmp_path/'source.md'; source.write_text('source',encoding='utf-8')
    (tmp_path/'note.md').write_text('old workspace',encoding='utf-8')
    new_root=tmp_path/'next'; new_root.mkdir()
    (new_root/'note.md').write_text('new workspace',encoding='utf-8')
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel.loaded(w.files.load(source)))
    w.doc.insert('saved ')
    queue=ControlledDiskQueue(); w.io_worker=queue
    w.change_root(new_root)
    assert w.overlays[-1].title=='Unsaved changes'
    w.dispatch('overlay.action',{'row':0})
    w.dispatch(command); w.handle_text(value)
    queue.run_next(); w._poll_io()
    assert w.files.root==new_root and w.overlays
    w.handle_key('enter','input.enter')
    assert not queue.pending and not w._pending_opens
    assert not (new_root/'created').exists() and not (tmp_path/'created').exists()
    assert len(w.documents)==1 and w.doc.path is None
    assert w.notice_error and 'workspace changed' in w.notice
    assert source.read_text(encoding='utf-8')=='saved source'
