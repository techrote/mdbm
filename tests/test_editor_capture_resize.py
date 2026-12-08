"""Viewport changes and interrupted pointer gestures retain the right editor."""
import pytest

import mdbm as m


def editor_xy(w, row, column):
    rect=w.geometry.contents[m.Tile.EDIT]
    gutter=min(len(str(w.doc.line_count))+2,max(0,rect.w//3))
    memory=w.memories[m.Tile.EDIT]
    return rect.x+gutter+column-memory.scroll_x,rect.y+row-memory.scroll


def long_source():
    return '\n'.join(f'row {row:03} '+('A界e\u0301\t'*30) for row in range(100))


def prime_caret(w, row=70):
    w.doc.move_to(w.doc.line_start(row-2)+4)
    w.doc.move_to(w.doc.line_start(row)+80,True)
    w.frame(120,40); w.ensure_caret_visible(sync_preview=False); w.frame(120,40)
    assert w.show_cursor


def begin_beta_drag(w):
    w.set_document(m.DocumentModel('alpha beta gamma\nlast'))
    w.doc.move_to(1); w.frame(120,40)
    x,y=editor_xy(w,0,6)
    w.mouse('down',x,y); w.mouse('move',x+4,y)
    assert w.capture and w.doc.selected_text()=='beta'
    return x+4,y


def test_visible_caret_selection_and_pointer_mapping_survive_rapid_resize(workspace):
    w=workspace; w.set_document(m.DocumentModel(long_source())); prime_caret(w)
    source=w.doc.text; selection=w.doc.selection; cursor=w.doc.cursor
    w.parse_sync(w.preview_width); w.memories[m.Tile.VIEW].scroll=5
    for size in ((40,12),(80,24),(20,8),(50,13),(120,40),(30,10)):
        canvas=w.frame(*size)
        assert w.show_cursor and canvas.bounds.contains(w.screen_cursor.x,w.screen_cursor.y)
        assert w.editor_position(w.screen_cursor.x,w.screen_cursor.y)==cursor
        assert w.hit_test(w.screen_cursor.x,w.screen_cursor.y).command=='edit.point'
        assert (w.doc.text,w.doc.selection,w.doc.cursor)==(source,selection,cursor)
        assert w.memories[m.Tile.VIEW].scroll==5


def test_ascii_and_tab_geometry_changes_keep_the_visible_source_caret(workspace):
    w=workspace; w.set_document(m.DocumentModel(long_source())); prime_caret(w)
    original=(w.doc.cursor,w.doc.anchor,w.doc.text)
    for ascii_only,tabs in ((True,4),(False,8),(False,1),(False,4)):
        w.config.data['accessibility']['ascii_only']=ascii_only
        w.config.data['input']['tab_size']=tabs
        w.frame(120,40)
        assert w.show_cursor and (w.doc.cursor,w.doc.anchor,w.doc.text)==original
        assert w.editor_position(w.screen_cursor.x,w.screen_cursor.y)==w.doc.cursor


def test_manual_scroll_away_survives_resize_and_focus_return_reveals_caret(workspace):
    w=workspace; w.set_document(m.DocumentModel(long_source())); prime_caret(w)
    original=(w.doc.cursor,w.doc.anchor,w.doc.text)
    rect=w.geometry.contents[m.Tile.EDIT]
    for _ in range(30): w.mouse('scroll_up',rect.x+5,rect.y)
    w.frame(120,40)
    assert w.memories[m.Tile.EDIT].scroll==0 and not w.show_cursor
    w.frame(40,12)
    assert w.memories[m.Tile.EDIT].scroll==0 and not w.show_cursor
    w.dispatch('tile.view'); w.frame(40,12)
    w.dispatch('tile.edit'); w.frame(40,12)
    assert w.show_cursor and (w.doc.cursor,w.doc.anchor,w.doc.text)==original


def test_each_tab_remembers_the_geometry_that_last_contained_its_caret(workspace):
    w=workspace; w.set_document(m.DocumentModel(long_source())); prime_caret(w,70)
    first=w._active_state(); first_position=(first.doc.cursor,first.doc.anchor)
    second=w._append_document(m.DocumentModel(long_source()))
    prime_caret(w,35); second_position=(second.doc.cursor,second.doc.anchor)
    w.frame(40,12); assert w.show_cursor
    second_scroll=(w.memories[m.Tile.EDIT].scroll,w.memories[m.Tile.EDIT].scroll_x)
    w.activate_document(first.id); w.frame(40,12)
    assert w.show_cursor and (w.doc.cursor,w.doc.anchor)==first_position
    assert w.editor_position(w.screen_cursor.x,w.screen_cursor.y)==first.doc.cursor
    w.activate_document(second.id); w.frame(40,12)
    assert w.show_cursor and (w.doc.cursor,w.doc.anchor)==second_position
    assert (w.memories[m.Tile.EDIT].scroll,w.memories[m.Tile.EDIT].scroll_x)==second_scroll
    assert 'editor_viewport' not in str(w.session_data())


@pytest.mark.parametrize('size',[(120,40),(40,12)])
def test_preview_source_reveal_keeps_requested_row_and_selection_elsewhere(workspace,size):
    w=workspace
    w.set_document(m.DocumentModel('\n\n'.join(f'Paragraph {row:03}' for row in range(100))))
    w.doc.move_to(0); w.doc.move_to(4,True); original=w.doc.selection
    w.frame(*size); w.set_layout('focus',m.Tile.VIEW); w.frame(*size)
    w.parse_sync(w.preview_width)
    source_row=140; preview_row=w.preview.source_to_row(source_row)
    w.memories[m.Tile.VIEW].scroll=preview_row; w.frame(*size)
    hit=next(hit for hit in w.hits if hit.command=='view.point' and hit.payload['row']==preview_row)
    w.mouse('down',hit.rect.x,hit.rect.y); w.mouse('up',hit.rect.x,hit.rect.y)
    w.frame(*size)
    rect=w.geometry.contents[m.Tile.EDIT]; scroll=w.memories[m.Tile.EDIT].scroll
    assert w.layout.focus==m.Tile.EDIT and w.doc.selection==original
    assert scroll<=source_row<scroll+rect.h
    assert not w.show_cursor  # The preserved selection intentionally stays elsewhere.


@pytest.mark.parametrize('action',['text','paste','delete','cut','copy','left','palette'])
def test_new_input_finishes_the_visible_selection_and_late_release_is_harmless(workspace,action):
    w=workspace; x,y=begin_beta_drag(w)
    if action in ('text','paste'): w.handle_text('X',paste=action=='paste')
    else:
        key,command={'delete':('delete','edit.delete'),'cut':('c-x','edit.cut'),
                     'copy':('c-c','edit.copy'),'left':('left','navigate.left'),
                     'palette':('c-p','command.palette')}[action]
        w.handle_key(key,command)
    assert w.capture is None
    before=(w.doc.text,w.doc.cursor,w.doc.anchor)
    w.mouse('move',x+5,y); w.mouse('up',x+5,y)
    assert (w.doc.text,w.doc.cursor,w.doc.anchor)==before
    if action in ('text','paste'):
        assert w.doc.text=='alpha X gamma\nlast' and w.doc.anchor is None
        w.handle_text('Z'); assert w.doc.text=='alpha XZ gamma\nlast'
    elif action in ('delete','cut'):
        assert w.doc.text=='alpha  gamma\nlast'
        if action=='cut': assert w.clipboard=='beta'
    elif action=='copy': assert w.clipboard=='beta' and w.doc.selected_text()=='beta'
    elif action=='left': assert w.doc.cursor==6 and w.doc.anchor is None
    else:
        assert w.overlays[-1].kind=='palette' and w.doc.selected_text()=='beta'
        w.escape(); assert w.doc.selected_text()=='beta'


@pytest.mark.parametrize('route',['pointer','keyboard'])
def test_user_tab_activation_finishes_old_selection_without_touching_new_buffer(workspace,route):
    w=workspace; x,y=begin_beta_drag(w); first=w._active_state()
    second=w._append_document(m.DocumentModel('tiny'),activate=False)
    second.doc.move_to(2); w.frame(120,40)
    if route=='pointer':
        hit=next(hit for hit in w.hits if hit.command=='document.activate' and hit.payload==second.id)
        w.mouse('down',hit.rect.x,hit.rect.y,'right')
        w.mouse('up',hit.rect.x,hit.rect.y,'right')
    else: w.handle_key('c-pagedown','document.next')
    assert w.doc is second.doc and w.capture is None
    w.mouse('move',x,y); w.mouse('up',x,y)
    assert (second.doc.text,second.doc.cursor,second.doc.anchor)==('tiny',2,None)
    assert first.doc.selected_text()=='beta'


@pytest.mark.parametrize('replacement',['tab','model','focus','dialog','blur'])
def test_external_context_change_rolls_back_capture_before_replacement(workspace,replacement):
    w=workspace; x,y=begin_beta_drag(w); original=w.doc
    if replacement=='tab':
        second=w._append_document(m.DocumentModel('tiny'),activate=False)
        second.doc.move_to(2); w.activate_document(second.id)
    elif replacement=='model': w.set_document(m.DocumentModel('tiny'))
    elif replacement=='focus': w.set_layout('focus',m.Tile.VIEW)
    elif replacement=='dialog': w.confirm('Continue?','Message',[('Continue',None),('Cancel',None)])
    else: w.terminal_focus(False)
    assert w.capture is None and (original.cursor,original.anchor)==(1,None)
    before=(w.doc.text,w.doc.cursor,w.doc.anchor)
    w.mouse('move',x+8,y); w.mouse('up',x+8,y)
    assert (w.doc.text,w.doc.cursor,w.doc.anchor)==before


def test_right_context_click_preserves_the_visible_drag_selection(workspace):
    w=workspace; x,y=begin_beta_drag(w)
    w.mouse('down',x-2,y,'right'); w.mouse('up',x-2,y,'right')
    assert w.capture is None and w.doc.selected_text()=='beta'
    w.frame(120,40)
    overlay=w.overlays[-1]
    index=next(i for i,item in enumerate(overlay.items) if item.command=='edit.copy')
    hit=next(hit for hit in w.hits if hit.command=='overlay.row' and hit.payload['row']==index)
    w.mouse('down',hit.rect.x,hit.rect.y); w.mouse('up',hit.rect.x,hit.rect.y)
    assert w.clipboard=='beta' and w.doc.text=='alpha beta gamma\nlast'


def test_escape_restores_original_caret_visibility_after_drag_autoscroll_and_resize(workspace):
    w=workspace; w.set_document(m.DocumentModel(long_source())); prime_caret(w,40)
    before=(w.doc.cursor,w.doc.anchor,w.doc.text)
    x,y=w.screen_cursor.x,w.screen_cursor.y
    rect=w.geometry.contents[m.Tile.EDIT]
    w.mouse('down',x,y); w.mouse('move',x,rect.bottom+5)
    for _ in range(20): w.tick_once()
    w.frame(40,12); assert w.capture
    w.escape(); w.frame(40,12)
    assert w.capture is None and w.show_cursor
    assert (w.doc.cursor,w.doc.anchor,w.doc.text)==before


def test_typing_during_divider_capture_rolls_back_layout_before_editing(workspace):
    w=workspace; rect=w.geometry.dividers['left_ratio']; original=w.layout
    before=w.doc.text
    w.mouse('down',rect.x,rect.y,'right'); w.mouse('move',rect.x+10,rect.y,'right')
    assert w.capture and w.layout!=original
    w.handle_text('Z'); w.mouse('up',rect.x+10,rect.y,'right')
    assert w.capture is None and w.layout==original and w.resize_commits==0
    assert w.doc.text=='Z'+before
