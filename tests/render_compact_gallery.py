"""Render MDBM's real cell buffers with the shipped compact configurations."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from render_current_gallery import m, save_canvas, ROOT

OUT = ROOT / 'docs/screenshots/compact'
SIZE = (120, 44)
THEMES = ('quiet-study', 'polar-blueprint', 'botanical-ledger', 'neon-circuitry',
          'intaglio-bronze', 'void-cathedral', 'restrained-monochrome', 'tidal-observatory')
DEPTHS = ('truecolour', '256', '16', 'mono')
RECORDS = []


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_geometry(w, margin):
    g = w.geometry
    assert g is not None and g.band == 0
    assert all(0 <= n <= margin for n in g.margins)
    if not g.compact and g.viewport.w >= 80 and g.viewport.h >= 24:
        assert g.margins == (margin,) * 4
    assert all(g.contents[t] == r.inset(1) for t, r in g.tiles.items())
    assert all(r.w == 1 if axis == 'left_ratio' else r.h == 1
               for axis, r in g.dividers.items())
    assert all(r.w * r.h == 0 for slot in ('spacer', 'divider') for r in g.slots[slot])
    assert not w.registry.parity_errors(w.hits)


def workspace(root, profile):
    root.mkdir()
    for file in ('bench-notes.md', 'continuation-tour.md'):
        shutil.copyfile(ROOT / 'examples' / file, root / file)
    cfg = m.load_config(ROOT / f'mdbm-{profile}.conf')
    assert not cfg.diagnostics, cfg.diagnostics
    cfg.data['application']['state_directory'] = str(root / '.mdbm')
    cfg.data['appearance'].update(seed=10841, motion='off')
    cfg.data['capabilities']['colour_depth'] = 'truecolour'
    w = m.Workspace(cfg, path=root/'bench-notes.md', restore=False, persist=False)
    assert not w.catalog.diagnostics, w.catalog.diagnostics
    w.open_path('continuation-tour.md')
    w.activate_document(w.documents[0].id)
    assert w.doc.path.name == 'bench-notes.md'
    w.apply_workspace('review')
    w.clock = 6.0
    w.session_seed = 10841
    return w


def shot(w, profile, filename, caption, layout='review', size=SIZE):
    theme = w.theme.id
    w.frame(*size)
    w.parse_sync(w.preview_width)
    canvas = w.frame(*size)
    verify_geometry(w, 0 if profile == 'minimal' else 1)
    assert w.theme.id == theme, 'Theme fallback during capture'
    assert not canvas.budget_exhausted
    assert not any('Theme isolated' in msg for msg in w.diagnostics)
    png = OUT / (filename + '.png')
    txt = png.with_suffix('.txt')
    save_canvas(canvas, png, w.config.depth)
    txt.write_text(canvas.plain() + '\n', encoding='utf-8')
    config = w.config.data['artspace']
    roles, _, _, _ = w.painter.resolve(w.visual_context(*size))
    role_colours = {}
    for role in ('background', 'text', 'heading', 'code', 'link', 'quote', 'border'):
        ink = roles.get(role)
        if ink is not None:
            role_colours[role] = {key: m.quantize(getattr(ink, key), w.config.depth)
                                  for key in ('fg', 'bg') if getattr(ink, key)}
    RECORDS.append(dict(file=png.name, text=txt.name, caption=caption, profile=profile,
                        layout=layout, theme=theme, depth=w.config.depth,
                        unicode=not w.config.ascii, high_contrast=w.config.get('accessibility','high_contrast'),
                        geometry=list(size), margins=list(w.geometry.margins),
                        configured_artspace=config.copy(), extra_border=w.geometry.band,
                        tile_contents={t.value:[r.x,r.y,r.w,r.h] for t,r in w.geometry.contents.items()},
                        resolved_role_colours=role_colours if w.config.depth != 'mono' else {},
                        sha256=sha(png), text_sha256=sha(txt)))
    print(filename, flush=True)


def main():
    assert m.HAVE_MDIT_PLUGINS, 'Install the declared Markdown extensions'
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='mdbm-compact-') as temporary:
        root = Path(temporary)
        w = workspace(root/'minimal', 'minimal')
        ids = sorted(w.catalog.compiled)
        assert len(ids) == 1 + len(list((ROOT/'themes').glob('*.theme')))
        for tid in ids:
            w.set_theme(tid)
            shot(w, 'minimal', 'minimal-'+tid, w.theme.name)
        w.set_theme('quiet-study')
        w.apply_workspace('writing')
        shot(w, 'minimal', 'minimal-writing', 'Writing with zero extra padding', 'writing')
        w.apply_workspace('default')
        shot(w, 'minimal', 'minimal-default', 'Default layout with zero extra padding', 'default')
        w.apply_workspace('reading')
        shot(w, 'minimal', 'minimal-narrow', 'Reading at 60 × 18', 'reading', (60,18))
        w.github.close()
        w = workspace(root/'tight', 'tight')
        for tid in THEMES:
            w.set_theme(tid)
            shot(w, 'tight', 'tight-'+tid, w.theme.name + ' (one-cell margin)')
        w.set_theme('polar-blueprint'); w.apply_workspace('reading')
        shot(w, 'tight', 'tight-reading', 'Reading with a one-cell margin', 'reading')
        w.apply_workspace('review')
        for tid in ('neon-circuitry', 'polar-blueprint'):
            w.set_theme(tid)
            for depth in DEPTHS:
                w.config.data['capabilities']['colour_depth'] = depth
                shot(w, 'tight', f'palette-{tid}-{depth}', w.theme.name + ' / ' + depth)
        w.config.data['capabilities']['colour_depth'] = 'truecolour'
        w.set_theme('polar-blueprint')
        w.config.data['accessibility']['ascii_only'] = True
        shot(w, 'tight', 'palette-ascii', 'ASCII display')
        w.config.data['accessibility']['ascii_only'] = False
        w.config.data['accessibility']['high_contrast'] = True
        shot(w, 'tight', 'palette-high-contrast', 'High contrast')
        w.github.close()
    assert len(RECORDS) == len(ids) + 3 + len(THEMES) + 1 + 8 + 2
    manifest = dict(runtime_sha256=sha(ROOT/'mdbm.py'), renderer_sha256=sha(Path(__file__)),
                    image_renderer_sha256=sha(ROOT/'tests/render_current_gallery.py'),
                    sample_sha256=sha(ROOT/'examples/bench-notes.md'),
                    profiles={p:sha(ROOT/f'mdbm-{p}.conf') for p in ('minimal','tight')},
                    scenes=RECORDS)
    (OUT/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n', encoding='utf-8')
    by_name = {Path(r['file']).stem:r for r in RECORDS}
    def table(names):
        return '| Capture | Cells |\n| --- | --- |\n' + ''.join(
            f"| [{by_name[n]['caption']}]({n}.png) | [text]({n}.txt) |\n" for n in names)
    sections = [
        '# Compact layouts and themes\n\n',
        'Actual MDBM cell buffers rendered with DejaVu Sans Mono and reference terminal palettes. '
        'All comparisons use the same document and fixed animation time. Terminal fonts and palettes may differ.\n\n',
        'Run `python tests/render_compact_gallery.py` with the declared dependencies, Pillow and DejaVu fonts. '
        'The [manifest](manifest.json) records the runtime, configurations, image and text hashes, resolved colours and geometry.\n\n',
        '## Layouts\n\n![Minimal review layout](minimal-quiet-study.png)\n\n',
        table(['minimal-quiet-study','minimal-writing','minimal-default','minimal-narrow','tight-reading']),
        '\n## All themes at zero outer margin\n\n', table(['minimal-'+tid for tid in ids]),
        '\n## One-cell margin\n\n', table(['tight-'+tid for tid in THEMES]),
        '\n## Colour depth\n\nThe same theme, document and geometry at each depth. Monochrome uses a fixed light-on-dark reference palette.\n\n',
        '| Truecolour | 256 colours | 16 colours | Monochrome |\n| --- | --- | --- | --- |\n',
    ]
    for tid in ('neon-circuitry','polar-blueprint'):
        sections.append('| '+' | '.join(f'[![{tid} {d}](palette-{tid}-{d}.png)](palette-{tid}-{d}.png)' for d in DEPTHS)+' |\n')
    sections += ['\n'+table([f'palette-{tid}-{d}' for tid in ('neon-circuitry','polar-blueprint') for d in DEPTHS]),
                 '\n## Accessibility\n\n',table(['palette-ascii','palette-high-contrast'])]
    (OUT/'README.md').write_text(''.join(sections), encoding='utf-8')
    print(f'{len(RECORDS)} verified captures', flush=True)


if __name__ == '__main__':
    main()
