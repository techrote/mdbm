"""URLs keep their source destinations through terminal preview rendering."""
import pytest

import mdbm as m


def spans(text):
    parsed=m.MarkdownEngine().parse(text)
    return [span for block in parsed.blocks for row in (block.spans,*block.cells) for span in row]


@pytest.mark.parametrize('source,url',[
    ('See https://example.org/wiki/Function_(mathematics).',
     'https://example.org/wiki/Function_(mathematics)'),
    ('(https://example.org/a_(b)).','https://example.org/a_(b)'),
    ('https://example.org/?q=(a(b))','https://example.org/?q=(a(b))'),
    ('https://example.org/a_(b)?q=(c(d))!','https://example.org/a_(b)?q=(c(d))'),
    ('https://example.org/a_(b))).','https://example.org/a_(b)'),
    ('See https://example.org/foo.) Next','https://example.org/foo'),
    ('https://example.org/a_(b))+ok','https://example.org/a_(b))+ok'),
    ('https://example.org/plain?!','https://example.org/plain'),
])
def test_bare_urls_keep_balanced_parentheses_and_surrounding_prose(source,url):
    result=spans(source)
    assert [span.link for span in result if span.link]==[url]
    assert ''.join(span.text for span in result)==source


def test_long_trailing_parentheses_are_trimmed_in_one_scan():
    url='https://example.org/path_(part)'
    assert m.bare_url_text(url+')'*100_000+'.')==url


@pytest.mark.parametrize('target',['https://example.org/project','guide.md#install','#overview'])
def test_image_placeholder_inside_link_keeps_the_authored_target(target):
    result=spans('[![Build status](badge.svg)]('+target+')')
    assert len(result)==1
    assert result[0].text=='[image: Build status]'
    assert result[0].role=='link' and result[0].link==target


def test_standalone_image_does_not_become_an_external_link():
    result=spans('![Build status](https://example.org/badge.svg)')
    assert len(result)==1 and result[0].role=='muted' and not result[0].link


def test_linked_image_in_table_remains_a_selectable_preview_link():
    text='| Badge |\n| --- |\n| [![Docs](badge.svg)](guide.md) |'
    layout=m.make_preview_layout(m.MarkdownEngine().parse(text),40)
    assert any(span.link=='guide.md' and span.text=='[image: Docs]'
               for row in layout.rows for span in row.spans)


def test_explicit_links_and_code_keep_their_existing_semantics():
    result=spans('[Exact](<https://example.org/a_(b))>) and `https://example.org/code_(x)`')
    assert [span.link for span in result if span.link]==['https://example.org/a_(b))']
    assert any(span.role=='code' and not span.link for span in result)
