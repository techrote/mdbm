"""Resolved high-contrast content must survive palette overrides and quantization."""
import copy
import pytest
import mdbm as m


@pytest.fixture(scope='module')
def themes():
    catalog=m.ThemeCatalog([m.APP_DIR/'themes'])
    assert not catalog.diagnostics
    return list(catalog.compiled.values())


@pytest.mark.parametrize('depth',['truecolour','256','16'])
def test_high_contrast_content_roles_meet_reference_palette_target(themes,depth):
    for theme in themes:
        styles=m.ThemePainter(theme).resolve(m.VisualContext(100,30,depth,high_contrast=True))[0]
        for role in m.BASE_STYLES:
            ink=styles[role]
            assert ink.fg and ink.bg=='#000000' and not ink.dim,(theme.id,role,ink)
            assert m.contrast_ratio(m.quantize(ink.fg,depth),m.quantize(ink.bg,depth))>=7,(theme.id,role,ink)


def test_literal_and_inherited_style_colours_cannot_bypass_high_contrast():
    data=copy.deepcopy(m.MINIMAL_THEME)
    data['styles']['custom']={'fg':'#111111','bg':'#101010','dim':True,'italic':True}
    data['styles']['text']={'extends':'custom'}
    data['styles']['link']={'fg':'#111111','bg':'#ffffff','underline':True}
    theme=m.ThemeCompiler().compile(data); painter=m.ThemePainter(theme)
    normal=painter.resolve(m.VisualContext(80,24))[0]
    accessible=painter.resolve(m.VisualContext(80,24,high_contrast=True))[0]
    assert normal['text'].fg=='#111111' and normal['text'].dim
    assert accessible['text'].fg=='#ffffff' and accessible['text'].bg=='#000000'
    assert accessible['text'].italic and not accessible['text'].dim
    assert accessible['link'].underline and accessible['link'].fg=='#ffffff'
    # Disabling the preference restores the original resolved styles.
    assert painter.resolve(m.VisualContext(80,24))[0]==normal


def test_contrast_reference_values_and_symmetric_comparison():
    assert m.relative_luminance('#000000')==0
    assert m.relative_luminance('#ffffff')==pytest.approx(1)
    assert m.contrast_ratio('#ffffff','#000000')==pytest.approx(21)
    assert m.contrast_ratio('#777777','#777777')==1
    assert m.contrast_ratio('#123456','#abcdef')==m.contrast_ratio('#abcdef','#123456')


def test_monochrome_high_contrast_preserves_semantic_emphasis_without_colour():
    painter=m.ThemePainter(m.ThemeCompiler().compile(m.MINIMAL_THEME))
    styles=painter.resolve(m.VisualContext(80,24,'mono',high_contrast=True))[0]
    assert styles['heading'].bold and styles['link'].underline
    assert all('fg:' not in ink.ptk('mono') and 'bg:' not in ink.ptk('mono') for ink in styles.values())
