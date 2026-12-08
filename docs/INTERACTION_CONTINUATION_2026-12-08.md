# Interaction and Markdown continuation — 8 December 2026

## Long-line navigation and composition

The editor previously enumerated every grapheme before a horizontally scrolled
viewport on every frame. Caret movement, pointer hit testing and previous-word
navigation also repeated scans of the hidden source prefix. A 500,000-character
printable ASCII line could therefore spend about a second composing an 80×24
headless frame even though only a few dozen source characters were visible.

Printable ASCII now uses direct cell/source offsets and paints only the visible
slice. ASCII caret movement uses source offsets, including tabs and retained
controls, while tabs, wide glyphs, combining text and control replacements still
use the existing cell-aware display path for rendering and hit testing. Previous
word uses a reverse search instead of materializing all preceding word matches.
No document content, save policy or Unicode replacement policy changes.

Vertical movement still retains a preferred column across short lines. Clicking
or otherwise positioning the caret, finding/selecting text, and nonvertical
movement now clear that preference, so a later Up/Down does not jump back to a
column from an unrelated earlier movement.

## Heading navigation

Heading identifiers now reserve generated suffixes as well as literal names.
For example, headings `A`, `A`, `A-1` receive `a`, `a-1`, `a-1-1`. Previously,
the last two shared an anchor and the last one silently replaced the earlier
preview destination. Both orderings and repeated literal suffixes are covered.
Contents titles and identifiers exclude generated quote/list decoration while
the preview keeps that decoration.

## Reproducible measurements

Run `python tests/measure_long_lines.py`. To compare an earlier runtime, extract
it with `git show <commit>:mdbm.py` and pass its path using `--module`. The probe
records the runtime SHA-256, platform, Python version, sample count and timings.

The retained baseline is runtime SHA-256
`a1c4e567495b7797c9c502f603385df8b2d166553109fa003d06652e53409456`
from integration base `44d82fa` (current main plus PR #8). The first corrected
checkpoint measured runtime SHA-256
`5d90c183c1135a3f5065de838faaeee95c3f311de3a6493e91f64d9f4ae06edc`.
The two JSON records in `docs/verification/long-line-*-2026-12-08.json` identify
their exact sources independently of later integration changes.

| Operation, 500,000 characters | Baseline median | Corrected median |
| --- | ---: | ---: |
| Position caret near line end | 152.909 ms | 0.001 ms |
| Move left one grapheme | 334.487 ms | 0.002 ms |
| Resolve a pointer cell near line end | 869.632 ms | 0.431 ms |
| Compose the 80×24 workspace | 974.151 ms | 4.011 ms |
| Move to previous word | 181.716 ms | 0.007 ms |

Five samples were measured per operation/size on Linux, Python 3.12.16. These
are diagnostic measurements in a shared execution environment, not a timing
gate, physical-terminal latency, Windows qualification or a guarantee for
non-ASCII long lines. Unicode/tabs retain the conservative full scan. Source
edits still rebuild the compact line index and require fresh Markdown parsing.

## Regression coverage

The first implementation checkpoint passed 332 targeted tests across core
editing, interactions, documents, tabs, Markdown and long-line regressions.
Coverage checks visible selection/newline painting after a 500,000-character
prefix, source offsets through tabs/wide/combining/control cells, unchanged
word-navigation semantics, grapheme-safe delete/undo, vertical-column behavior,
and independently navigable heading anchors. Deterministic operation-count
checks establish that the fast paths do not enumerate hidden ASCII graphemes;
wall-clock timings are deliberately not used as pass/fail tests.

This is source-engineering evidence. It does not replace the repository's
native terminal/accessibility acceptance or authorize release/merge.
