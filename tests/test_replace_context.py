"""Replacement dialogs retain the document/revision their user reviewed."""
import pytest

import mdbm as m
from test_github_remote import make_workspace
from test_recovery_background_lifecycle import ControlledDiskQueue


def enter(w):
    w.handle_key('enter','input.enter')


def begin_replace(w,phase):
    w.dispatch('edit.replace'); w.handle_text('red')
    if phase=='needle': return
    enter(w); w.handle_text('blue')
    if phase=='replacement': return
    enter(w)


def finish_replace(w,choice=1):
    if w.overlays and w.overlays[-1].title=='Find text to replace': enter(w)
    if w.overlays and w.overlays[-1].title=='Replace with':
        # Existing input already contains blue except at the first-stage test.
        w.overlays[-1].editor.anchor=0
        w.overlays[-1].editor.cursor=len(w.overlays[-1].editor.text)
        w.handle_text('blue'); enter(w)
    if w.overlays and w.overlays[-1].title=='Replace':
        w.dispatch('overlay.action',{'row':choice})


@pytest.mark.parametrize('phase,choice',[
    ('needle',1),('replacement',1),('confirmation',0),('confirmation',1),
])
def test_background_save_conflict_cannot_redirect_replace(tmp_path,phase,choice):
    first=tmp_path/'first.md'; second=tmp_path/'second.md'
    first.write_text('red first',encoding='utf-8'); second.write_text('red second',encoding='utf-8')
    w=make_workspace(tmp_path)
    w.set_document(m.DocumentModel.loaded(w.files.load(first))); a=w._active_state()
    w.open_path(second); b=w._active_state()
    w.activate_document(a.id); w.doc.move_to(len(w.doc.text)); w.doc.insert(' dirty')
    queue=ControlledDiskQueue(); w.io_worker=queue
    w.save(); first.write_text('external red first',encoding='utf-8')
    w.activate_document(b.id); begin_replace(w,phase)
    before=(a.doc.text,b.doc.text)

    queue.run_next(); w._poll_io()
    assert w._active_state() is a and w.overlays[-1].title=='File conflict'
    w.handle_key('escape','input.escape')
    finish_replace(w,choice)

    assert (a.doc.text,b.doc.text)==before
    assert w.notice_error and 'start Replace again' in w.notice
    assert first.read_text(encoding='utf-8')=='external red first'


@pytest.mark.parametrize('change',['edit','replacement','close'])
def test_replace_confirmation_rejects_changed_source(tmp_path,change):
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel('red source'))
    begin_replace(w,'confirmation')
    if change=='edit': w.doc.insert('new ')
    elif change=='replacement': w.set_document(m.DocumentModel('red replacement'))
    else: w._drop_document_states([w.active_document_id])
    before=w.doc.text; generation=w.doc.generation
    finish_replace(w)
    assert w.doc.text==before and w.doc.generation==generation
    assert w.notice_error and 'start Replace again' in w.notice


@pytest.mark.parametrize('choice,expected',[(0,'blue red'),(1,'blue blue')])
def test_replace_dialog_normal_path_is_literal_and_undoable(tmp_path,choice,expected):
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel('red red'))
    before=(w.doc.text,w.doc.cursor,w.doc.anchor)
    begin_replace(w,'confirmation'); finish_replace(w,choice)
    assert w.doc.text==expected and len(w.doc.undo_stack)==1
    assert w.doc.undo() and w.doc.text==before[0]
    assert w.doc.redo() and w.doc.text==expected


def test_replace_dialog_cancels_without_mutation(tmp_path):
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel('red red'))
    begin_replace(w,'confirmation'); finish_replace(w,2)
    assert w.doc.text=='red red' and not w.doc.undo_stack and not w.doc.dirty
