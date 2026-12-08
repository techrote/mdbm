"""Modal controls and cursor geometry survive very small terminal resizes."""
import pytest

import mdbm as m


def prepare_overlay(w, kind):
    if kind=='input': w.request_text('Find text','needle',lambda value:None)
    elif kind=='palette': w.open_palette()
    elif kind=='picker': w.choose_document()
    elif kind=='menu': w.open_menu('File')
    elif kind=='theme': w.choose_theme()
    elif kind=='confirm':
        w.confirm('Unsaved changes','Keep your edits?',
                  [('Save',None),('Discard',None),('Cancel',None)],default=2)
    else: w.info('Help','Instructions\n'*10)


@pytest.mark.parametrize('kind',['input','palette','picker','menu','theme','confirm','info'])
def test_modal_resize_chain_keeps_rectangles_fields_and_cursors_in_bounds(workspace,kind):
    w=workspace; source=w.doc.text; selection=w.doc.selection
    prepare_overlay(w,kind); overlay=w.overlays[-1]
    field=overlay.editor.text if overlay.editor else None
    for width,height in ((80,24),(32,6),(20,5),(12,4),(8,3),(8,2),(8,1),(2,4),(1,1),(120,40)):
        canvas=w.frame(width,height)
        assert overlay.rect==overlay.rect.intersect(canvas.bounds)
        assert all(hit.rect==hit.rect.intersect(canvas.bounds) for hit in w.hits)
        assert not w.registry.parity_errors(w.hits)
        for hit in w.hits:
            if hit.command=='overlay.field':
                assert hit.rect==hit.rect.intersect(overlay.rect)
                assert overlay.field_rect==hit.rect
        if w.show_cursor:
            assert canvas.bounds.contains(w.screen_cursor.x,w.screen_cursor.y)
            assert overlay.field_rect is not None and overlay.field_rect.contains(w.screen_cursor.x,w.screen_cursor.y)
        assert w.doc.text==source and w.doc.selection==selection
        assert overlay.editor is None or overlay.editor.text==field
    w.escape()
    assert not w.overlays and w.doc.text==source and w.doc.selection==selection


@pytest.mark.parametrize('size',[(32,6),(20,5),(12,4),(8,3),(8,2),(2,4)])
def test_confirmation_keeps_keyboard_selected_action_visible(workspace,size):
    w=workspace; prepare_overlay(w,'confirm'); overlay=w.overlays[-1]
    for key in (None,'up','down','tab','s-tab','left','right'):
        if key: w.handle_key(key,'input.'+key)
        canvas=w.frame(*size)
        selected=[hit for hit in w.hits if hit.command=='overlay.action' and hit.payload['row']==overlay.index]
        assert len(selected)==1
        hit=selected[0]
        assert canvas.get(hit.rect.x,hit.rect.y).ink==m.HOST_SELECTED
        assert canvas.get(hit.rect.x,hit.rect.y).glyph==('>' if hit.rect.w>=3 else overlay.actions[overlay.index][0][0])


@pytest.mark.parametrize('size',[(32,6),(12,4),(8,2)])
def test_confirmation_pointer_and_vertical_keys_activate_same_visible_choice(workspace,size):
    w=workspace; called=[]; source=w.doc.text

    def open_choices():
        w.confirm('Choose','Message',[(label,lambda index=index:called.append(index))
                  for index,label in enumerate(('Save','Discard','Cancel'))],default=2)

    open_choices(); w.frame(*size)
    w.handle_key('up','input.up'); w.frame(*size)
    hit=next(hit for hit in w.hits if hit.command=='overlay.action' and hit.payload['row']==1)
    w.mouse('down',hit.rect.x,hit.rect.y); w.mouse('up',hit.rect.x,hit.rect.y)
    assert called==[1] and not w.overlays
    open_choices(); w.frame(*size)
    w.handle_key('up','input.up'); w.frame(*size)
    w.handle_key('enter','input.enter')
    assert called==[1,1] and not w.overlays and w.doc.text==source


def test_short_menu_wheel_reveals_rows_and_stops_at_ends(workspace):
    w=workspace; w.open_menu('File'); w.frame(32,6); overlay=w.overlays[-1]
    before={hit.payload['row'] for hit in w.hits if hit.command=='overlay.row'}
    w.mouse('scroll_down',overlay.rect.x+2,overlay.rect.y+2); w.frame(32,6)
    after={hit.payload['row'] for hit in w.hits if hit.command=='overlay.row'}
    assert overlay.scroll>0 and max(after)>max(before)
    assert overlay.scroll<=overlay.index<overlay.scroll+overlay.list_height
    for _ in range(10): w.mouse('scroll_down',overlay.rect.x+2,overlay.rect.y+2)
    w.frame(32,6)
    assert overlay.index==len(overlay.items)-1
    assert any(hit.command=='overlay.row' and hit.payload['row']==overlay.index for hit in w.hits)
    for _ in range(10): w.mouse('scroll_up',overlay.rect.x+2,overlay.rect.y+2)
    w.frame(32,6)
    assert overlay.index==overlay.scroll==0


