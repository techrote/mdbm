"""Sparse replacements retain undo; true over-budget replacements say so."""
import pytest

import mdbm as m
from test_github_remote import make_workspace


def replacement_dialog(workspace,needle,value):
    workspace.dispatch('edit.replace'); workspace.handle_text(needle)
    workspace.handle_key('enter','input.enter'); workspace.handle_text(value)
    workspace.handle_key('enter','input.enter')
    assert workspace.overlays[-1].title=='Replace'
    return workspace.overlays[-1]


@pytest.mark.parametrize('edge',[0,65535,65536,65537,131073])
def test_common_edge_trimming_preserves_cursor_and_exact_history(edge):
    prefix='p'*edge; suffix='界'*edge
    original=prefix+'old'+suffix; replacement=prefix+'new'+suffix
    doc=m.DocumentModel(original); doc.move_to(edge+1,True)
    before=(doc.cursor,doc.anchor)
    doc.replace_range(0,len(original),replacement)
    assert doc.text==replacement and doc.cursor==len(replacement) and doc.anchor is None
    delta=doc.undo_stack[-1]
    assert (delta.start,delta.deleted,delta.inserted)==(edge,'old','new')
    assert doc.undo() and doc.text==original and (doc.cursor,doc.anchor)==before
    assert doc.redo() and doc.text==replacement and doc.cursor==len(replacement)


def test_sparse_replace_all_larger_than_default_snapshot_budget_stays_undoable():
    edge=2*1024*1024
    original='p'*edge+'needle'+'s'*edge
    doc=m.DocumentModel(original); doc.move_to(edge)
    assert (len(original)*2)*4>m.MAX_UNDO_BYTES
    assert doc.replace_all('needle','thread')==1
    assert len(doc.undo_stack)==1 and doc.undo_bytes<256
    assert doc.undo() and doc.text==original and doc.cursor==edge
    assert doc.redo() and doc.text[edge:edge+6]=='thread' and doc.cursor==0


def test_identical_whole_range_replacement_keeps_existing_redo():
    doc=m.DocumentModel('large prefix\nold\nlarge suffix')
    doc.insert('changed '); assert doc.undo()
    pending=tuple(doc.redo_stack); generation=doc.generation
    doc.replace_range(0,len(doc.text),doc.text,cursor=4,anchor=1)
    assert tuple(doc.redo_stack)==pending and doc.generation==generation
    assert (doc.cursor,doc.anchor)==(4,1)
    assert doc.redo() and doc.text.startswith('changed ')


def test_sparse_replace_dialog_uses_actual_delta_for_undo_message(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'MAX_UNDO_BYTES',512)
    w=make_workspace(tmp_path); original='p'*200+'needle'+'s'*200
    w.set_document(m.DocumentModel(original))
    overlay=replacement_dialog(w,'needle','thread')
    assert 'can be undone' in overlay.message and overlay.actions[1][0]=='Replace all'
    w.dispatch('overlay.action',{'row':1})
    assert w.doc.undo() and w.doc.text==original


@pytest.mark.parametrize('choice',[1,2])
def test_genuinely_large_delta_is_labelled_before_mutation(tmp_path,monkeypatch,choice):
    monkeypatch.setattr(m,'MAX_UNDO_BYTES',512)
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel('a'*100+' suffix'))
    w.doc.insert('Z'); before=w.doc.text; history=tuple(w.doc.undo_stack)
    overlay=replacement_dialog(w,'a','b')
    assert overlay.index==2 and overlay.actions[1][0]=='Replace all (no Undo)'
    assert 'cannot be undone' in overlay.message and 'clears existing undo history' in overlay.message
    assert w.doc.text==before and tuple(w.doc.undo_stack)==history
    w.dispatch('overlay.action',{'row':choice})
    if choice==1:
        assert w.doc.text=='Z'+'b'*100+' suffix' and not w.doc.undo()
    else:
        assert w.doc.text==before and tuple(w.doc.undo_stack)==history


def test_replace_next_remains_available_when_replace_all_exceeds_file_cap(tmp_path):
    w=make_workspace(tmp_path); w.files.max_bytes=6; w.set_document(m.DocumentModel('aaaa'))
    overlay=replacement_dialog(w,'a','xx')
    assert 'unavailable' in overlay.actions[1][0] and 'size budget' in overlay.message
    assert w.doc.text=='aaaa' and not w.doc.undo_stack
    w.dispatch('overlay.action',{'row':0})
    assert w.doc.text=='xxaaa' and w.doc.undo() and w.doc.text=='aaaa'
