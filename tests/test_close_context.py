"""A close prompt's Save and Discard choices own the document they reviewed."""
import pytest

import mdbm as m
from test_github_remote import make_workspace
from test_recovery_background_lifecycle import ControlledDiskQueue


def test_background_conflict_cannot_save_other_tab_then_close_unsaved_source(tmp_path):
    first=tmp_path/'first.md'; second=tmp_path/'second.md'
    first.write_text('first',encoding='utf-8'); second.write_text('second',encoding='utf-8')
    w=make_workspace(tmp_path)
    w.set_document(m.DocumentModel.loaded(w.files.load(first))); a=w._active_state()
    w.open_path(second); b=w._active_state()
    w.activate_document(a.id); w.doc.insert('changed ')
    queue=ControlledDiskQueue(); w.io_worker=queue
    w.save(); first.write_text('external first',encoding='utf-8')
    w.activate_document(b.id); w.doc.insert('UNSAVED '); wanted=b.doc.text
    w.close_document()
    assert w.overlays[-1].title=='Unsaved changes'

    queue.run_next(); w._poll_io()
    assert w._active_state() is a and w.overlays[-1].title=='File conflict'
    w.handle_key('escape','input.escape')
    w.dispatch('overlay.action',{'row':0})  # Save the document named in the close prompt.
    queue.run_next(); w._poll_io()
    if w.overlays and w.overlays[-1].title=='File conflict':
        # Before the fix, this was a second conflict for A; overwriting A then
        # ran close_B even though B's requested save had never happened.
        w.dispatch('overlay.action',{'row':0}); queue.run_next(); w._poll_io()

    assert second.read_text(encoding='utf-8')==wanted
    assert w._state_by_id(b.id) is None
    assert w._state_by_id(a.id) is a and a.doc.dirty
    assert first.read_text(encoding='utf-8')=='external first'


@pytest.mark.parametrize('change',['edit','replacement'])
def test_old_discard_choice_does_not_discard_new_source_revision(tmp_path,change):
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel('source'))
    w.doc.insert('first '); state=w._active_state(); w.close_document()
    assert w.overlays[-1].title=='Unsaved changes'
    if change=='edit': w.doc.insert('newer ')
    else:
        replacement=m.DocumentModel('recovered source'); replacement.insert('newer ')
        w.set_document(replacement)
    current=w.doc; text=current.text
    w.dispatch('overlay.action',{'row':1})
    assert w._state_by_id(state.id) is state and state.doc is current
    assert current.text==text and current.dirty
    assert w.overlays[-1].title=='Unsaved changes'
    w.dispatch('overlay.action',{'row':2})
    assert w._state_by_id(state.id) is state and not w.overlays
