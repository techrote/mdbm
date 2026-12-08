"""Long source lines should cost visible cells, while Unicode remains intact."""
import pytest

import mdbm as m


def test_ascii_navigation_does_not_enumerate_the_hidden_prefix(monkeypatch):
    doc=m.DocumentModel('a'*500_000+'\t\x1bEND\nnext')

    class NoScan:
        def finditer(self, text):
            pytest.fail('ASCII caret navigation enumerated graphemes')

    monkeypatch.setattr(m,'GRAPHEMES',NoScan())
    doc.move_to(500_000)
    doc.move('left'); assert doc.cursor==499_999
    doc.move('right'); assert doc.cursor==500_000
    doc.move('right'); assert doc.cursor==500_001  # One source tab.
    doc.move('right'); assert doc.cursor==500_002  # One retained control.
    doc.move('end'); assert doc.cursor==500_005
    doc.move('right'); assert doc.cursor==500_006  # The newline.
    doc.move('left'); assert doc.cursor==500_005


@pytest.mark.parametrize('column,expected', [(-5,0),(0,0),(3,3),(499_999,499_999),(600_000,500_000)])
def test_ascii_hit_test_uses_cell_offsets_directly(monkeypatch,column,expected):
    monkeypatch.setattr(m,'display_units',lambda *a,**k:pytest.fail('ASCII hit test scanned source'))
    assert m.cell_to_offset('a'*500_000,column)==expected


@pytest.mark.parametrize('text,positions', [
    ('A\tB',[(0,0),(1,1),(2,1),(3,2),(4,2),(5,3)]),
    ('A界B',[(0,0),(1,1),(2,2),(3,2),(4,3)]),
    ('Ae\u0301B',[(0,0),(1,1),(2,3),(3,4)]),
    ('A\x1bB',[(0,0),(1,1),(2,2),(3,3)]),
])
def test_nontrivial_cells_keep_source_hit_testing(text,positions):
    for column,expected in positions:
        assert m.cell_to_offset(text,column)==expected


def test_ascii_horizontal_viewport_preserves_selection_and_newline(workspace,monkeypatch):
    w=workspace
    prefix='a'*500_000
    w.set_document(m.DocumentModel(prefix+'0123456789\nnext'))
    w.doc.anchor=len(prefix)+3; w.doc.cursor=len(prefix)+11
    w.memories[m.Tile.EDIT].scroll_x=len(prefix)
    w.set_layout('focus',m.Tile.VIEW)  # Observe selection without the caret overlay.
    styles=w.painter.resolve(w.visual_context(20,2))[0]
    original=m.display_units
    visited=[]

    def bounded(text,*args,**kwargs):
        assert len(text)<1000, 'Rendering enumerated invisible source text'
        visited.append(len(text))
        return original(text,*args,**kwargs)

    monkeypatch.setattr(m,'display_units',bounded)
    canvas=m.Canvas(20,2)
    w.paint_edit(canvas,m.Rect(0,0,20,2),styles)
    assert ''.join(canvas.get(x,0).glyph for x in range(3,13))=='0123456789'
    assert all(canvas.get(x,0).plane==10 for x in range(3,6))
    assert all(canvas.get(x,0).ink==m.HOST_SELECTED for x in range(6,14))
    assert canvas.get(14,0).ink!=m.HOST_SELECTED


def test_wide_and_combining_caret_movements_still_snap_to_whole_clusters():
    doc=m.DocumentModel('A界e\u0301👩\u200d💻Z')
    doc.move_to(3); assert doc.cursor==2
    doc.move('right'); assert doc.cursor==4
    doc.move('right'); assert doc.cursor==7
    doc.move('left'); assert doc.cursor==4
    doc.move_to(6); assert doc.cursor==4
    doc.delete(); assert doc.text=='A界e\u0301Z'
    doc.undo(); assert doc.text=='A界e\u0301👩\u200d💻Z'


@pytest.mark.parametrize('text', ['one two', 'abc---def', '  .\n ..z ', '界e\u0301 rest', '\tword\nother'])
def test_word_navigation_retains_boundary_semantics(text):
    for position in range(len(text)+1):
        doc=m.DocumentModel(text); doc.move_to(position)
        cursor=doc.cursor
        prior=list(m.regex.finditer(r'\w+|[^\w\s]+',text[:cursor]))
        expected=prior[-1].start() if prior else 0
        doc.move('word-left'); assert doc.cursor==expected
        doc.move_to(position); cursor=doc.cursor
        following=m.regex.search(r'\w+\b|[^\w\s]+',text[cursor:])
        expected=cursor+following.end() if following else len(text)
        doc.move('word-right'); assert doc.cursor==expected


def test_previous_word_does_not_materialize_all_earlier_matches(monkeypatch):
    doc=m.DocumentModel('word '*100_000+'last')
    doc.move_to(len(doc.text))
    monkeypatch.setattr(m.regex,'finditer',lambda *a,**k:pytest.fail('Scanned earlier words'))
    doc.move('word-left')
    assert doc.cursor==500_000


def test_vertical_goal_is_retained_across_short_lines_but_reset_by_pointing():
    doc=m.DocumentModel('0123456789\nx\nabcdefghij')
    doc.move_to(8)
    doc.move('down'); assert doc.cursor==12 and doc.goal_column==8
    doc.move('down'); assert doc.cursor==21 and doc.goal_column==8
    doc.move_to(1)
    doc.move('down'); assert doc.cursor==12 and doc.goal_column==1
    doc.move('down'); assert doc.cursor==14


@pytest.mark.parametrize('direction', ['top','bottom','word-left','word-right','left','right','home','end'])
def test_nonvertical_motion_resets_preferred_column(direction):
    doc=m.DocumentModel('first words\nx\nlast words')
    doc.move_to(8); doc.move('down')
    assert doc.goal_column==8
    doc.move(direction)
    assert doc.goal_column is None
