# MDBM workspace gallery

These are captures of the actual controller and composed cells at the merged runtime. The renderer uses DejaVu Sans Mono and reference terminal palettes; the GitHub scenes use an offline Contents API fixture. A static frame can show a motion setting, not its time-dependent behavior. No native GUI-terminal acceptance is implied.

Reproduce with `python tests/render_current_gallery.py` after installing the declared runtime dependencies and Pillow on a system with DejaVu Sans Mono. Each PNG has a matching text capture; the [manifest](manifest.json) identifies source and image hashes.

## Workspace and layout

![Reading and editing together](hero.png)

| Capture | Text |
| --- | --- |
| [Reading and editing together](hero.png) | [cells](hero.txt) |
| [Default workspace](layout-default.png) | [cells](layout-default.txt) |
| [Writing workspace](layout-writing.png) | [cells](layout-writing.txt) |
| [Reading workspace](layout-reading.png) | [cells](layout-reading.txt) |
| [Review workspace](layout-review.png) | [cells](layout-review.txt) |
| [Built-in and saved workspace presets](workspace-presets.png) | [cells](workspace-presets.txt) |
| [Maximized preview](maximize-view.png) | [cells](maximize-view.txt) |
| [Compact reading layout](compact-reading.png) | [cells](compact-reading.txt) |

## Editing and navigation

![Source selection in the Review workspace](source-selection.png)

| Capture | Text |
| --- | --- |
| [Source selection in the Review workspace](source-selection.png) | [cells](source-selection.txt) |
| [Switch among open tabs](document-switcher.png) | [cells](document-switcher.txt) |
| [Search across open documents](search-open-documents.png) | [cells](search-open-documents.txt) |
| [Both changed documents saved](save-all.png) | [cells](save-all.txt) |
| [Find and replace](replace.png) | [cells](replace.txt) |
| [Review the replacement and Undo availability](replace-confirm.png) | [cells](replace-confirm.txt) |
| [Filter commands by name](command-palette.png) | [cells](command-palette.txt) |
| [Filter the document outline](contents-filter.png) | [cells](contents-filter.txt) |
| [Navigate to a heading in the preview](heading-navigation.png) | [cells](heading-navigation.txt) |
| [Caret at the far end of a long Unicode line](long-line.png) | [cells](long-line.txt) |
| [Oversized preview keeps source editable](preview-budget.png) | [cells](preview-budget.txt) |

## Appearance

![Preview and select a theme](theme-picker.png)

| Capture | Text |
| --- | --- |
| [Preview and select a theme](theme-picker.png) | [cells](theme-picker.txt) |
| [Live appearance and accessibility settings](appearance-controls.png) | [cells](appearance-controls.txt) |
| [Changed preferences before Apply](appearance-preview.png) | [cells](appearance-preview.txt) |
| [High contrast applied](high-contrast.png) | [cells](high-contrast.txt) |
| [ASCII display](ascii.png) | [cells](ascii.txt) |
| [Colour depth 256](colour-256.png) | [cells](colour-256.txt) |
| [Colour depth 16](colour-16.png) | [cells](colour-16.txt) |
| [Colour depth mono](colour-mono.png) | [cells](colour-mono.txt) |
| [Truecolour display](colour-truecolour.png) | [cells](colour-truecolour.txt) |
| [Motion intensity reduced](motion-reduced.png) | [cells](motion-reduced.txt) |
| [Motion intensity normal](motion-normal.png) | [cells](motion-normal.txt) |
| [Motion intensity high](motion-high.png) | [cells](motion-high.txt) |
| [Motion intensity off](motion-off.png) | [cells](motion-off.txt) |
| [Decorative theme with behind-content art](decorative-theme.png) | [cells](decorative-theme.txt) |
| [Outer spacing: 0 cells](spacing-0.png) | [cells](spacing-0.txt) |
| [Outer spacing: 2 cells](spacing-2.png) | [cells](spacing-2.txt) |
| [Outer spacing: 4 cells](spacing-4.png) | [cells](spacing-4.txt) |

## GitHub documents

![Open a GitHub Markdown URL](github-url.png)

| Capture | Text |
| --- | --- |
| [Open a GitHub Markdown URL](github-url.png) | [cells](github-url.txt) |
| [Public repository index and expanded tree (offline fixture)](github-repository.png) | [cells](github-repository.txt) |
| [Read-only GitHub Markdown (offline fixture)](github-readonly.png) | [cells](github-readonly.txt) |
| [Remote document actions and disabled writes](github-file-menu.png) | [cells](github-file-menu.txt) |
| [Relative Markdown link opens another remote tab](github-relative-link.png) | [cells](github-relative-link.txt) |
| [Refresh remote document](github-refresh.png) | [cells](github-refresh.txt) |
| [Refresh failure falls back to stale cached content](github-offline.png) | [cells](github-offline.txt) |
| [Editable local copy with ordinary Save As](github-local-copy.png) | [cells](github-local-copy.txt) |

## Recovery and safe exit

![Retained snapshots and storage inventory](recovery-inventory.png)

| Capture | Text |
| --- | --- |
| [Retained snapshots and storage inventory](recovery-inventory.png) | [cells](recovery-inventory.txt) |
| [Inspect a snapshot before restoring or discarding](recovery-inspect.png) | [cells](recovery-inspect.txt) |
| [Restored unsaved text, with source file unchanged](recovery-restored.png) | [cells](recovery-restored.txt) |
| [Discard a retained archive without touching source files](recovery-discarded.png) | [cells](recovery-discarded.txt) |
| [Unsaved changes at compact size](compact-save-guard.png) | [cells](compact-save-guard.txt) |

## Trusted local scripts

![Arguments for an explicitly allowlisted script](script-arguments.png)

| Capture | Text |
| --- | --- |
| [Arguments for an explicitly allowlisted script](script-arguments.png) | [cells](script-arguments.txt) |
| [Confirm trusted code before running](script-confirm.png) | [cells](script-confirm.txt) |
| [Actual captured output from a trusted local script](script-output.png) | [cells](script-output.txt) |
| [A running script exposes cancellation](script-running.png) | [cells](script-running.txt) |
| [Cancelled invocation after process cleanup](script-cancelled.png) | [cells](script-cancelled.txt) |

