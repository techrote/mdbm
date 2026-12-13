# Workspace guide

Press **F1** for the keyboard guide or **Ctrl+P** to search commands.

## Navigation and layout

- Select a heading in Contents to jump to it. Click text in View to show its source in Edit.
- Alt+1, Alt+2, Alt+3 and Alt+4 focus Filesystem, Contents, Edit and View.
- Ctrl+T restores hidden tiles. Alt+M maximizes or restores the current tile.
- Use Tile → Workspace presets to select Default, Writing, Reading or Review. Enter applies the selection; Escape cancels.

Open the [quick start](tour.md) in a second tab. Use Ctrl+B to switch back. Each tab retains its cursor, reading position, selection and undo history.

## Editing and saving

Press **F4** (Save As) and save a copy as `my-notes.md` before editing the example.

| Action | Key |
| --- | --- |
| Find text | Ctrl+F |
| Next / previous match | F3 / F7 |
| Replace | F6 |
| Go to line or line:column | Ctrl+G |
| Undo / redo | Ctrl+Z / Ctrl+Y |
| Save | Ctrl+S |

Double-click a word to select it or drag to select a range. Use Navigate → Search open documents to search all tabs, including unsaved text. File → Save all changed documents saves them in tab order. Cancelling or failing a save stops the batch; successful earlier saves are retained.

## Markdown

- [x] Open the guide.
- [ ] Make a working copy.
  - [ ] Edit the copy.
  - [ ] Save it.

| Part | Quantity |
| --- | ---: |
| Bracket | 2 |
| M3 screw | 4 |

```python
for part in ("bracket", "screw"):
    print(part)
```

> Code blocks display source code; they do not execute it.

## Links and footnotes

A URL containing parentheses: https://en.wikipedia.org/wiki/Function_(mathematics).

A [linked image placeholder](https://github.com/techrote/mdbm): [![MDBM repository](badge-example.svg)](https://github.com/techrote/mdbm). The preview does not download images.

This sentence has a footnote.[^review] Follow its link and use the backlink to return.

### fn-1

This heading has its own link, separate from the footnote. [Return here](#fn-1).

[^review]: Footnotes can contain paragraphs, headings, lists, tables and code blocks.

## GitHub documents

Choose File → Open GitHub Markdown URL and enter:

```text
https://github.com/techrote/mdbm/blob/main/README.md
```

The tab is read-only. Browse repository folders in Filesystem, follow links to other Markdown documents, or press F5 to refresh. Available cached content can still be read when GitHub is unreachable.

File → Create editable local copy opens a separate unsaved tab. Save As writes that copy locally, not to GitHub.

## Appearance

Choose Theme → Appearance and accessibility to preview colour depth, ASCII display, high contrast, motion and spacing. Apply saves the selection; Cancel restores the previous settings. Quiet Study is a static theme.

## Recovery and exit

On desktop, use Recovery inventory in the command palette to inspect, restore or discard saved drafts. Restore loads the text without overwriting the original file.

Ctrl+Q quits. If there are unsaved changes, Save writes the document, Discard leaves the existing file unchanged, and Cancel returns to the editor. If a save fails, the document remains unsaved.

In the browser, Save updates the private browser copy; Download exports the file. Native recovery inventory and script commands are not available there.
