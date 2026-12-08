"""Task-list postprocessing preserves release semantics without parent rescans."""
import copy
import random

import pytest
from markdown_it import MarkdownIt
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

import mdbm as m


def reference_parser():
    return (MarkdownIt('commonmark',{'html':False,'maxNesting':32})
            .enable(['table','strikethrough']).use(footnote_plugin)
            .use(tasklists_plugin,enabled=True))


@pytest.mark.parametrize('source',[
    '- [ ] Open\n- [x] Done\n- [X] Also done\n',
    '1. [ ] Ordered\n2. [x] Done\n\n   A paragraph.\n',
    '- [ ] Parent\n  - [x] Child\n    - [ ] Grandchild\n- [ ] Sibling\n',
    '> - [x] In a quote\n>   - [ ] Nested\n\n- [ ] Outside\n',
    '[x] Not a list\n\n- \\[x] Escaped\n- [x]no-space\n- [x]\u00a0not-GFM-space\n',
    '- [x] **bold** [link](https://example.org)\n- [ ] `code` and ~~strike~~\n',
    '- [ ] First line\n  second line\n\n  Another paragraph.\n',
    'A note[^n].\n\n[^n]: - [x] A note task\n\n    - [ ] Another\n',
])
def test_tasklist_preview_matches_release_plugin(monkeypatch,source):
    expected=m.MarkdownEngine().parse(source,19)
    actual_tokens=m.MarkdownEngine.parser().parse(source)
    with monkeypatch.context() as patch:
        patch.setattr(m.MarkdownEngine,'parser',staticmethod(reference_parser))
        reference=m.MarkdownEngine().parse(source,19)
    assert expected==reference
    reference_tokens=reference_parser().parse(source)
    assert [(token.type,token.level,token.attrs) for token in actual_tokens]==[
        (token.type,token.level,token.attrs) for token in reference_tokens]


def test_seeded_nested_tasklist_rendering_matches_reference(monkeypatch):
    rng=random.Random(854)
    for _ in range(30):
        lines=[]
        for index in range(40):
            indent='  '*rng.randrange(4)
            marker=rng.choice(('[ ]','[x]','[X]','\\[x]','ordinary'))
            lines.append(indent+'- '+marker+' item '+str(index))
        source='\n'.join(lines)
        candidate=m.MarkdownEngine().parse(source)
        with monkeypatch.context() as patch:
            patch.setattr(m.MarkdownEngine,'parser',staticmethod(reference_parser))
            reference=m.MarkdownEngine().parse(source)
        assert candidate==reference


def test_tasklist_postprocessing_observes_cancellation():
    parser=m.MarkdownEngine.parser(); reached=[]
    parser.core.ruler.before('github-tasklists','arm-test-cancellation',
        lambda state:state.env.update(mdbm_cancelled=lambda:True))
    parser.core.ruler.after('github-tasklists','postprocessing-finished',lambda state:reached.append(True))
    with pytest.raises(m.CancelledWork): parser.parse('- [ ] task\n'*2000)
    assert not reached


def test_tasklist_empty_or_unmatched_inline_is_left_unchanged():
    from types import SimpleNamespace
    token=m.MarkdownToken('inline','',0); token.content='[x] text'; token.children=[]
    state=SimpleNamespace(tokens=[token],env={})
    before=copy.deepcopy(token)
    m.MarkdownEngine.tasklists(state)
    assert token==before


@pytest.mark.parametrize('marker',['[ ]','[x]','[X]'])
@pytest.mark.parametrize('separator',['\t','\n  ','\v','\f'])
def test_valid_task_whitespace_cannot_erase_the_checkbox(marker,separator):
    source='- '+marker+separator+'body'
    parsed=m.MarkdownEngine().parse(source)
    layout=m.make_preview_layout(parsed,40)
    visible='\n'.join(''.join(span.text for span in row.spans) for row in layout.rows)
    assert ('[ ]' if marker=='[ ]' else '[x]') in visible
    assert 'body' in visible
    assert not any(c in visible for c in ('\v','\f','\t'))
