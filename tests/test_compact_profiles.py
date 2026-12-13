"""The compact configuration caps apply to all themes, including framed ones."""
from pathlib import Path

import pytest
import mdbm as m

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def catalog():
    result = m.ThemeCatalog([ROOT/'themes'])
    assert not result.diagnostics
    assert len(result.compiled) == 1 + len(list((ROOT/'themes').glob('*.theme')))
    return result


@pytest.mark.parametrize('profile,margin', [('minimal', 0), ('tight', 1)])
@pytest.mark.parametrize('size', [(120,44), (80,24), (60,18), (40,12), (16,8)])
def test_compact_profile_caps(catalog, profile, margin, size):
    cfg = m.load_config(ROOT / f'mdbm-{profile}.conf')
    assert not cfg.diagnostics
    assert cfg.get('artspace', 'outer') == [margin]*4
    assert cfg.get('artspace', 'maximum') == [margin]*4
    assert cfg.get('artspace', 'band_maximum') == 0
    for theme in catalog.compiled.values():
        geo = m.solve_geometry(*size, m.LayoutState(), cfg, theme)
        assert geo.band == 0
        assert all(0 <= n <= margin for n in geo.margins)
        if size[0] >= 80 and size[1] >= 24:
            assert geo.margins == (margin,)*4
        assert all(geo.contents[t] == r.inset(1) for t,r in geo.tiles.items())
        assert all(r.w == 1 if axis == 'left_ratio' else r.h == 1
                   for axis,r in geo.dividers.items())
        assert all(r.w*r.h == 0 for slot in ('spacer','divider') for r in geo.slots[slot])
