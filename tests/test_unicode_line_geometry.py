"""Sparse editor geometry must agree with the uncached grapheme/cell model."""
import random
import unicodedata

import pytest
import regex
from wcwidth import wcswidth

import mdbm as m


GRAPHEMES=regex.compile(r'\X')


def oracle_units(text, ascii_only=False, tab_size=4, column=0):
    """Independent rendering policy, without the runtime's glyph/map caches."""
    for match in GRAPHEMES.finditer(text):
        glyph=match.group()
        unsafe=any(ord(ch)<32 or 0x7f<=ord(ch)<=0x9f or 0xd800<=ord(ch)<=0xdfff
                   or ch in m.BIDI or unicodedata.category(ch)=='Cf' and ch not in '\u200c\u200d'
                   for ch in glyph)
        if glyph=='\t':
            width=tab_size-column%tab_size; shown=' '*width
        elif unsafe or '\u200d' in glyph or '\u200c' in glyph or any(0x1f1e6<=ord(ch)<=0x1f1ff for ch in glyph):
            shown='?' if ascii_only else '�'; width=1
        elif ascii_only and any(ord(ch)>126 for ch in glyph):
            shown='?'; width=1
        else:
            shown=glyph; width=wcswidth(glyph)
            if width==0:
                shown='?' if ascii_only else '◌'+glyph; width=max(1,wcswidth(shown))
            elif width<0 or width>2:
                shown='?' if ascii_only else '�'; width=1
        yield m.DisplayUnit(shown,match.start(),match.end(),width)
        column+=width


def oracle_width(text, ascii_only=False, tab_size=4):
    return sum(unit.width for unit in oracle_units(text,ascii_only,tab_size))


def oracle_hit(text, column, ascii_only=False, tab_size=4):
    x=0
    for unit in oracle_units(text,ascii_only,tab_size):
        if column<x+unit.width:
            return unit.start if column-x<unit.width/2 else unit.end
        x+=unit.width
    return len(text)


def visible_units(column, units, left, width):
    visible=[]
    for unit in units:
        if column>=left+width: break
        if column>=left and column+unit.width<=left+width:
            visible.append((column,unit))
        column+=unit.width
    return visible


CASES=['', 'printable ASCII', 'A\tB\tC', '界漢字', 'Ae\u0301o\u0308Z', '\u0301\u0308abc',
       'a👩\u200d💻b👨\u200d👩\u200d👧c', '🇬🇧🇺🇸🇯a', 'क्\u200dषक्ष', '\u0600a\u0600b',
       'A\x1b\x00\x9b\u202eZ', '1\ufe0f\u20e3\t界é']


@pytest.mark.parametrize('text',CASES)
@pytest.mark.parametrize('ascii_only',[False,True])
@pytest.mark.parametrize('tabs',[1,4,8])
def test_prefix_columns_and_pointer_halves_match_uncached_model(text,ascii_only,tabs):
    doc=m.DocumentModel('before\n'+text+'\nafter'); row=1
    assert list(m.display_units(text,ascii_only,tabs))==list(oracle_units(text,ascii_only,tabs))
    # Index from the far end first; partial graphemes must still preserve the
    # earlier prefix-width semantics used by literal search results.
    for offset in reversed(range(len(text)+1)):
        assert doc.column_of(row,offset,ascii_only,tabs)==oracle_width(text[:offset],ascii_only,tabs)
    for half in range(-2,2*oracle_width(text,ascii_only,tabs)+5):
        column=half/2
        assert doc.cell_offset(row,column,ascii_only,tabs)==oracle_hit(text,column,ascii_only,tabs)
    for left in range(oracle_width(text,ascii_only,tabs)+2):
        for width in (0,1,7):
            column,units=doc.line_view(row,left,width,ascii_only,tabs)
            assert visible_units(column,units,left,width)==visible_units(0,oracle_units(text,ascii_only,tabs),left,width)


