# Continuation compositor review

These images come from actual MDBM cell buffers, rendered with DejaVu Sans Mono.
They use deterministic local fixtures; the GitHub example is an explicit offline
document model. They do not show a live network request or certify a particular
native terminal's font, palette or input behavior.

The [manifest](manifest.json) records the exact runtime and rendering-script
SHA-256 values, geometry and image hashes. Matching `.txt` files retain the
visible cell text. Reproduce with `python tests/render_continuation_gallery.py`
in a development environment that has the declared runtime dependencies and
the optional Pillow gallery dependency.

## Review workspace

Two local documents, a retained source selection, Contents and source-mapped
View share a 120×40 Review layout in Quiet Study.

![Actual review workspace cells](review-desk.png)

## Editable local copy

The remote original remains in its own tab while a dirty, editable local copy
holds the new text. Save As chooses a local destination.

![Actual editable-local-copy cells](editable-local-copy.png)

## Compact save guard

At 40×12, the unsaved-change confirmation keeps all three actions visible and
selects Cancel by default. Keyboard and pointer target tests accompany this
visual check.

![Actual compact confirmation cells](compact-save-guard.png)

## Oversized preview

The source contains 700,000 delimiter characters. The real parser token budget
produces a readable warning while the source remains available in Edit. The
document is an actual temporary local file, not truncated substitute text.

![Actual preview-budget diagnostic cells](preview-budget.png)
