"""Vim prefixes belong to one uninterrupted editor input context."""
import pytest

import mdbm as m
from test_github_remote import make_workspace


@pytest.fixture
def vim_workspace(tmp_path):
    w=make_workspace(tmp_path)
    w.set_document(m.DocumentModel('first\nmiddle\nlast\nend'))
    w.set_layout('focus',m.Tile.EDIT); w.toggle_profile()
    w.doc.move_to(w.doc.line_start(1))
    return w


@pytest.mark.parametrize('interruption',[
    'movement','unknown','escape','arrow','enter','paste','dialog','document',
    'focus','profile','terminal','mouse',
])
def test_prefix_does_not_survive_unrelated_input(vim_workspace,interruption):
    w=vim_workspace; w.handle_text('g')
    if interruption=='movement': w.handle_text('j')
    elif interruption=='unknown': w.handle_text('z')
    elif interruption=='escape': w.handle_key('escape','input.escape')
    elif interruption=='arrow': w.handle_key('right','navigate.right')
    elif interruption=='enter': w.handle_key('enter','input.enter')
    elif interruption=='paste': w.handle_text('plain words',paste=True)
    elif interruption=='dialog': w.info('Example','text'); w.close_overlay()
    elif interruption=='document':
        state=w._make_document_state(m.DocumentModel('new\nsecond\nthird'))
        state.doc.move_to(4); w.documents.append(state); w.activate_document(state.id)
    elif interruption=='focus':
        w.set_layout('focus',m.Tile.VIEW); w.set_layout('focus',m.Tile.EDIT)
    elif interruption=='profile': w.toggle_profile(); w.toggle_profile()
    elif interruption=='terminal': w.terminal_focus(False); w.terminal_focus(True)
    elif interruption=='mouse': w.mouse('down',-10,-10)
    before=w.doc.cursor
    assert before>0
    w.handle_text('g')
    assert w.doc.cursor==before
    w.handle_text('g')
    assert w.doc.cursor==0


def test_visual_double_g_retains_selection(vim_workspace):
    w=vim_workspace; w.handle_text('v')
    anchor=w.doc.anchor
    assert anchor>0 and w.vim_mode=='visual'
    w.handle_text('g'); w.handle_text('g')
    assert w.doc.cursor==0 and w.doc.anchor==anchor
    assert w.doc.selection==(0,anchor) and w.vim_mode=='visual'


def test_rejected_readonly_input_cancels_prefix(vim_workspace):
    w=vim_workspace; w.doc.readonly=True; before=w.doc.cursor
    w.handle_text('g'); w.handle_text('x')
    assert w.notice_error
    w.handle_text('g')
    assert w.doc.cursor==before
    w.handle_text('g')
    assert w.doc.cursor==0 and not w.doc.dirty


def test_bracketed_paste_inserts_literal_vim_commands_as_single_undo(vim_workspace):
    w=vim_workspace; before=(w.doc.text,w.doc.cursor,w.doc.anchor)
    w.handle_text('g'); w.handle_text('gg\r\nixy\x1b',paste=True)
    assert w.doc.text==before[0][:before[1]]+'gg\nixy'+before[0][before[1]:]
    assert w.vim_mode=='normal'
    assert w.doc.undo() and (w.doc.text,w.doc.cursor,w.doc.anchor)==before
