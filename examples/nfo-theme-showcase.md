# NFO themes

Six ANSI/NFO-inspired designs with block lettering, shading and textured borders. The theme files contain cell data, not raw ANSI sequences or executable code.

| Theme ID | Header | Appearance | Particle cycle |
| --- | --- | --- | --- |
| `rust-bastion` | RUST | Brown metal, copper and orange | 18 s |
| `void-cathedral` | VOID | Purple arches and dark stone | 24 s |
| `acid-overdrive` | ACID | Green metal and hazard stripes | 16 s |
| `cryo-vault` | CRYO | Blue metal and white fracture lines | 22 s |
| `cinder-relic` | CINDER | Dark red stone and bronze | 20 s |
| `static-revenant` | STATIC | Silver lettering and graphite CRT patterns | 14 s |

```sh
python mdbm.py --theme rust-bastion examples/nfo-theme-showcase.md
```

Use a terminal of about 140 × 52 cells to see the full headers. The default configuration reserves ten rows above the workspace. Headers hide below 90 columns; most outer decoration hides below 60. Short terminals or smaller margins can crop the artwork.

Each theme has 22 decorative layers. Five passes form the header lettering: shadow, extrusion, face, highlight and wear. Only the sparse particles animate. Select reduced or disabled motion for a static display. ASCII mode substitutes `#` for block glyphs; monochrome and high contrast simplify the artwork.

## Text sample

**Release:** 1.0.0a5

| Field | Value |
| --- | --- |
| Encoding | UTF-8 |
| Format | Markdown |

```python
print("Build complete")
```

[Gallery](../docs/screenshots/nfo/gallery.html). The images show the compositor at 140 × 52 cells. Regenerate with `python tests/render_nfo_gallery.py` (Pillow required). Terminal fonts affect glyph shape and density.
