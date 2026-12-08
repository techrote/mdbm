# A short MDBM workspace tour

Open this file in MDBM, then try the reading, editing and recovery controls at
your own pace. **F1** opens the guide and **Ctrl+P** finds commands by name.

## Read and move around

Use the Contents tile to jump between the headings on this page. Click ordinary
text in View to reveal its source in Edit. A selection you already made in Edit
stays selected when you follow that source location.

Try narrowing the terminal. Compact layouts show one focused tile at a time;
**Alt+1**, **Alt+2**, **Alt+3** and **Alt+4** focus Filesystem, Contents, Edit and
View. **Ctrl+T** restores hidden tiles. **Alt+M** maximizes the current tile and
restores the previous arrangement on the next press.

The [original tour](tour.md) opens as another document in the same workspace.
Scroll this page, open that link, then use **Ctrl+B** to return here. Each tab
keeps its own source position, reading position and undo history.

## Make a working copy

Use **F4** for Save As and choose a new filename inside the workspace, such as
`my-continuation-tour.md`. Edit the copy if you want to keep this example intact.

Type a short note in Edit, then try **Ctrl+Z** and **Ctrl+Y**. Double-click a
word or drag a selection. A second document cannot reuse a drag anchor from the
first one. Resize while the source caret is visible and continue typing.

**Ctrl+F** finds literal text. **F3** and **F7** move forward and backward through
matches; **F6** opens Replace. **Ctrl+G** accepts a line number or `line:column`.
The command palette also offers **Search open documents** for text in every
open tab, including unsaved drafts.

Save with **Ctrl+S**. If you keep typing during a save, the submitted text is
saved and the newer changes stay marked as unsaved. **Save all changed
documents** is available in the File menu and command palette.

## Preview a small checklist

Edit the markers in the source and watch the preview:

- [x] Open the guide or command palette.
- [ ] Visit another document and return to this reading position.
- [ ] Try a new workspace arrangement.
  - [ ] Choose Reading, Writing or Review from the Tile menu.
  - [ ] Cancel a preview to keep the previous arrangement.
- [ ] Save a working copy.

Tables, code and quotations can share the page:

| Intent | Route |
| --- | --- |
| Read with fewer controls | Tile → Choose workspace preset → Reading |
| Compare source and preview | Tile → Choose workspace preset → Review |
| Find any command | Ctrl+P |
| See all open documents | Ctrl+B |

```python
message = "Text stays text in a Markdown preview."
print(message)
```

> Code fences are styled source. Viewing this page does not execute them.

## Links and notes

A bare URL with balanced parentheses keeps its full destination:
https://en.wikipedia.org/wiki/Function_(mathematics).

This [linked image placeholder](https://github.com/techrote/mdbm) can also be
written as a badge: [![MDBM repository](badge-example.svg)](https://github.com/techrote/mdbm).
No image is downloaded. External web links ask before opening a browser.

Here is a footnote reference.[^review] You can follow it to the note and return
through its backlink. The authored heading below deliberately has a similar
name to an internal footnote destination, so both links have somewhere to go.

### fn-1

This is an ordinary authored heading. [This link](#fn-1) returns here.

[^review]: A note can start with a paragraph, heading, list, table or code fence.
    The preview keeps its source location and its own navigation destination.

## Read a public GitHub document

Choose **File → Open GitHub Markdown URL** and enter:

```text
https://github.com/techrote/mdbm/blob/main/README.md
```

The remote tab is labelled **READ ONLY**. Its repository folders appear in
Filesystem, and Markdown links can open related documents inside MDBM. **F5**
refreshes the current remote document. Available cached content can still be
read when a refresh cannot reach GitHub.

To work with the text locally, choose **File → Create editable local copy**.
The copy opens as a separate unsaved tab; the remote original remains available.
Use Save As to choose a local filename. This does not publish changes to GitHub.

## Choose a comfortable appearance

Open **Theme → Appearance and accessibility**. Preview high contrast, reduced
or disabled motion, ASCII rendering and the available colour depths. Apply
keeps the choices; Cancel restores them. The **Quiet Study** theme is a static
option for reading and writing.

Use the small layout or appearance dialogs with the keyboard as well as the
mouse. If a long dialog scrolls, its selected row stays reachable. The command
palette remains an alternative route to the same workspace commands.

## Finish the session deliberately

Open **Recovery inventory** from the command palette to inspect retained drafts.
Restore and Discard are explicit choices. A cancelled inventory read cannot
replace a newer dialog or document choice.

When you are ready to leave, press **Ctrl+Q**. Save commits changed text, Discard
leaves the existing file bytes alone, and Cancel returns to the workspace. If a
save encounters an error, the buffer stays unsaved so that you can choose what
to do next.
