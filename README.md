# mdbm

A terminal Markdown editor with live preview, document tabs, a file browser and heading navigation. Files are UTF-8 text.

![MDBM in the Review workspace, using Polar Blueprint](docs/screenshots/current/hero.png)

## Run MDBM

**Browser:** [Open MDBM Web](https://techrote.github.io/mdbm/). Import files, edit browser-local copies and download your work. The web alpha uses the desktop Python editor and themes through WebAssembly. Native scripts, system trash and desktop recovery are unavailable.

**Windows:** [Download the portable x64 build](https://github.com/techrote/mdbm/actions/runs/49071192906/artifacts/16658657780) from the desktop CI run (GitHub sign-in may be required). Extract the whole `MDBM` folder and open `0Start.cmd`. Python and the required libraries are included.

For a source checkout or ZIP, install Python 3.11 or newer, run `1Setup.cmd` once, then `0Start.cmd`.

**Linux and macOS:** from the source directory:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./start.sh examples/continuation-tour.md
```

Pass a Markdown file or directory to the launcher to open it directly. With no argument, MDBM offers your previous session or opens its welcome page. The [workspace tour](examples/continuation-tour.md) lists the controls.

## Work with several documents

Open up to 32 files or unsaved drafts. Each tab remembers its selection, cursor, undo history and reading position. Use the document picker to find a tab by name or path, search across open buffers (including unsaved text), or save all changed documents.

![Searching two open documents](docs/screenshots/current/search-open-documents.png)

The preview understands CommonMark, tables, checklists, footnotes, links and fenced code. Click the preview to find the corresponding source, or follow a heading from Contents. Parsing and file work run in the background during an interactive session. Large previews have limits; the source remains editable if the preview cannot be produced.

## Read GitHub documentation

Open a public repository or Markdown URL without cloning it. Use the Filesystem tile to browse folders and open other Markdown files. Relative Markdown links and headings work inside MDBM, and cached documents can remain available offline.

![Browsing an expanded GitHub repository tree](docs/screenshots/current/github-repository.png)

Remote tabs are read-only. **File → Create editable local copy** opens a separate draft that you can edit and save on disk. It never writes back to GitHub. Public repositories only; API limits apply.

```sh
./start.sh https://github.com/techrote/mdbm
```

The same URL can be entered with **Ctrl+O** or **File → Open GitHub Markdown URL**.

## Arrange the workspace

Choose Default, Writing, Reading or Review from the Tile menu, or save a layout of your own. Maximize a tile with **Alt+M** and press it again to return to the previous split. Small terminals show one focused tile at a time.

![Reading layout](docs/screenshots/current/layout-reading.png)

Choose static or animated themes. Themes are TOML data, not code. The appearance panel lets you preview colour depth, ASCII display, high contrast, motion, spacing and behind-content artwork before applying the changes.

![Appearance settings with live preview](docs/screenshots/current/appearance-controls.png)

See the [theme catalogue](docs/THEME_CATALOG.md) and the [current screenshot gallery](docs/screenshots/current/README.md) for the layouts, colour modes, accessibility controls and more.

## Saving and recovery

MDBM checks for conflicting disk changes before saving. Unsaved work has a separate recovery store; inspect, restore or discard retained snapshots through the File menu. Restoring a draft does not overwrite the original file.

![Inspecting a retained draft before restoring or discarding it](docs/screenshots/current/recovery-inspect.png)

On desktop, the script allowlist specifies which local Python scripts may run. MDBM asks before running them, displays their output and lets you cancel an invocation. This is not a sandbox; scripts run with your permissions. Documents and themes cannot start them.

## Shortcuts

| Action | Keys |
| --- | --- |
| Open / New / Save / Save As | Ctrl+O / Ctrl+N / Ctrl+S / F4 |
| Switch document | Ctrl+B |
| Command palette | Ctrl+P |
| Find / Replace | Ctrl+F / F6 |
| Focus a tile / maximize | Alt+1…4 / Alt+M |
| Restore all tiles | Ctrl+T |
| Guide / Quit | F1 / Ctrl+Q |

## More information

- [Screenshot gallery](docs/screenshots/current/README.md) — captures from the merged application, with a reproducible renderer and visible cell text.
- [Reference guide](docs/USER_GUIDE.md) — installation, input, Markdown, recovery, scripts and configuration.
- [Theme catalogue](docs/THEME_CATALOG.md) · [Configuration](docs/CONFIG_FILE_SPEC.md) · [Theme format](docs/THEME_FILE_SPEC.md)
- [Test and acceptance plan](docs/TEST_AND_ACCEPTANCE_PLAN.md) · [Security model](docs/SECURITY_MODEL.md)

MDBM is currently **1.0.0a5**. The [merged runtime passed the five-platform regression and packaging matrix](https://github.com/techrote/mdbm/actions/runs/49071192906). The portable build is an alpha, not a tagged release. Physical terminal compatibility and accessibility still need wider testing; use copies of important documents while evaluating it.

Screenshots are rendered from MDBM's actual terminal cell buffers using DejaVu Sans Mono and reference colour palettes. The GitHub examples use an offline Contents API fixture. They are not photographs of a particular terminal emulator.
