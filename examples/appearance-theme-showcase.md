# Appearance themes

Six themes with static or animated borders. Select one with the Theme menu or launch MDBM with its ID:

```sh
python mdbm.py --theme botanical-ledger examples/appearance-theme-showcase.md
```

| Theme ID | Base colours | Decoration |
| --- | --- | --- |
| `botanical-ledger` | Cream, green, copper | Static leaf motifs |
| `tidal-observatory` | Navy, turquoise, coral | Moving bands and buoys, 18 s cycle |
| `ember-foundry` | Brown, ivory, copper | Rivets and sparks, 16 s cycle |
| `polar-blueprint` | White, blue, violet | Static drafting grid |
| `velvet-nocturne` | Plum, gold, lilac | Diamonds and stars, 28 s cycle |
| `desert-cartography` | Sand, brown, terracotta | Static contour lines and compass marks |

To set a startup theme, edit `theme` in `[appearance]` in `mdbm.conf`. A restored session may override it; use `--no-restore` to start without the saved session.

Large motifs hide at 90 columns or fewer, with further reductions below 60. High contrast removes optional decoration. Reduced or disabled motion stops animation. Background grain appears only in immersive mode. Margin sizes are configurable.

## Text sample

**Bold**, *italic*, ~~strikethrough~~ and a [local link](tour.md).

> A quoted paragraph.

| Field | Value |
| --- | --- |
| Status | Ready |
| Width | 24 mm |

```python
width_mm = 24
print(f"Width: {width_mm} mm")
```

[Gallery](../docs/screenshots/appearance/gallery.html). Regenerate with `python tests/render_appearance_gallery.py` (Pillow required).
