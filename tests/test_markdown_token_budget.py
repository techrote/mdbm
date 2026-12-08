"""Token limits apply while parsing, across blocks and nested inline streams."""
import concurrent.futures

import pytest
from markdown_it import MarkdownIt

import mdbm as m


WARNING='Preview token budget reached; source remains editable.'
LINE_WARNING='Preview source line budget reached; source remains editable.'


@pytest.mark.parametrize('source',[
    '*emphasis* '*1000,
    '# Heading\n\n'*1000,
    'paragraph\n\n'*1000,
    'word '+'*'*10000,
    '![alt '+'*word* '*1000+'](image.svg)',
    '| A | B |\n| --- | --- |\n'+'| *a* | **b** |\n'*1000,
])
@pytest.mark.parametrize('fallback',[False,True])
def test_token_budget_rejects_oversized_parse_with_visible_diagnostic(monkeypatch,source,fallback):
    monkeypatch.setattr(m,'MAX_PARSE_TOKENS',64)
    if fallback: monkeypatch.setattr(m,'HAVE_MDIT_PLUGINS',False)
    parsed=m.MarkdownEngine().parse(source,27)
    assert parsed.generation==27 and parsed.diagnostics==(WARNING,)
    assert not parsed.headings and len(parsed.blocks)==1
    layout=m.make_preview_layout(parsed,80)
    assert ''.join(span.text for span in layout.rows[0].spans)==WARNING
    assert not layout.anchors


def test_budget_is_shared_across_separate_inline_blocks(monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_TOKENS',10)
    engine=m.MarkdownEngine()
    assert not engine.parse('*x*').diagnostics
    assert engine.parse('*x*\n\n*x*').diagnostics==(WARNING,)


def test_task_checkbox_creation_is_part_of_the_budget(monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_TOKENS',20)
    assert not m.MarkdownEngine().parse('- plain\n'*3).diagnostics
    assert m.MarkdownEngine().parse('- [ ] task\n'*3).diagnostics==(WARNING,)


def test_footnote_expansion_is_reserved_before_the_plugin_runs(monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_TOKENS',100)
    parser=m.MarkdownEngine.parser(); phases=[]
    parser.core.ruler.after('inline','inline-finished',lambda state:phases.append('inline'))
    parser.core.ruler.after('footnote_tail','notes-finished',lambda state:phases.append('notes'))
    monkeypatch.setattr(m.MarkdownEngine,'parser',staticmethod(lambda:parser))
    parsed=m.MarkdownEngine().parse(('ref[^n] '*30)+'\n\n[^n]: Note.\n')
    assert parsed.diagnostics==(WARNING,)
    assert phases==['inline']


def test_cancellation_can_interrupt_one_long_delimiter_rule(monkeypatch):
    parser=m.MarkdownEngine.parser(); entered=[]; completed=[]
    parser.core.ruler.before('inline','inline-started',lambda state:entered.append(True))
    parser.core.ruler.after('inline','inline-finished',lambda state:completed.append(True))
    monkeypatch.setattr(m.MarkdownEngine,'parser',staticmethod(lambda:parser))
    with pytest.raises(m.CancelledWork):
        m.MarkdownEngine().parse('word '+'*'*20000,cancelled=lambda:bool(entered))
    assert entered and not completed


def test_budget_failure_does_not_poison_the_next_parse(monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_TOKENS',32)
    engine=m.MarkdownEngine()
    assert engine.parse('*large* '*100).diagnostics==(WARNING,)
    parsed=engine.parse('# Small',9)
    assert not parsed.diagnostics and parsed.generation==9
    assert [(heading.title,heading.slug) for heading in parsed.headings]==[('Small','small')]


def test_budget_is_local_to_each_parser_and_does_not_patch_global_classes(monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_TOKENS',32)
    source='*word* '*100
    def limited(_): return m.MarkdownEngine().parse(source).diagnostics
    def ordinary(_): return len(MarkdownIt('commonmark').parse(source)[1].children)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        bounded=list(pool.map(limited,range(12)))
        unaffected=list(pool.map(ordinary,range(12)))
    assert bounded==[(WARNING,)]*12
    assert all(count>32 for count in unaffected)


def test_budget_diagnostic_keeps_the_authoritative_buffer_editable(workspace,monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_TOKENS',64)
    source='*word* '*1000
    workspace.set_document(m.DocumentModel(source))
    workspace.parse_sync(80)
    assert workspace.parsed.diagnostics==(WARNING,)
    assert workspace.doc.text==source
    workspace.doc.insert('changed ')
    assert workspace.doc.text=='changed '+source
    workspace.doc.undo()
    assert workspace.doc.text==source


@pytest.mark.parametrize('source',['','plain','# Heading','A **bold** word.'])
def test_ordinary_documents_still_parse_under_small_sufficient_budget(monkeypatch,source):
    monkeypatch.setattr(m,'MAX_PARSE_TOKENS',64)
    parsed=m.MarkdownEngine().parse(source)
    assert not parsed.diagnostics


@pytest.mark.parametrize('source',['\n'*64,'\r\n'*64,'\r'*64,'   \n'*64])
def test_source_line_budget_precedes_parser_index_allocation(monkeypatch,source):
    monkeypatch.setattr(m,'MAX_PARSE_LINES',32)
    def forbidden(*args,**kwargs):
        pytest.fail('Oversized line index was allocated before its budget check')
    monkeypatch.setattr(m.MarkdownBlockState,'__init__',forbidden)
    parsed=m.MarkdownEngine().parse(source,11)
    assert parsed.generation==11 and parsed.diagnostics==(LINE_WARNING,)
    assert not parsed.headings and len(parsed.blocks)==1


def test_source_line_budget_has_a_fresh_counter_for_each_document(monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_LINES',4)
    engine=m.MarkdownEngine()
    for _ in range(3):
        assert not engine.parse('# Heading\n\nparagraph\n').diagnostics
    assert engine.parse('# Heading\n\nparagraph\n\n').diagnostics==(LINE_WARNING,)


def test_oversized_newline_source_stops_before_normalization(monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_LINES',32)
    parser=m.MarkdownEngine.parser()
    def forbidden(state):pytest.fail('Oversized source reached parser normalization')
    parser.core.ruler.at('normalize',forbidden)
    monkeypatch.setattr(m.MarkdownEngine,'parser',staticmethod(lambda:parser))
    assert m.MarkdownEngine().parse('\r\n'*32).diagnostics==(LINE_WARNING,)


def test_source_line_budget_counts_newlines_not_unicode_separators(monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_LINES',4)
    parsed=m.MarkdownEngine().parse('a\u2028b\u2029c\v\fd\u0085e')
    assert not parsed.diagnostics


def test_empty_source_needs_no_line_index_even_with_zero_budget(monkeypatch):
    monkeypatch.setattr(m,'MAX_PARSE_LINES',0)
    assert not m.MarkdownEngine().parse('').diagnostics
