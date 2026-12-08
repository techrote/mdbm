"""Opaque dialogs and refreshed modal rows never invoke a hidden action."""
import pytest

import mdbm as m


def covered_control(w, *, interior=True):
    top=w.overlays[-1]; layer=200+(len(w.overlays)-1)*10
    area=top.rect.inset(1) if interior else top.rect
    for hit in w.hits:
        if hit.z>=layer or hit.command not in ('overlay.row','overlay.action'): continue
        overlap=hit.rect.intersect(area)
        for y in range(overlap.y,overlap.bottom):
            for x in range(overlap.x,overlap.right):
                if not any(h.z>=layer and h.rect.contains(x,y) for h in w.hits): return x,y
    raise AssertionError('Fixture has no lower control covered by an opaque non-control cell')


def click(w,x,y):
    w.mouse('down',x,y); w.mouse('up',x,y)


def test_message_over_lower_confirmation_cannot_activate_top_action(workspace):
    w=workspace; called=[]
    w.confirm('Earlier question','Earlier message.',[(name,lambda name=name:called.append(name))
              for name in ('Save','Discard','Cancel')])
    w.confirm('New question','Detailed information. '*50,
              [('Overwrite',lambda:called.append('UNINTENDED OVERWRITE')),('Cancel',None)],default=1)
    w.frame(120,40); before=tuple(o.tag for o in w.overlays); x,y=covered_control(w)
    assert w.pointer_target(x,y)==(None,True)
    click(w,x,y)
    assert not called and tuple(o.tag for o in w.overlays)==before


@pytest.mark.parametrize('size',[(120,40),(40,24)])
def test_actual_file_conflict_requires_visible_top_overwrite_button(workspace,size):
    w=workspace
    path=w.files.root/'long-source-filename-for-conflict-diagnostics.md'
    path.write_bytes(b'Original saved source\n')
    w.set_document(m.DocumentModel.loaded(w.files.load(path)))
    w.doc.insert('Unsaved edits. '); intended=w.doc.text.encode('utf-8')
    external=b'Newer external source must survive a message click.\n'
    path.write_bytes(external)
    w.confirm('Earlier operation','An earlier question.',
              [('Save',None),('Discard',None),('Cancel',None)],default=2)
    w.perform_save(path,w.doc.fingerprint)
    top=w.overlays[-1]
    assert top.title=='File conflict' and len(w.overlays)==2
    canvas=w.frame(*size); x,y=covered_control(w)
    before=(w.doc.cursor,w.doc.anchor,w.layout,tuple(o.tag for o in w.overlays))
    click(w,x,y)
    assert path.read_bytes()==external and w.doc.dirty
    assert (w.doc.cursor,w.doc.anchor,w.layout,tuple(o.tag for o in w.overlays))==before
    overwrite=next(hit for hit in w.hits if hit.command=='overlay.action'
                   and hit.payload=={'row':0,'tag':top.tag})
    assert 'Overwrite' in canvas.plain().splitlines()[overwrite.rect.y]
    click(w,overwrite.rect.x+2,overwrite.rect.y)
    assert path.read_bytes()==intended and not w.doc.dirty
    assert top not in w.overlays and len(w.overlays)==1


def test_replaced_picker_rows_require_a_new_paint_before_pointer_activation(workspace):
    w=workspace; called=[]
    w.registry.add('test.old','Old target',lambda p:called.append('old'))
    w.registry.add('test.new','New target',lambda p:called.append('new'))
    overlay=m.Overlay('picker','Results',items=[m.MenuItem('Old visible row','test.old')])
    w.push_overlay(overlay); w.frame(80,24)
    hit=next(hit for hit in w.hits if hit.command=='overlay.row')
    overlay.items=[m.MenuItem('New replacement row','test.new')]
    click(w,hit.rect.x,hit.rect.y)
    assert not called and w.overlays==[overlay]
    w.frame(80,24); hit=next(hit for hit in w.hits if hit.command=='overlay.row')
    click(w,hit.rect.x,hit.rect.y)
    assert called==['new'] and not w.overlays


