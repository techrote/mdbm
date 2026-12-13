"""Delayed menu work belongs to the painted row and submenu chain that armed it."""
import pytest

import mdbm as m


def open_parent(w):
    w.open_menu('Tile',anchor=(3,2)); w.frame(120,40)
    return w.overlays[-1]


def hover_row(w,overlay,index):
    hit=next(hit for hit in w.hits if hit.command=='overlay.row'
             and hit.payload=={'row':index,'tag':overlay.tag})
    w.mouse('move',hit.rect.x+2,hit.rect.y)


@pytest.mark.parametrize('change',['dialog','rows','keyboard','text','wheel','resize'])
def test_delayed_submenu_open_cannot_override_newer_intent(workspace,change):
    w=workspace; parent=open_parent(w); hover_row(w,parent,0)
    assert w.hover_due; deadline=w.hover_due[2]
    if change=='dialog': w.confirm('New question','Keep this choice.',[('Accept',None),('Cancel',None)])
    elif change=='rows': parent.items=[m.MenuItem('Replacement submenu',children=(m.MenuItem('Different','help.about'),))]
    elif change=='keyboard': w.handle_key('down','navigate.down')
    elif change=='text': w.handle_text('z')
    elif change=='wheel': w.mouse('scroll_down',parent.rect.x+2,parent.list_y)
    else: w.frame(40,12)
    before=tuple(o.tag for o in w.overlays); source=w.doc.text
    w.tick_once(deadline+.01)
    assert tuple(o.tag for o in w.overlays)==before and w.doc.text==source


def test_stable_redraw_does_not_starve_hover_open(workspace):
    w=workspace; parent=open_parent(w); parent.index=2; hover_row(w,parent,0)
    deadline=w.hover_due[2]
    for _ in range(4): w.frame(120,40)
    w.tick_once(deadline+.01)
    assert len(w.overlays)==2 and w.overlays[-1].title=='Focus tile' and parent.index==2


def test_actual_new_file_conflict_survives_previously_armed_hover_timer(workspace):
    w=workspace; path=w.files.root/'conflict.md'; path.write_text('Saved source',encoding='utf-8')
    w.set_document(m.DocumentModel.loaded(w.files.load(path))); w.doc.insert('Unsaved ')
    external=b'Externally updated source'; path.write_bytes(external)
    parent=open_parent(w); hover_row(w,parent,0); deadline=w.hover_due[2]
    w.perform_save(path,w.doc.fingerprint); conflict=w.overlays[-1]
    assert conflict.title=='File conflict' and conflict is not parent
    w.tick_once(deadline+.01)
    assert w.overlays[-1] is conflict and conflict.index==2
    assert path.read_bytes()==external and w.doc.dirty


@pytest.mark.parametrize('change',['child_row','child_border','dialog','keyboard','new_child','rows','resize'])
def test_delayed_submenu_close_cannot_remove_newer_or_entered_context(workspace,change):
    w=workspace; parent=open_parent(w); w.open_submenu(parent,0); w.frame(120,40)
    child=w.overlays[-1]; hover_row(w,parent,1)
    assert w.hover_close_due; deadline=w.hover_close_due[1]
    if change=='child_row': hover_row(w,child,0)
    elif change=='child_border': w.mouse('move',child.rect.x,child.rect.y+2)
    elif change=='dialog': w.confirm('New question','Keep this dialog.',[('Accept',None),('Cancel',None)])
    elif change=='keyboard': w.handle_key('down','navigate.down')
    elif change=='new_child': w.open_submenu(parent,8)
    elif change=='rows': parent.items=list(parent.items)
    else: w.frame(40,12)
    before=tuple(o.tag for o in w.overlays)
    w.tick_once(deadline+.01)
    assert tuple(o.tag for o in w.overlays)==before


def test_unchanged_parent_hover_closes_only_its_submenus(workspace):
    w=workspace; parent=open_parent(w); w.open_submenu(parent,0); w.frame(120,40)
    hover_row(w,parent,1); deadline=w.hover_close_due[1]
    w.frame(120,40); w.tick_once(deadline+.01)
    assert w.overlays==[parent]
