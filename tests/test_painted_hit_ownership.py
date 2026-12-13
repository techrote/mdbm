"""Pointer actions belong to the document and layout that painted the cells."""
import pytest

import mdbm as m


def prepare_link_tabs(w):
    for name in ('one','two'):
        folder=w.files.root/name; folder.mkdir()
        (folder/'source.md').write_text(f'[OPEN_{name.upper()}](next.md)',encoding='utf-8')
        (folder/'next.md').write_text(f'{name} target',encoding='utf-8')
    w.set_document(m.DocumentModel.loaded(w.files.load('one/source.md')))
    w.frame(120,40); w.parse_sync(w.preview_width); first=w._active_state()
    w.open_path('two/source.md'); w.frame(120,40); w.parse_sync(w.preview_width)
    second=w._active_state(); second.doc.move_to(3,True)
    w.activate_document(first.id); w.frame(120,40)
    hit=next(hit for hit in w.hits if hit.command=='view.link')
    return first,second,hit


def input_state(w):
    return (w.active_document_id,w.doc,w.doc.text,w.doc.cursor,w.doc.anchor,w.doc.path,
            w.layout,len(w.documents),tuple(overlay.tag for overlay in w.overlays))


@pytest.mark.parametrize('change',['tab','source','path','github','policy','root','layout'])
def test_stale_preview_link_cannot_change_newer_document_focus_or_selection(workspace,monkeypatch,change):
    w=workspace; first,second,hit=prepare_link_tabs(w); remote_requests=[]
    monkeypatch.setattr(w,'open_github_location',lambda *args,**kwargs:remote_requests.append(args))
    if change=='tab': w.dispatch('document.activate',second.id)
    elif change=='source': w.doc.insert('New source ')
    elif change=='path': w.doc.path=second.doc.path
    elif change=='github': first.github=m.GitHubLocation('owner','repo','main','README.md',False)
    elif change=='policy': w.config.data['accessibility']['ascii_only']=True
    elif change=='root': w.files=m.SafeFiles(w.files.root)
    else:
        replacement=m.make_preview_layout(w.parsed,w.preview_width,w.config.ascii)
        assert w.accept_preview(w.doc.generation,w.preview_width,(w.parsed,replacement))
    before=input_state(w)
    assert w.hit_test(hit.rect.x,hit.rect.y) is None
    w.mouse('down',hit.rect.x,hit.rect.y); w.mouse('up',hit.rect.x,hit.rect.y)
    assert input_state(w)==before and not remote_requests


def test_freshly_painted_link_uses_its_own_relative_document_base(workspace):
    w=workspace; _,second,_=prepare_link_tabs(w)
    w.dispatch('document.activate',second.id); w.frame(120,40)
    hit=next(hit for hit in w.hits if hit.command=='view.link')
    w.mouse('down',hit.rect.x,hit.rect.y); w.mouse('up',hit.rect.x,hit.rect.y)
    assert w.doc.path==w.files.root/'two'/'next.md' and w.doc.text=='two target'


def test_same_generation_preview_reflow_cannot_reuse_old_source_row_hits(workspace):
    w=workspace
    w.set_document(m.DocumentModel('word '*70+'\n\n# Destination\n\nLast paragraph.'))
    w.frame(120,40); w.parse_sync(w.preview_width); w.frame(120,40)
    source_row=2; old_row=w.preview.source_to_row(source_row)
    hit=next(hit for hit in w.hits if hit.command=='view.point' and hit.payload['row']==old_row)
    w.doc.move_to(len(w.doc.text)); w.doc.move_to(len(w.doc.text)-4,True)
    replacement=m.make_preview_layout(w.parsed,10,w.config.ascii)
    assert replacement.rows[old_row].start!=source_row
    w.preview_width=10
    assert w.accept_preview(w.doc.generation,10,(w.parsed,replacement))
    before=input_state(w)
    w.mouse('down',hit.rect.x,hit.rect.y); w.mouse('up',hit.rect.x,hit.rect.y)
    assert input_state(w)==before
    w.frame(120,40)
    assert w.hit_test(hit.rect.x,hit.rect.y) is not None


@pytest.mark.parametrize('change',['tab','source','policy','tabs'])
def test_editor_pointer_cannot_use_a_replaced_model_or_display_policy(workspace,change):
    w=workspace; _,second,_=prepare_link_tabs(w)
    hit=next(hit for hit in w.hits if hit.command=='edit.point')
    if change=='tab': w.activate_document(second.id)
    elif change=='source': w.doc.insert('new source ')
    elif change=='policy': w.config.data['accessibility']['ascii_only']=True
    else: w.config.data['input']['tab_size']=8
    before=input_state(w)
    w.mouse('down',hit.rect.x+4,hit.rect.y); w.mouse('up',hit.rect.x+4,hit.rect.y)
    assert input_state(w)==before and w.capture is None


