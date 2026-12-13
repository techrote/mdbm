import time
import pytest
import mdbm as m

TEXT='''# Same

Paragraph **bold** and *italic* ~~strike~~ [heading](#same).

## Same

| A | B |
| - | - |
| one | two |

- [x] Complete
- [ ] Pending

```python
x = "value"
print(x)
```

Literal <script>alert(1)</script> and https://example.org.

A note[^n].

[^n]: The footnote text.
'''


def test_markdown_extensions_and_maps():
    parsed=m.MarkdownEngine().parse(TEXT,42);layout=m.make_preview_layout(parsed,60)
    assert [h.slug for h in parsed.headings]==['same','same-1']
    display='\n'.join(''.join(s.text for s in row.spans) for row in layout.rows)
    assert '<script>alert(1)</script>' in display
    assert 'The footnote text.' in display and '[x]' in display and '[ ]' in display
    assert any(b.kind=='table-header' for b in parsed.blocks)
    assert any(s.strike for b in parsed.blocks for s in b.spans)
    assert any(s.role=='string' for b in parsed.blocks for s in b.spans)
    assert all(0<=r.start<r.end<=len(TEXT.splitlines())+1 for r in layout.rows)
    assert layout.source_to_row(parsed.headings[1].source_line)==layout.anchors['same-1']
    assert any(s.link=='https://example.org' for r in layout.rows for s in r.spans)


@pytest.mark.parametrize('width',[1,2,10,40,80])
def test_preview_cell_width(width):
    parsed=m.MarkdownEngine().parse(TEXT+'\n界界e\u0301界\n')
    layout=m.make_preview_layout(parsed,width)
    assert all(sum(m.width_of(s.text) for s in row.spans)<=width for row in layout.rows)


def test_stale_worker_results(workspace):
    w=workspace;worker=m.PreviewWorker()
    try:
        worker.request('# Old',1,30,False);worker.request('# New',2,30,False)
        final=None
        for _ in range(100):
            result=worker.poll()
            if result and result[0]==2:final=result;break
            time.sleep(.01)
        assert final is not None and final[2][0].headings[0].title=='New'
    finally:worker.close()


def test_single_block_preview_limit(monkeypatch):
    monkeypatch.setattr(m,'MAX_PREVIEW_ROWS',20)
    parsed=m.MarkdownEngine().parse('x'*10000)
    layout=m.make_preview_layout(parsed,5)
    assert len(layout.rows)==20
    assert all(sum(m.width_of(s.text) for s in row.spans)<=5 for row in layout.rows)
    assert ''.join(s.text for s in layout.rows[-1].spans)=='Previ'


def test_wrap_internal_limit():
    assert len(m.wrap_spans((m.Span('x'*10000),),1,max_rows=7))==7
    assert m.wrap_spans((m.Span('text'),),10,max_rows=0)==[]


@pytest.mark.parametrize('titles,expected', [
    (['A', 'A', 'A-1'], ['a', 'a-1', 'a-1-1']),
    (['A', 'A-1', 'A'], ['a', 'a-1', 'a-2']),
    (['A', 'A', 'A-1', 'A-1', 'A'],
     ['a', 'a-1', 'a-1-1', 'a-1-2', 'a-2']),
    (['界', '界', '界-1'], ['界', '界-1', '界-1-1']),
])
def test_heading_suffixes_never_collide_with_literal_names(titles, expected):
    text='\n\n'.join('# '+title for title in titles)
    parsed=m.MarkdownEngine().parse(text)
    layout=m.make_preview_layout(parsed,50)
    assert [heading.slug for heading in parsed.headings]==expected
    for heading in parsed.headings:
        row=layout.rows[layout.anchors[heading.slug]]
        assert row.start==heading.source_line
        assert row.anchor==heading.slug
    assert len(layout.anchors)==len(titles)


def test_heading_title_and_anchor_exclude_list_and_quote_decoration():
    parsed=m.MarkdownEngine().parse('> # Nested\n\n1. # Nested\n\n# Nested')
    assert [heading.title for heading in parsed.headings]==['Nested']*3
    assert [heading.slug for heading in parsed.headings]==['nested','nested-1','nested-2']
    layout=m.make_preview_layout(parsed,30)
    assert set(layout.anchors)=={'nested','nested-1','nested-2'}
    assert ''.join(s.text for s in layout.rows[layout.anchors['nested']].spans).startswith('│ ')
    assert ''.join(s.text for s in layout.rows[layout.anchors['nested-1']].spans).startswith('1. ')


