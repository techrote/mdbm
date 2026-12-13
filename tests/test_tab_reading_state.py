"""Document activation restores reading/editing state through real commands."""
import pytest

import mdbm as m


def prepare_tabs(w,focus):
    source='\n\n'.join(f'## Section {row:03}\n\nParagraph [link](https://example.org/{row}).' for row in range(80))
    w.set_document(m.DocumentModel(source))
    w.frame(120,40); w.parse_sync(w.preview_width)
    w.doc.anchor=2; w.doc.cursor=8
    w.set_layout('focus',focus); w.frame(120,40)
    w.memories[m.Tile.EDIT].scroll=30; w.memories[m.Tile.EDIT].scroll_x=2
    w.memories[m.Tile.VIEW].scroll=40
    w.memories[m.Tile.CONTENTS].row=12; w.memories[m.Tile.CONTENTS].scroll=10
    w._view_links=['https://example.org/10']; w._selected_link=0
    first=w._active_state()
    second=w._append_document(m.DocumentModel('# Another document\n\nDifferent content.'))
    w.frame(120,40); w.parse_sync(w.preview_width)
    return first,second


@pytest.mark.parametrize('focus',[m.Tile.VIEW,m.Tile.EDIT])
@pytest.mark.parametrize('route',['pointer','picker','palette','previous','close'])
def test_document_activation_restores_independent_reading_positions(workspace,focus,route):
    w=workspace; first,second=prepare_tabs(w,focus)
    cached=first.preview; parsed=first.parsed
    expected_request=first.requested_parse
    expected_memories={tile:(memory.row,memory.scroll,memory.scroll_x)
                       for tile,memory in first.memories.items()}
    if route=='pointer':
        hit=next(hit for hit in w.hits if hit.command=='document.activate' and hit.payload==first.id)
        w.mouse('down',hit.rect.x,hit.rect.y); w.mouse('up',hit.rect.x,hit.rect.y)
    elif route=='picker':
        w.handle_key('c-b','document.switch'); overlay=w.overlays[-1]
        overlay.index=next(index for index,item in enumerate(overlay.items) if item.payload==first.id)
        w.handle_key('enter','input.enter')
    elif route=='palette':
        w.handle_key('c-p','command.palette'); w.handle_text('Previous document')
        assert len(w.overlays[-1].items)==1
        w.handle_key('enter','input.enter')
    elif route=='previous': w.handle_key('','document.previous')
    else: w.handle_key('','document.close')
    assert w.active_document_id==first.id and w.layout.focus==focus
    assert (w.doc.cursor,w.doc.anchor)==(8,2)
    assert w.preview is cached and w.parsed is parsed
    assert w.requested_parse==expected_request
    assert w._view_links==['https://example.org/10'] and w._selected_link==0
    w.frame(120,40)
    assert {tile:(w.memories[tile].row,w.memories[tile].scroll,w.memories[tile].scroll_x)
            for tile in first.memories}==expected_memories
    assert (w._state_by_id(second.id) is None)==(route=='close')


def test_same_document_edit_still_invalidates_preview_and_reveals_caret(workspace):
    w=workspace; first,_=prepare_tabs(w,m.Tile.EDIT)
    w.activate_document(first.id)
    before=w.doc.text; w.clipboard='replacement'
    w.handle_key('c-v','edit.paste'); w.frame(120,40)
    assert w.doc.text==before[:2]+'replacement'+before[8:]
    assert w.requested_parse is None and w.show_cursor
    assert w.doc.anchor is None