def test_range_iteration_retains_tab_origin_and_source_offsets():
    text='unused\nA界\tBe\u0301\tZ\nunused'
    start=text.index('A'); line=text[start:text.index('\n',start)]
    before=list(oracle_units(line))
    column=sum(unit.width for unit in before[:3]); offset=before[3].start
    assert list(m.display_units(text,column=column,start=start+offset,
                                end=start+len(line),origin=start))==before[3:]


def test_warm_checkpoints_preserve_all_grapheme_boundaries_and_compact(monkeypatch):
    monkeypatch.setattr(m,'MAX_LINE_CHECKPOINTS',4)
    text=('界e\u0301🇬🇧🇯👩\u200d💻\t\u0600aक्ष')*180
    doc=m.DocumentModel('prefix\n'+text+'\nsuffix'); start=doc.line_start(1)
    doc.column_of(1,len(text))
    item=doc._line_geometries[(1,False,4)]
    assert item.stride>m.LINE_CHECKPOINT_STRIDE and len(item.offsets)<=4
    boundaries=[0]+[match.end() for match in GRAPHEMES.finditer(text)]
    for offset in range(len(text)+1):
        expected=max(boundary for boundary in boundaries if boundary<=offset)
        doc.move_to(start+offset); assert doc.cursor==start+expected
        if expected:
            doc.move('left'); assert doc.cursor==start+boundaries[boundaries.index(expected)-1]
        doc.move_to(start+expected)
        doc.move('right')
        assert doc.cursor==start+(boundaries[boundaries.index(expected)+1] if expected<len(text) else len(text)+1)
    for column in range(0,oracle_width(text)+4,17):
        assert doc.cell_offset(1,column)==oracle_hit(text,column)


@pytest.mark.parametrize('ascii_only',[False,True])
def test_split_merge_and_undo_redo_invalidate_only_affected_geometry(ascii_only):
    prefix='界e\u0301\t'*700
    doc=m.DocumentModel(prefix+'\n'+prefix+'\n'+prefix)
    for row in range(3): doc.column_of(row,len(doc.line(row)),ascii_only,8)
    first=doc._line_geometries[(0,ascii_only,8)]
    last=doc._line_geometries[(2,ascii_only,8)]
    position=doc.line_start(1)+len(prefix)-2
    doc.replace_range(position,position,'\u0301\n🇯')
    assert doc._line_geometries[(0,ascii_only,8)] is first
    assert doc._line_geometries[(3,ascii_only,8)] is last
    for row in range(doc.line_count):
        assert doc.column_of(row,len(doc.line(row)),ascii_only,8)==oracle_width(doc.line(row),ascii_only,8)
    assert doc.undo()
    for row in range(doc.line_count):
        assert doc.column_of(row,len(doc.line(row)),ascii_only,8)==oracle_width(doc.line(row),ascii_only,8)
    assert doc.redo()
    a=doc.line_end(0); b=doc.line_start(3)+2
    doc.replace_range(a,b,'👩\u200d💻')
    for row in range(doc.line_count):
        assert doc.column_of(row,len(doc.line(row)),ascii_only,8)==oracle_width(doc.line(row),ascii_only,8)