def test_wheel_theme_selection_previews_and_escape_restores(workspace):
    w=workspace; prior=w.theme.id; w.choose_theme(); w.frame(32,6)
    overlay=w.overlays[-1]; previous=overlay.index
    direction='scroll_down' if previous+3<len(overlay.items) else 'scroll_up'
    w.mouse(direction,overlay.rect.x+2,overlay.rect.y+2); w.frame(32,6)
    assert overlay.index!=previous and w.theme.id==overlay.items[overlay.index].payload
    w.escape(); assert w.theme.id==prior


@pytest.mark.parametrize('initial',['abcdef','A界e\u0301Z','A\tB'])
def test_tiny_field_pointer_uses_the_actual_painted_origin(workspace,initial):
    w=workspace; w.request_text('Find',initial,lambda value:None); w.frame(2,3)
    overlay=w.overlays[-1]
    hit=next(hit for hit in w.hits if hit.command=='overlay.field')
    expected=m.cell_to_offset(initial,overlay.field_scroll,w.config.ascii)
    w.mouse('down',hit.rect.x,hit.rect.y); w.mouse('up',hit.rect.x,hit.rect.y)
    assert overlay.editor.cursor==expected


def test_field_clipping_defends_cursor_indexing_independently(workspace):
    w=workspace; w.request_text('Find','text',lambda value:None)
    overlay=w.overlays[-1]; w.show_cursor=False
    w.paint_field(m.Canvas(8,2),overlay,m.Rect(1,2,6,1),200)
    assert overlay.field_rect is None and not w.show_cursor


def test_expanding_a_field_reveals_the_complete_prefix_that_fits(workspace):
    w=workspace; w.request_text('Find','NEEDLE',lambda value:None)
    w.frame(8,2); overlay=w.overlays[-1]
    assert overlay.field_scroll>0
    canvas=w.frame(40,12)
    assert overlay.field_scroll==0 and 'NEEDLE' in canvas.plain()
    assert overlay.editor.text=='NEEDLE'


def test_nested_menu_rectangles_fit_after_short_resize(workspace):
    w=workspace; w.open_menu('Tile',anchor=(110,35)); w.frame(120,40)
    parent=w.overlays[-1]; w.open_submenu(parent,0)
    for size in ((40,12),(20,5),(8,2),(120,40)):
        canvas=w.frame(*size)
        assert len(w.overlays)==2
        assert all(overlay.rect==overlay.rect.intersect(canvas.bounds) for overlay in w.overlays)
        assert all(hit.rect==hit.rect.intersect(canvas.bounds) for hit in w.hits)
    w.escape(); assert len(w.overlays)==1
    w.escape(); assert not w.overlays


def test_submenu_reanchors_after_growth_and_reveals_parent_close(workspace):
    w=workspace; w.open_menu('Tile',anchor=(3,2)); w.frame(40,12)
    parent=w.overlays[-1]; w.open_submenu(parent,0); child=w.overlays[-1]
    w.frame(40,12); w.frame(120,40)
    assert child.parent==(parent.tag,0)
    assert child.rect.x==parent.rect.right-1
    close=next(hit for hit in w.hits if hit.command=='overlay.cancel' and hit.payload=={'tag':parent.tag})
    assert w.hit_test(close.rect.x,close.rect.y) is close
    w.mouse('down',close.rect.x,close.rect.y); w.mouse('up',close.rect.x,close.rect.y)
    assert not w.overlays


def test_submenu_tracks_its_parent_row_when_a_taller_menu_unscrolls(workspace):
    w=workspace; child_items=(m.MenuItem('Item','help.about'),)
    parent=m.Overlay('menu','Long menu',items=[m.MenuItem(f'Choice {index:02}',children=child_items)
                      for index in range(20)],index=10,scroll=10,anchor=(3,1))
    w.push_overlay(parent); w.frame(32,6); w.open_submenu(parent,10); child=w.overlays[-1]
    w.frame(32,6); old_y=child.anchor[1]
    w.frame(120,40)
    assert parent.scroll==0 and child.anchor[1]!=old_y
    assert child.anchor==(parent.rect.right-1,parent.list_y+10)
    assert child.rect.y==parent.list_y+10


def test_nested_submenu_chain_retains_current_parent_geometry_through_resize(workspace):
    w=workspace
    leaf=m.MenuItem('Leaf','help.about')
    root=m.Overlay('menu','Root',items=[m.MenuItem('Child',children=(m.MenuItem('Grandchild',children=(leaf,)),))],anchor=(110,35))
    w.push_overlay(root); w.frame(120,40); w.open_submenu(root,0); w.frame(120,40)
    child=w.overlays[-1]; w.open_submenu(child,0); grandchild=w.overlays[-1]
    for size in ((40,12),(20,5),(8,2),(120,40),(200,50)):
        canvas=w.frame(*size)
        assert len(w.overlays)==3
        for parent,submenu in ((root,child),(child,grandchild)):
            assert submenu.anchor==(parent.rect.right-1,parent.list_y-parent.scroll)
            assert submenu.rect==submenu.rect.intersect(canvas.bounds)
        assert not w.registry.parity_errors(w.hits)