@pytest.mark.parametrize('text,width,limit,expected', [
    ('abc',1,3,['a','b','c']),
    ('界界界',2,3,['界','界','界']),
    ('first\n\nsecond',40,3,['first','','second']),
    ('first\n\n# Second',40,3,['first','','Second']),
])
def test_exactly_full_preview_retains_its_last_content_row(monkeypatch,text,width,limit,expected):
    monkeypatch.setattr(m,'MAX_PREVIEW_ROWS',limit)
    layout=m.make_preview_layout(m.MarkdownEngine().parse(text),width)
    assert [''.join(s.text for s in row.spans) for row in layout.rows]==expected
    if '# Second' in text: assert layout.anchors['second']==2


def test_exactly_full_table_preview_is_not_reported_as_truncated(monkeypatch):
    parsed=m.MarkdownEngine().parse('| A | B |\n| - | - |\n| c | d |')
    complete=m.make_preview_layout(parsed,30)
    assert len(complete.rows)==3
    monkeypatch.setattr(m,'MAX_PREVIEW_ROWS',3)
    assert m.make_preview_layout(parsed,30)==complete


@pytest.mark.parametrize('limit', [0,1,2,3,4,5])
def test_truncated_preview_maps_only_published_content(monkeypatch,limit):
    monkeypatch.setattr(m,'MAX_PREVIEW_ROWS',limit)
    parsed=m.MarkdownEngine().parse('# First\n\n# Second\n\n# Third\n\nlast')
    layout=m.make_preview_layout(parsed,40)
    assert len(layout.rows)==limit
    if limit:
        assert ''.join(span.text for span in layout.rows[-1].spans)=='Preview limit; source retained.'
        assert not layout.rows[-1].anchor
    assert all(0<=row<max(0,len(layout.rows)-1) for row in layout.anchors.values())
    assert all(0<=row<len(layout.rows) for row in layout.source_rows)
    for anchor,row in layout.anchors.items():
        assert layout.rows[row].anchor==anchor


@pytest.mark.parametrize('text', [
    '# Heading\n\n'*1000,
    'A continuous paragraph\n'*1000,
    '| A | B |\n| - | - |\n'+'| a | b |\n'*1000,
    '- item\n  - nested\n'*1000,
])
def test_obsolete_parse_can_stop_before_block_parsing_finishes(monkeypatch,text):
    parser=m.MarkdownEngine.parser()
    completed=[]
    parser.core.ruler.after('block','test-block-finished',lambda state:completed.append('block'))
    monkeypatch.setattr(m.MarkdownEngine,'parser',staticmethod(lambda:parser))
    calls=0

    def cancelled():
        nonlocal calls
        calls+=1
        return calls>=3

    with pytest.raises(m.CancelledWork):
        m.MarkdownEngine().parse(text,cancelled=cancelled)
    assert calls==3 and not completed


def test_obsolete_parse_can_stop_inside_inline_parsing(monkeypatch):
    parser=m.MarkdownEngine.parser()
    completed=[]
    parser.core.ruler.after('block','test-block-finished',lambda state:completed.append('block'))
    parser.core.ruler.after('inline','test-inline-finished',lambda state:completed.append('inline'))
    monkeypatch.setattr(m.MarkdownEngine,'parser',staticmethod(lambda:parser))
    calls=0

    def cancelled():
        nonlocal calls
        calls+=1
        # Arm by semantic phase rather than a fixed number of checkpoints;
        # earlier cancellation checks may be added before line indexing.
        return 'block' in completed

    with pytest.raises(m.CancelledWork):
        m.MarkdownEngine().parse('*emphasis* and `code` '*1000,cancelled=cancelled)
    assert calls>=1 and completed==['block']


@pytest.mark.parametrize('text', [TEXT,
    '> A paragraph\n> continued\n>\n> - nested list\n>   - another\n\n[reference][id]\n\n[id]: https://example.org',
    '## Heading\n\n---\n\n1. a\n   continuation\n\n       code\n\n<div>literal HTML</div>',
    '~~~text\nA large code block\n'+'code\n'*1000+'~~~',
])
def test_cooperative_checkpoints_do_not_change_markdown_semantics(text):
    normal=m.MarkdownEngine().parse(text,17)
    cancellable=m.MarkdownEngine().parse(text,17,lambda:False)
    assert cancellable==normal
