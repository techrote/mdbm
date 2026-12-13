# ASCII relief themes

Three static designs use printable ASCII characters for their artwork.

| Theme ID | Header | Drawing |
| --- | --- | --- |
| `iron-intaglio` | FORGE | Machined plate, raised letters, concentric boss |
| `obsidian-reliquary` | VOID | Pointed arches, stone columns, faceted seal |
| `glacier-monolith` | ICE | Angled ice planes, fractures and inset letters |

```sh
python mdbm.py --theme iron-intaglio examples/sculpted-ascii-showcase.md
```

A terminal of about 140 × 58 cells shows the full drawings. The theme requests eight extra top-margin rows (twelve with the default configuration). The main drawing hides below 120 columns and outer decoration hides below 60. Short terminals may crop the header.

Each theme uses 34 layers. Character families distinguish outlines, face shading, hatching, recesses and highlights. Offset contours form shadows. ASCII mode retains the drawings, monochrome omits colour-dependent shadows, and high contrast removes the outer drawing.

[Plain ASCII drawings](relief-studies.nfo) · [Gallery](../docs/screenshots/relief/gallery.html)

Regenerate previews with `python tests/render_relief_gallery.py` (Pillow required).