@pytest.mark.parametrize('control',['overlay.cancel','overlay.accept','overlay.field'])
def test_old_dialog_hit_cannot_dismiss_or_edit_replacement_before_first_frame(workspace,control):
    w=workspace; called=[]
    w.request_text('Old dialog','OLD',lambda value:called.append(value)); w.frame(80,24)
    hit=next(hit for hit in w.hits if hit.command==control)
    w.close_overlay(); w.request_text('New dialog','NEW',lambda value:called.append(value))
    current=w.overlays[-1]; before=(current.editor.cursor,current.editor.anchor,current.editor.text)
    click(w,hit.rect.x,hit.rect.y)
    assert not called and w.overlays==[current]
    assert (current.editor.cursor,current.editor.anchor,current.editor.text)==before


def test_old_confirmation_tag_cannot_choose_new_top_confirmation(workspace):
    w=workspace; called=[]
    w.confirm('Old','Old',[('Old action',lambda:called.append('old'))]); old=w.overlays[-1]
    w.confirm('New','New',[('New action',lambda:called.append('new'))]); new=w.overlays[-1]
    w.dispatch('overlay.action',{'row':0,'tag':old.tag})
    assert not called and w.overlays[-1] is new


@pytest.mark.parametrize('command',['edit.point','view.point'])
@pytest.mark.parametrize('event',['down','scroll_down'])
def test_new_unpainted_dialog_consumes_old_workspace_pointer_input(workspace,command,event):
    w=workspace; hit=next(hit for hit in w.hits if hit.command==command)
    w.confirm('New dialog','A new question.',[('Accept',None),('Cancel',None)],default=1)
    overlay=w.overlays[-1]
    before=(w.doc.text,w.doc.cursor,w.doc.anchor,w.layout,overlay.index,
            tuple((tile,memory.scroll) for tile,memory in w.memories.items()))
    assert w.pointer_target(hit.rect.x,hit.rect.y)==(None,True)
    w.mouse(event,hit.rect.x,hit.rect.y); w.mouse('up',hit.rect.x,hit.rect.y)
    assert w.overlays==[overlay] and not overlay.painted and w.capture is None
    assert (w.doc.text,w.doc.cursor,w.doc.anchor,w.layout,overlay.index,
            tuple((tile,memory.scroll) for tile,memory in w.memories.items()))==before
    w.frame(120,40)
    assert overlay.painted
    click(w,0,39)  # An actual outside click after display dismisses exactly this layer.
    assert not w.overlays and w.capture is None


def test_menu_border_masks_parent_rows(workspace):
    w=workspace; w.open_menu('Tile',anchor=(3,2)); w.frame(40,12)
    parent=w.overlays[-1]; w.open_submenu(parent,0); w.frame(40,12)
    before=(w.layout,tuple(o.tag for o in w.overlays)); x,y=covered_control(w,interior=False)
    click(w,x,y)
    assert (w.layout,tuple(o.tag for o in w.overlays))==before


def test_visible_parent_menu_close_owns_its_open_submenu_stack(workspace):
    w=workspace; w.open_menu('Tile',anchor=(3,2)); w.frame(120,40)
    parent=w.overlays[-1]; w.open_submenu(parent,0); w.frame(120,40)
    close=next(hit for hit in w.hits if hit.command=='overlay.cancel' and hit.payload=={'tag':parent.tag})
    assert w.hit_test(close.rect.x,close.rect.y) is close
    click(w,close.rect.x,close.rect.y)
    assert not w.overlays


def test_wheel_over_opaque_message_scrolls_only_the_top_dialog(workspace):
    w=workspace
    w.confirm('Earlier','Earlier',[('Save',None),('Discard',None),('Cancel',None)])
    w.info('Top help','Help line\n'*100); w.frame(120,40)
    top=w.overlays[-1]; x,y=covered_control(w)
    memories={tile:memory.scroll for tile,memory in w.memories.items()}
    w.mouse('scroll_down',x,y); w.frame(120,40)
    assert top.scroll==3
    assert {tile:memory.scroll for tile,memory in w.memories.items()}==memories


def test_menu_title_hover_cannot_open_a_hidden_scrolled_row(workspace):
    w=workspace
    child=(m.MenuItem('Item','help.about'),)
    overlay=m.Overlay('menu','Menu',items=[m.MenuItem(str(index),children=child) for index in range(10)],
                      index=5,scroll=5,anchor=(3,1))
    w.push_overlay(overlay); w.frame(32,6)
    w.mouse('move',overlay.rect.x+1,overlay.rect.y)
    assert w.hover_due is None
