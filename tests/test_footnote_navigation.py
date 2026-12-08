"""Footnote-generated destinations cannot replace authored heading identities."""
import pytest
import mdbm as m


def rendered(row): return ''.join(span.text for span in row.spans)


@pytest.mark.parametrize('fallback',[False,True])
def test_authored_heading_anchors_and_generated_notes_have_distinct_destinations(monkeypatch,fallback):
    if fallback: monkeypatch.setattr(m,'HAVE_MDIT_PLUGINS',False)
    text='# Footnotes\n\n# fn-1\n\n# fn-1-1\n\nA note[^n] and [authored heading](#fn-1).\n\n[^n]: Unique note body.\n'
    parsed=m.MarkdownEngine().parse(text); layout=m.make_preview_layout(parsed,100)
    for heading in parsed.headings:
        row=layout.rows[layout.anchors[heading.slug]]
        assert row.start==heading.source_line and rendered(row)==heading.title
    spans=[span for row in layout.rows for span in row.spans]
    note=next(span for span in spans if span.text in ('[1]','[n]') and span.link)
    destination=note.link[1:]
    assert destination not in {heading.slug for heading in parsed.headings}
    assert 'Unique note body.' in rendered(layout.rows[layout.anchors[destination]])
    authored=next(span for span in spans if span.text=='authored heading')
    assert authored.link=='#fn-1'
    assert len(layout.anchors)==len(set(layout.anchors))==5


def test_definition_text_inside_code_cannot_change_real_note_source_mapping():
    text='[^n]: Real definition.\n\nReference[^n].\n\n```text\n[^n]: Fake definition in code.\n```\n'
    parsed=m.MarkdownEngine().parse(text); layout=m.make_preview_layout(parsed,80)
    reference=next(span for row in layout.rows for span in row.spans if span.text=='[1]' and span.link)
    target=layout.rows[layout.anchors[reference.link[1:]]]
    assert 'Real definition.' in rendered(target)
    assert (target.start,target.end)==(0,1)


def test_unicode_line_separator_is_not_a_source_newline_for_note_mapping():
    text='A\u2028B\n\nReference[^n].\n\n[^n]: Actual source line five.\n'
    parsed=m.MarkdownEngine().parse(text); layout=m.make_preview_layout(parsed,80)
    reference=next(span for row in layout.rows for span in row.spans if span.text=='[1]' and span.link)
    target=layout.rows[layout.anchors[reference.link[1:]]]
    assert (target.start,target.end)==(4,5)


def test_footnote_beginning_with_heading_retains_both_navigation_targets():
    text='Reference[^n].\n\n[^n]: # Note heading\n\n    Body in the note.\n'
    parsed=m.MarkdownEngine().parse(text); layout=m.make_preview_layout(parsed,80)
    reference=next(span for row in layout.rows for span in row.spans if span.text=='[1]' and span.link)
    heading=next(heading for heading in parsed.headings if heading.title=='Note heading')
    assert reference.link[1:] in layout.anchors
    assert layout.anchors[reference.link[1:]]==layout.anchors[heading.slug]
    assert 'Note heading' in rendered(layout.rows[layout.anchors[heading.slug]])


def test_preview_truncation_does_not_publish_hidden_footnote_alias(monkeypatch):
    monkeypatch.setattr(m,'MAX_PREVIEW_ROWS',2)
    parsed=m.MarkdownEngine().parse('Reference[^n].\n\n[^n]: Definition.\n')
    layout=m.make_preview_layout(parsed,80)
    assert not any(anchor.startswith('fn-') for anchor in layout.anchors)
    assert len(layout.rows)==2


@pytest.mark.parametrize('body,visible',[
    ('```text\n    NOTE_CODE\n    ```','text'),
    ('| note | value |\n    | --- | --- |\n    | A | B |','note'),
    ('---','─'),
])
def test_nonparagraph_note_bodies_receive_a_navigation_target(body,visible):
    text='Reference[^n].\n\n[^n]: '+body+'\n'
    parsed=m.MarkdownEngine().parse(text); layout=m.make_preview_layout(parsed,80)
    reference=next(span for row in layout.rows for span in row.spans if span.text=='[1]' and span.link)
    assert reference.link[1:] in layout.anchors
    row=layout.rows[layout.anchors[reference.link[1:]]]
    assert visible in rendered(row) and row.start==2


def test_note_references_inside_table_cells_follow_the_generated_target():
    text='# fn-1\n\n| Note |\n| --- |\n| ref[^n] |\n\n[^n]: Body.\n'
    parsed=m.MarkdownEngine().parse(text); layout=m.make_preview_layout(parsed,80)
    reference=next(span for row in layout.rows for span in row.spans if span.text=='[1]' and span.link)
    assert reference.link!='#fn-1'
    assert 'Body.' in rendered(layout.rows[layout.anchors[reference.link[1:]]])


def test_bootstrap_notes_with_colliding_slug_labels_keep_separate_targets(monkeypatch):
    monkeypatch.setattr(m,'HAVE_MDIT_PLUGINS',False)
    text='One[^a b], two[^a-b], absent[^unknown].\n\n[^a b]: First body.\n\n[^a-b]: Second body.\n'
    parsed=m.MarkdownEngine().parse(text); layout=m.make_preview_layout(parsed,100)
    references={span.text:span.link for row in layout.rows for span in row.spans if span.role=='footnote-ref'}
    assert set(references)=={'[a b]','[a-b]'}
    assert references['[a b]']!=references['[a-b]']
    assert 'First body.' in rendered(layout.rows[layout.anchors[references['[a b]'][1:]]])
    assert 'Second body.' in rendered(layout.rows[layout.anchors[references['[a-b]'][1:]]])

