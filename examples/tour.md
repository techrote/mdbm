# MDBM quick start

Open a file with **Ctrl+O**, create one with **Ctrl+N**, or press **F1** for the keyboard guide.

## Tiles

| Tile | Purpose |
| --- | --- |
| Filesystem | Browse files in the workspace |
| Contents | Navigate headings |
| Edit | Edit Markdown source |
| View | Read the formatted preview |

## Try the controls

- [x] Open this document.
- [ ] Click Edit and add a line.
- [ ] Choose a theme; press Escape to cancel the preview.
- [ ] Resize a tile by dragging a divider. Escape cancels.

## Markdown examples

**Bold**, *italic*, ~~strikethrough~~ and a [link to the workspace guide](continuation-tour.md).

> This is a block quote.

```python
from pathlib import Path

print(Path.cwd())
```

### Navigation

Click text in View to show its source in Edit. Select a heading in Contents to jump to that section. [Return to top](#mdbm-quick-start).

UTF-8 examples: café, é, 界. Some emoji may display as replacement cells; the source is retained.

## Links and footnotes

External links require confirmation before opening in the browser. HTML is displayed as text; viewing a code block does not run it.

This sentence has a footnote.[^note]

[^note]: MDBM supports CommonMark and the installed Markdown extensions, including tables and task lists.