def test_edits_after_checkpoint_compaction_preserve_prefix_geometry(monkeypatch):
    monkeypatch.setattr(m,'MAX_LINE_CHECKPOINTS',4)
    doc=m.DocumentModel(('e\u0301🇬🇧\t界')*1800)
    doc.column_of(0,len(doc.text))
    assert doc._line_geometries[(0,False,4)].stride>m.LINE_CHECKPOINT_STRIDE
    for position,value in ((len(doc.text)-3,'\u0301'),(4500,'🇯'),(3200,'\n界')):
        doc.replace_range(position,position+1,value)
        for row in range(doc.line_count):
            text=doc.line(row)
            assert doc.column_of(row,len(text))==oracle_width(text)
            assert doc.cell_offset(row,oracle_width(text)//2)==oracle_hit(text,oracle_width(text)//2)
    assert doc.undo()
    for row in range(doc.line_count):
        assert doc.column_of(row,len(doc.line(row)))==oracle_width(doc.line(row))


def test_random_cached_edits_and_history_match_uncached_geometry():
    rng=random.Random(142)
    tokens=['a','界','e\u0301','👩\u200d💻','🇬','🇧','\t','\n','\u0600','क्ष','\u0301']
    doc=m.DocumentModel(''.join(rng.choice(tokens) for _ in range(1000)))
    for step in range(90):
        if step%9==7:
            doc.undo()
        elif step%9==8:
            doc.redo()
        else:
            a=rng.randrange(len(doc.text)+1); b=min(len(doc.text),a+rng.randrange(12))
            doc.replace_range(a,b,''.join(rng.choice(tokens) for _ in range(rng.randrange(7))))
        rows=rng.sample(range(doc.line_count),min(4,doc.line_count))
        for row in rows:
            text=doc.line(row); ascii_only=bool(step%2); tabs=1+step%8
            for offset in (0,len(text)//2,len(text)):
                assert doc.column_of(row,offset,ascii_only,tabs)==oracle_width(text[:offset],ascii_only,tabs)
            for column in (0,oracle_width(text,ascii_only,tabs)//2,100_000):
                assert doc.cell_offset(row,column,ascii_only,tabs)==oracle_hit(text,column,ascii_only,tabs)


def test_checkpoint_and_lru_memory_are_bounded_across_modes_and_lines(monkeypatch):
    monkeypatch.setattr(m,'MAX_LINE_CHECKPOINTS',4)
    monkeypatch.setattr(m,'MAX_DOCUMENT_CHECKPOINTS',8)
    monkeypatch.setattr(m,'MAX_LINE_GEOMETRIES',5)
    doc=m.DocumentModel('\n'.join(['界\t'*3000]*8+['ascii']*8))
    for row in range(doc.line_count):
        for ascii_only in (False,True):
            for tabs in (2,4,8):
                assert doc.column_of(row,len(doc.line(row)),ascii_only,tabs)==oracle_width(doc.line(row),ascii_only,tabs)
                values=list(doc._line_geometries.values())
                assert len(values)<=5 and sum(len(value.offsets) for value in values)<=8
                assert all(len(value.offsets)<=4 for value in values)
                assert all(value.offsets.itemsize==value.columns.itemsize==4 for value in values)


@pytest.mark.parametrize('pattern', ['界','e\u0301','👩\u200d💻','a\t'])
def test_warm_far_right_interactions_and_end_edit_skip_hidden_prefix(pattern,monkeypatch):
    doc=m.DocumentModel(pattern*100_000)
    doc.move_to(len(doc.text)); width=doc.column_of(0,doc.cursor)
    original=m.GRAPHEMES; visits=0

    class Counted:
        def finditer(self,*args,**kwargs):
            nonlocal visits
            for match in original.finditer(*args,**kwargs):
                visits+=1
                yield match

    monkeypatch.setattr(m,'GRAPHEMES',Counted())
    doc.move('left'); doc.move('right')
    assert doc.column_of(0,doc.cursor)==width
    assert doc.cell_offset(0,width-4)>=len(doc.text)-20
    column,units=doc.line_view(0,width-40,40)
    visible_units(column,units,width-40,40)
    assert visits<2500, 'Repeated interaction scanned the hidden source prefix'
    visits=0
    doc.insert('\u0301',sanitize=False)
    assert doc.column_of(0,doc.cursor)==oracle_width(doc.text)
    assert visits<600, 'An end edit discarded unaffected prefix checkpoints'


def test_rejected_edit_and_reindex_do_not_leave_stale_geometry():
    doc=m.DocumentModel('界'*1000); doc.column_of(0,len(doc.text))
    before={key:(id(value),list(value.offsets),list(value.columns)) for key,value in doc._line_geometries.items()}
    doc.max_bytes=doc.encoded_size
    with pytest.raises(m.MDBMError): doc.replace_range(0,0,'x')
    assert before=={key:(id(value),list(value.offsets),list(value.columns)) for key,value in doc._line_geometries.items()}
    doc.text='é'*1000
    assert doc.column_of(0,len(doc.text))==1000
    doc.text='a\n界'; doc._reindex()
    assert not doc._line_geometries and doc.column_of(1,1)==2


def test_cancellable_startup_index_initializes_and_resets_geometry():
    text='head\n'+('界e\u0301\t'*20_000)+'\nlast'
    calls=0

    def cancelled():
        nonlocal calls
        calls+=1
        return False

    doc=m.DocumentModel(text,cancelled=cancelled)
    assert calls>=3 and doc.line_count==3
    assert doc.column_of(1,len(doc.line(1)))==80_000
    assert doc._line_geometries
    doc._reindex(cancelled)
    assert not doc._line_geometries and doc._geometry_source is doc.text
    doc.move_to(doc.line_end(1)); doc.insert('界')
    assert doc.column_of(1,len(doc.line(1)))==80_002


def test_several_visible_long_lines_do_not_thrash_each_others_checkpoints(monkeypatch):
    doc=m.DocumentModel('\n'.join(['界'*10_000]*12))
    for row in range(12): doc.column_of(row,10_000)
    original=m.GRAPHEMES; visits=0

    class Counted:
        def finditer(self,*args,**kwargs):
            nonlocal visits
            for match in original.finditer(*args,**kwargs):
                visits+=1
                yield match

    monkeypatch.setattr(m,'GRAPHEMES',Counted())
    for row in range(12):
        column,units=doc.line_view(row,19_960,40)
        assert len(visible_units(column,units,19_960,40))==20
    assert visits<4000


def test_single_giant_grapheme_is_not_retained_by_global_glyph_caches():
    m._render_glyph.cache_clear(); m._short_glyph_width.cache_clear()
    text='a'+'\u0301'*10_000
    assert list(m.display_units(text))==list(oracle_units(text))
    assert m._render_glyph.cache_info().currsize==0
    assert m._short_glyph_width.cache_info().currsize==0


@pytest.mark.parametrize('ascii_only',[False,True])
def test_editor_raster_selection_and_caret_match_uncached_geometry(workspace,monkeypatch,ascii_only):
    w=workspace; w.config.data['capabilities']['unicode']=not ascii_only
    text=('界e\u0301\t👩\u200d💻🇬🇧')*200+'\nnext'
    w.set_document(m.DocumentModel(text)); w.doc.anchor=len(text)-10; w.doc.cursor=len(text)-5
    styles=w.painter.resolve(w.visual_context(80,24))[0]
    width=oracle_width(w.doc.line(0),ascii_only)
    for left in (0,3,width-23,width-8,width-1,width,width+2):
        w.memories[m.Tile.EDIT].scroll_x=left
        actual=m.Canvas(30,2); w.paint_edit(actual,m.Rect(0,0,30,2),styles)
        cursor=(w.screen_cursor,w.show_cursor)
        with monkeypatch.context() as patch:
            patch.setattr(w.doc,'line_view',lambda row,column,width,ascii_only=False,tab_size=4:
                          (0,oracle_units(w.doc.line(row),ascii_only,tab_size)))
            patch.setattr(w.doc,'column_of',lambda row,offset,ascii_only=False,tab_size=4:
                          oracle_width(w.doc.line(row)[:offset],ascii_only,tab_size))
            expected=m.Canvas(30,2); w.paint_edit(expected,m.Rect(0,0,30,2),styles)
        assert actual.cells==expected.cells and (w.screen_cursor,w.show_cursor)==cursor
