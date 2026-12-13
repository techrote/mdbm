# mdbm

A terminal Markdown editor with live preview, document tabs, a file browser and heading navigation. Files are UTF-8 text.

![MDBM Review workspace, Quiet Study theme, zero extra padding](docs/screenshots/compact/minimal-quiet-study.png)

Review layout with no extra padding; the one-cell tile borders and divider handles are retained.

## Run MDBM

**Browser:** [Open MDBM Web](https://techrote.github.io/mdbm/). Import files, edit browser-local copies and download your work. The web alpha uses the desktop Python editor and themes through WebAssembly. Native scripts, system trash and desktop recovery are unavailable.

**Windows:** [Download the portable x64 build](https://github.com/techrote/mdbm/actions/runs/49104750461/artifacts/16672228639) from the desktop CI run (GitHub sign-in may be required). This build predates the new compact config files; copy them from the source or use a newer build. Extract the whole `MDBM` folder and open `0Start.cmd`. Python and the required libraries are included.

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

### Minimal borders and padding

Two supplied configurations restrict both user and theme-added decoration without removing the functional tile borders or divider handles:

| Configuration | Outer margin | Extra border, divider and spacer bands |
| --- | --- | --- |
| [`mdbm-minimal.conf`](mdbm-minimal.conf) | 0 cells | 0 cells |
| [`mdbm-tight.conf`](mdbm-tight.conf) | At most 1 cell per side | 0 cells |

```sh
./start.sh --config mdbm-minimal.conf --no-restore examples/bench-notes.md
./start.sh --config mdbm-tight.conf --no-restore --theme polar-blueprint examples/bench-notes.md
```

On Windows, use `0Start.cmd` in place of `./start.sh`. `--no-restore` is optional; it starts without the previous session's layout and appearance settings. The hard margin and band caps still apply when restoring a session. Select Writing, Reading or Review in the Tile menu. The ordinary configuration remains unchanged.

| Writing — zero margin | Reading — one-cell margin |
| --- | --- |
| [![Writing](docs/screenshots/compact/minimal-writing.png)](docs/screenshots/compact/minimal-writing.png) | [![Reading](docs/screenshots/compact/tight-reading.png)](docs/screenshots/compact/tight-reading.png) |

### Themes

Themes define the text, syntax, backgrounds and decorative artwork using TOML data. The same document and layout are shown below with zero extra padding.

| Botanical Ledger | Neon Circuitry |
| --- | --- |
| [![Botanical Ledger](docs/screenshots/compact/minimal-botanical-ledger.png)](docs/screenshots/compact/minimal-botanical-ledger.png) | [![Neon Circuitry](docs/screenshots/compact/minimal-neon-circuitry.png)](docs/screenshots/compact/minimal-neon-circuitry.png) |
| Polar Blueprint | Ember Foundry |
| [![Polar Blueprint](docs/screenshots/compact/minimal-polar-blueprint.png)](docs/screenshots/compact/minimal-polar-blueprint.png) | [![Ember Foundry](docs/screenshots/compact/minimal-ember-foundry.png)](docs/screenshots/compact/minimal-ember-foundry.png) |

The [compact gallery](docs/screenshots/compact/README.md) includes every theme, one-cell variants, narrow terminal layouts and colour-depth comparisons. The [theme catalogue](docs/THEME_CATALOG.md) also shows themes with their full decorative frames, relief artwork and animation.

### Colour depth and accessibility

The appearance panel selects truecolour, ANSI 256-colour, ANSI 16-colour or monochrome output, plus ASCII, high contrast, motion and immersive art. These captures use the same Neon Circuitry theme and one-cell margin; only the colour depth changes.

| Truecolour | 256 colours |
| --- | --- |
| [![Truecolour](docs/screenshots/compact/palette-neon-circuitry-truecolour.png)](docs/screenshots/compact/palette-neon-circuitry-truecolour.png) | [![256 colours](docs/screenshots/compact/palette-neon-circuitry-256.png)](docs/screenshots/compact/palette-neon-circuitry-256.png) |
| 16 colours | Monochrome |
| [![16 colours](docs/screenshots/compact/palette-neon-circuitry-16.png)](docs/screenshots/compact/palette-neon-circuitry-16.png) | [![Monochrome](docs/screenshots/compact/palette-neon-circuitry-mono.png)](docs/screenshots/compact/palette-neon-circuitry-mono.png) |

[Light theme comparison](docs/screenshots/compact/README.md#colour-depth) · [ASCII](docs/screenshots/compact/palette-ascii.png) · [High contrast](docs/screenshots/compact/palette-high-contrast.png) · [Appearance controls](docs/screenshots/current/appearance-controls.png)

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

- [Screenshot galleries: workspace features](docs/screenshots/current/README.md) · [compact layouts, themes and colour depths](docs/screenshots/compact/README.md)
- [Reference guide](docs/USER_GUIDE.md) — installation, input, Markdown, recovery, scripts and configuration.
- [Theme catalogue](docs/THEME_CATALOG.md) · [Configuration](docs/CONFIG_FILE_SPEC.md) · [Theme format](docs/THEME_FILE_SPEC.md)
- [Test and acceptance plan](docs/TEST_AND_ACCEPTANCE_PLAN.md) · [Security model](docs/SECURITY_MODEL.md)

MDBM is currently **1.0.0a5**. The [merged runtime passed the five-platform regression and packaging matrix](https://github.com/techrote/mdbm/actions/runs/49104750461). The portable build is an alpha, not a tagged release. Physical terminal compatibility and accessibility still need wider testing; use copies of important documents while evaluating it.

Screenshots are rendered from MDBM's actual terminal cell buffers using DejaVu Sans Mono and reference colour palettes. The GitHub examples use an offline Contents API fixture. They are not photographs of a particular terminal emulator.
