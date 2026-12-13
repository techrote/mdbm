# Solid relief themes

Six static themes use fitted frames with 32 paired foreground/background tones. The same light direction is used for the outer frame, tile borders and dividers.

| Theme ID | Material |
| --- | --- |
| `intaglio-bronze` | Bronze, rounded rims and machined grooves |
| `intaglio-gunmetal` | Steel, stepped edges and cut channels |
| `reliquary-amethyst` | Purple facets and dark recesses |
| `reliquary-basalt` | Rounded stone, pores and chisel marks |
| `monolith-glacial` | Slanted ice planes and fractures |
| `monolith-aurora` | Rounded aquamarine surfaces and grooves |

```sh
python mdbm.py --theme intaglio-bronze examples/solid-relief-showcase.md
```

The 144 × 58 reference layout shows the full frames. They adapt to resizing and tile arrangement. Below 60 columns or in high contrast mode, decoration is suppressed. Truecolour retains the original gradients; ANSI-256, ANSI-16 and monochrome reduce detail. ASCII mode substitutes extended glyphs with `#`.

## Rendering

Four art atlases describe the outer frame, tile frame and two divider orientations. Nine-slice sampling preserves corners and fits edges to the current dimensions. Both sides of a divider sample the same surface. Seven layers form the artwork. The compositor clips decoration to the available frame cells; it cannot cover document text or controls.

The generator calculates shading, shadows and highlights, then writes static theme data. MDBM does not run the generator at startup.

## Gallery and tools

[Gallery](../docs/screenshots/solid-relief/gallery.html) · [Scale comparison](../docs/screenshots/solid-relief/squint-review.png)

The comparison includes full views, details and grayscale crops to check shading. The grayscale crop is not a monochrome terminal simulation.

`python tests/build_solid_relief_themes.py` regenerates the six theme files. `python tests/render_solid_relief_gallery.py` renders previews. Both require Pillow. Regeneration overwrites the generated themes.
