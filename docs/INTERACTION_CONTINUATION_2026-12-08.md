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

## Preview row-budget boundary

Preview construction now uses one unpublished sentinel row to distinguish
actual truncation from content that exactly fills the row budget. A fully
fitting document retains its last content row, including tables; previously
that row was replaced by a false truncation warning. When the preview is
truncated, anchors and source mappings only address rows that were actually
published, and the warning does not retain a discarded heading's anchor.
Eleven boundary regressions include zero/tiny budgets, Unicode wrapping,
heading separators and table rows. The combined Markdown/preview/search
selection passed 84 tests after this correction.

## Superseded Markdown parsing

Background parsing now installs observer rules through markdown-it's public
block and inline extension points. They never consume input or change token
classification. Every 64 rule visits checks whether a newer document/generation
has replaced the job; paragraph/table continuation chains participate. Code
highlight conversion also checks cancellation while processing lexer tokens
and lines. Initial parser indexing and individual opaque parser/lexer rules can
still run to their own completion; no hard wall-clock cancellation guarantee is
claimed. Headless parsing without a cancellation callback takes the same parser
route as before.

The deterministic replacement probe submits a new heading at the first block
of an obsolete 40,001-line / 568,890-character source. Across three samples,
replacement delivery fell from median **817.257 ms** to **1.294 ms**. All baseline
samples finished the obsolete block phase; none of the corrected samples did.
The probe excludes initial indexing before that barrier and physical terminal
transport. Run `python tests/measure_parse_cancellation.py`; `--module` accepts
an extracted historical runtime for comparison.

There is a throughput tradeoff: the retained 100,001-line live-frame probe took
20.394 s before and 24.249 s after in this shared-host run. Input-to-composed-frame
p95 was 28.044/27.458 ms, while the maximum initial samples were 455.125/536.734 ms;
width-only reflow still reused the parser once but its maxima remained above one
second. These measurements do **not** establish a general frame-latency improvement
or a fixed slowdown. They expose the cost of allowing current input to supersede
parsing, rather than treating faster replacement as free throughput. The two
`parse-cancellation-*` and two `parse-replacement-*` JSON records preserve exact
runtime hashes and all measurements. The observed benefit is cancellation of
obsolete work, not incremental parsing.

Parser, worker and layout regression selections passed 93 tests; an additional
worker interleaving regression proves that only the new source finishes block
parsing after a replacement request. Semantic comparisons include nested lists,
quotes, reference links, tables, footnotes, literal HTML and highlighted code.

A follow-up isolated the observer-rule overhead with six alternating samples
per runtime/size in one Python process, a non-cancelling callback and no renderer
or worker sleeps. Median direct parse time was 270.924/275.294 ms (+1.6%) for
10,001 lines and 4.110/4.144 s (+0.8%) for 100,001 lines. Large-run samples
overlapped substantially (3.642–4.368 s). The raw comparison is retained as
`parse-cancellation-alternating-2026-12-08.json`. This supports a small dispatch
cost; it does not make the shared-host complete-preview runs directly comparable.

The worker now gives parsing an 8 ms voluntary work slice before a 1 ms yield,
instead of charging newly instrumented tokenization the layout loop's 2 ms
slice. Cancellation is still checked before any yield and at each sampled rule
visit. Layout retains its 2 ms slice. The subsequent integrated live-frame
probe completed the initial preview in 12.426 s (parse 4.940 s) and width-only
reflow in 8.018 s with one parser call. Initial input p95/max were
31.869/326.102 ms; reflow p95/max were 20.618/364.895 ms. Since even unchanged
layout timing varies widely on this shared host, these are diagnostic samples,
not proof of a universal throughput or latency ratio. See the exact-source
`parse-cancellation-balanced-2026-12-08.json` record.

## Local filesystem discovery and remote cache reads

Interactive local tree discovery now uses a dedicated read worker with one
running request, one replaceable pending request and one result. It captures
the rooted `SafeFiles` object and an immutable expanded-directory set. Refresh,
tab/root changes and file publication invalidate the request; completion checks
the same root, expansion snapshot, request ID and current local/remote context
before publishing rows. Loading rows expose no file-action hit targets and keep
the earlier row/scroll selection until the replacement listing arrives.
The ordered save/recovery worker remains independent, so a held directory read
does not delay accepted file saves.

Scans retain the existing 20,000-row and depth-32 limits and refuse traversal of
symlinks/junctions. They check cancellation while enumerating, including hidden
entries, and while assembling the tree. Individual OS reads and sorting may
still finish before cancellation is observed. Shutdown discards queued reads
and ignores late results; no read completion can write document or state data.
Headless snapshots keep synchronous, deterministic discovery.

The 20,000-file probe alternates five synchronous and background discoveries
of the same temporary local directory. Median scan-containing frame time was
192.723 ms (maximum 553.891 ms). Background enqueue-frame median was 10.172 ms
(maximum 26.637 ms); while discovery ran, 46 input/frame samples had median
9.642 ms, p95 87.303 ms and maximum 126.808 ms. Background discovery itself took
median 303.821 ms, demonstrating that responsiveness is separate from total
work completion. The shared-host measurement excludes file creation, native
terminal delivery and network filesystems. Run
`python tests/measure_tree_responsiveness.py`; the exact runtime hash and all
values are retained in `tree-responsiveness-2026-12-08.json`.

GitHub tree rendering and expansion checks now consult only in-memory cache
records. A cold interactive directory queues a read on the existing network
lane, which can satisfy it from the intact disk cache without making a network
request. Headless rendering does not trigger implicit requests. Cache memory
locking is separate from disk reading, JSON validation, eviction, publication
and fsync. Cache close still drains accepted disk publication before releasing
the state owner. Deterministic held-I/O tests prove that memory reads/rendering
remain available during disk reads/writes and that close prevents late writes.

The filesystem interleavings cover blocked enumeration alongside typing,
frames and saves; replacement/cancellation; stale roots, expansions, remote
tabs and shutdown; explicit retry after failure; and late-result rejection.
Ten existing POSIX PTY tests passed with the worker enabled in the real event
loop, alongside the new controlled tests. Native Windows terminal behavior is
qualified separately.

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