def test_filesystem_replacement_cannot_open_the_file_now_occupying_an_old_row(workspace):
    w=workspace
    first=w.files.root/'01-first.md'; second=w.files.root/'02-second.md'
    first.write_text('First target',encoding='utf-8'); second.write_text('Second target',encoding='utf-8')
    w.refresh_tree(); w.set_layout('focus',m.Tile.FILESYSTEM); w.frame(40,12)
    hit=next(hit for hit in w.hits if hit.command=='tree.point' and hit.payload['row']==0)
    newest=w.files.root/'00-new.md'; newest.write_text('New target',encoding='utf-8')
    w.refresh_tree(); w.tree_rows()  # The read completed, but those rows have not been painted.
    before=input_state(w)
    for _ in range(2):
        w.mouse('down',hit.rect.x+3,hit.rect.y); w.mouse('up',hit.rect.x+3,hit.rect.y)
    assert input_state(w)==before
    w.frame(40,12)
    for _ in range(2):
        w.mouse('down',hit.rect.x+3,hit.rect.y); w.mouse('up',hit.rect.x+3,hit.rect.y)
    assert w.doc.path==newest and w.doc.text=='New target'


@pytest.mark.parametrize('change',['filter','collapse','parse'])
def test_contents_row_actions_reject_a_changed_heading_map(workspace,change):
    w=workspace
    w.set_document(m.DocumentModel('# Alpha\n\n## Child\n\ntext\n\n# Beta\n\nlast'))
    w.parse_sync(); w.set_layout('focus',m.Tile.CONTENTS); w.frame(40,12)
    hit=next(hit for hit in w.hits if hit.command=='contents.point' and hit.payload['row']==1)
    if change=='filter': w.filter_contents('Beta')
    elif change=='collapse': w.contents_toggle(0)
    else:
        parsed=m.MarkdownEngine().parse(w.doc.text,w.doc.generation)
        preview=m.make_preview_layout(parsed,w.preview_width,w.config.ascii)
        assert w.accept_preview(w.doc.generation,w.preview_width,(parsed,preview))
    before=input_state(w)
    w.mouse('down',hit.rect.x+5,hit.rect.y); w.mouse('up',hit.rect.x+5,hit.rect.y)
    assert input_state(w)==before and w.capture is None


@pytest.mark.parametrize('tile',list(m.Tile))
def test_wheel_bursts_accumulate_without_a_frame_between_events(workspace,tile):
    w=workspace
    w.set_document(m.DocumentModel('\n\n'.join(f'## Heading {row:03}\n\nParagraph {row:03}' for row in range(100))))
    w.parse_sync(); w.set_layout('focus',tile)
    if tile==m.Tile.FILESYSTEM:
        w.tree_cache=[(w.files.root/f'{row:03}.md',0,False,False) for row in range(100)]
    w.frame(40,12); rect=w.geometry.contents[tile]
    before=w.memories[tile].scroll
    for _ in range(5): w.mouse('scroll_down',rect.x+5,rect.y+2)
    assert w.memories[tile].scroll==before+15
    for _ in range(5): w.mouse('scroll_up',rect.x+5,rect.y+2)
    assert w.memories[tile].scroll==before


def test_editor_press_and_release_use_the_painted_scroll_after_a_wheel_burst(workspace):
    w=workspace
    w.set_document(m.DocumentModel('\n'.join(f'line {row:03} '+('A界e\u0301\t'*30) for row in range(100))))
    w.frame(120,40); rect=w.geometry.contents[m.Tile.EDIT]
    gutter=min(len(str(w.doc.line_count))+2,max(0,rect.w//3))
    memory=w.memories[m.Tile.EDIT]; memory.scroll_x=35; w.frame(120,40)
    x,y=rect.x+gutter+5,rect.y+3
    expected=w.editor_position(x,y); text=w.doc.text
    for _ in range(4): w.mouse('scroll_down',x,y)
    memory.scroll_x+=30
    assert memory.scroll==12
    w.mouse('down',x,y); w.mouse('up',x,y)
    assert w.doc.cursor==expected and w.doc.anchor is None and w.doc.text==text
    assert memory.scroll==0 and memory.scroll_x==35
