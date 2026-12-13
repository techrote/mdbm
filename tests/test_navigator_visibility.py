"""Keyboard parent navigation keeps the newly selected row visible."""
import pytest

import mdbm as m


def prepare_navigator(w,tile):
    if tile==m.Tile.FILESYSTEM:
        parent=w.files.root/'folder'
        w.tree_cache=[(parent,0,True,False)]+[(parent/f'{index:03}.md',1,False,False) for index in range(100)]
        w.memories[tile].expanded.add('folder')
    else:
        w.set_document(m.DocumentModel('# Parent\n'+''.join(f'## Child {index:03}\n' for index in range(100))))
        w.parse_sync()
    w.set_layout('focus',tile)


@pytest.mark.parametrize('tile',[m.Tile.FILESYSTEM,m.Tile.CONTENTS])
@pytest.mark.parametrize('size',[(120,40),(40,12)])
def test_parent_navigation_reveals_selected_ancestor(workspace,tile,size):
    w=workspace; prepare_navigator(w,tile); w.frame(*size)
    original=(w.doc.text,w.doc.cursor,w.doc.anchor)
    memory=w.memories[tile]; memory.row=memory.scroll=80
    w.frame(*size); w.handle_key('left','navigate.left'); canvas=w.frame(*size)
    assert memory.row==0 and memory.scroll==0
    command='tree.point' if tile==m.Tile.FILESYSTEM else 'contents.point'
    hit=next(hit for hit in w.hits if hit.command==command and hit.payload['row']==0)
    assert canvas.get(hit.rect.x,hit.rect.y).ink==m.HOST_SELECTED
    assert (w.doc.text,w.doc.cursor,w.doc.anchor)==original


@pytest.mark.parametrize('tile',[m.Tile.FILESYSTEM,m.Tile.CONTENTS])
def test_wheel_scroll_is_independent_until_a_selection_navigation_key(workspace,tile):
    w=workspace; prepare_navigator(w,tile); w.frame(40,12)
    memory=w.memories[tile]; rect=w.geometry.contents[tile]
    for _ in range(12): w.mouse('scroll_down',rect.x+3,rect.y+2)
    w.frame(40,12)
    assert memory.row==0 and memory.scroll>0
    w.handle_key('right','navigate.right'); w.frame(40,12)
    assert memory.row==0 and memory.scroll==0
