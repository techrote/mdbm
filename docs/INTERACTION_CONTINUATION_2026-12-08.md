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

## Unicode line geometry

The follow-up probe isolated the remaining repeated scans for CJK, combining
marks, ZWJ replacement clusters and tabs. A single caret movement plus an 80×24
headless frame at the end of a 500,000-column line could take multiple seconds,
because painting, caret visibility and status columns each revisited the
hidden prefix.

The document now builds sparse source-offset/display-column checkpoints as
needed. Painting, pointer hits, preferred-column movement and status/caret
positions reuse those checkpoints. Checkpoint boundaries are complete
graphemes, and their recorded display columns preserve tab stops. Printable
ASCII retains its direct path. The first distant query still scans the
unindexed prefix; subsequent queries begin close to their target. Widths and
source offsets remain exact under MDBM's existing rendering policy, including
partial-grapheme source positions created by literal search results.

There are at most 64 cached line/display-mode maps per document, 8192 points
per map and 32768 points across all maps. Paired 32-bit arrays use at most
256 KiB of logical checkpoint data per document, excluding Python metadata
and allocator overhead. A map doubles its checkpoint interval when it fills;
the document evicts least-recently-used maps when the total budget fills.
The maps do not retain copies of source lines. Cached short glyph conversion
avoids repeatedly sanitizing the same clusters; clusters longer than 64 code
points bypass global caches so an entry-count limit cannot retain enormous
combining strings.

An edit invalidates from a checkpoint strictly before its source position,
so insertion can safely join the preceding grapheme. Earlier checkpoints and
unaffected lines survive; line splits/merges re-key later rows. Undo and redo
use the same path, while a rejected encoded-byte-budget edit leaves geometry
unchanged. Full-buffer string allocation, line-index updates, dirty hashing,
Markdown parsing and first-time far-column indexing retain their existing
size-dependent costs.

`tests/test_unicode_line_geometry.py` compares independent uncached Unicode
rendering and hit-test oracles, every source-prefix column, half-cell rounding,
compacted boundaries, edit/undo/redo sequences, mode/tab changes and actual
editor rasters. Cases include CJK, combining marks, ZWJ, regional indicators,
Indic conjuncts, Prepend characters, control replacements and tabs. Operation
counts prove that warm interaction and end edits do not scan the hidden prefix;
twelve visible long lines also retain one another's checkpoints. Existing
golden outputs are unchanged by this work. These checks qualify composed cells,
not a physical terminal's font or Unicode width interpretation.

The retained same-process comparison uses integration base `df865fa`
(SHA-256 `a4f59013c4801571015723de633ea7aa030da0ca0bf312df1c513febeb770d2e`)
and candidate SHA-256
`5d05712507e4d4206bea9c8b36c4e28984cec7657009ff112814fc38fcbde381`.
Runtime order alternated by case, with no competing tests from this worktree.
Three warm samples were collected for each pattern/size on Linux,
Python 3.12.16. At 500,000 display columns:

| Source pattern | Previous input/frame median | Checkpoint input/frame median | First frame with uncached geometry |
| --- | ---: | ---: | ---: |
| CJK, 250,000 source characters | 2139.626 ms | 3.151 ms | 326.764 ms |
| Combining marks, 1,000,000 characters | 5236.720 ms | 6.754 ms | 655.737 ms |
| ZWJ replacements, 1,500,000 characters | 5614.731 ms | 5.280 ms | 710.748 ms |
| Tabs, 250,000 characters | 1967.763 ms | 3.157 ms | 341.766 ms |

Warm input/frame includes Left, caret-visibility adjustment and complete
80×24 cell composition. Pointer samples were below 0.2 ms in these cases.
One combining-character insertion plus frame per case took 4.105–94.400 ms;
the 94.400 ms combining-text sample is retained rather than treating warm
navigation timing as an edit-latency promise. Source copying, encoding and
hashing remain separate costs. These large-line cases retained 7816–15632
bytes of checkpoint arrays each, below the global per-document budget.

The first-frame column is a cold *line-geometry* measurement, not process
startup: global short-glyph caches can already be warm from an earlier case.
The shared host also shows substantial timing variation in baseline samples.
The JSON retains every sample, 100,000-column cases and pointer/edit timings.
Reproduce with `python tests/measure_unicode_lines.py --compare <earlier-mdbm.py>`;
see `docs/verification/unicode-lines-alternating-2026-12-08.json`.

## Pointed word selection

Double-click and word-granularity dragging previously enumerated every word,
punctuation run and whitespace run before the pointed source position. The
editor now reverse-matches the pointed run's beginning and extends it forward,
bounded by the same source line. It retains the existing regex run semantics
and end-of-line behavior without copying the full source line.

The 500,000-character repeated-word probe measured five-sample selection
medians of 58.463 ms before and 0.010 ms after this change. These are method
timings, separate from pointer delivery and painting. The source hashes and
10,000/100,000-character cases are retained in
`docs/verification/word-selection-{baseline,candidate}-2026-12-08.json`;
`tests/measure_long_lines.py` now includes the selection probe. Differential
tests compare every source position in 400 seeded mixed-Unicode strings,
and deterministic guards prohibit earlier-word enumeration and full-line
copying. The focused selection/interaction/long-line suite passed 68 tests.

A subsequent correctness probe found that regex word classes can divide an
extended grapheme. In `A 👩‍💻 Z`, repeated forward-word commands at the emoji's
start returned to that same source position; a Prepend character followed by
`A` had the same trap. The raw match ended inside the grapheme, and ordinary
caret placement rounded it back to the beginning. Forward-word movement now
rounds such an endpoint to the complete cluster's end, so it makes progress.
Pointed word selections retain the same matched run and round their start
down/end up to whole graphemes, preventing a visible one-cell selection from
deleting only part of a ZWJ sequence. Literal Find still selects its exact
source substring. Existing geometry checkpoints bound warm Unicode snapping;
a cold, distant boundary query can still scan its unindexed prefix.

The combined selection, long-line, Unicode-geometry, Vim and core suite passed
409 tests. Coverage checks repeated forward progress, selection extension,
Prepend/ZWJ/flag clusters, whole-cluster delete/undo, and an independent outward
rounding oracle for all positions in 400 seeded mixed-Unicode strings.

## Short-terminal modal controls

An input dialog or command palette could raise `IndexError` when a terminal
shrunk to one or two rows: its field cursor indexed a cell below the canvas.
Overlay rectangles now remain inside the viewport and field painting clips
before indexing. On terminals shorter than eight rows, modals can use the
ribbon/status space; very short bodies also use the bottom-border row for
controls. At a single row, the title/close surface remains bounded and Escape
still dismisses the modal; this does not promise a full form at that size.

Confirmation actions now scroll to their keyboard selection. A default Cancel
that was invisible at 32×6 remains a painted, clickable action, including an
8×2 viewport. Up/Down follows the vertical action arrangement, alongside the
existing Left/Right and Tab keys. Modal wheel scrolling previously snapped
back to the old selection; it now advances the visible window and selection
without wrapping at the ends. Theme/workspace wheel selection previews the
same choice that keyboard selection would preview, and Escape still rolls it
back.

Fields record their actual painted origin for hit testing in tiny layouts.
Expanding a field or shortening its text now clamps horizontal scroll so the
prefix becomes visible when it fits. A real-PTY resize test exposed this second
issue: the intact `NEEDLE` value reappeared as `EEDLE` after shrinking and
expanding, even though no source characters were lost.

Twenty-six focused tests cover resize chains from 80×24 through 1×1 and back,
menu stacks, field/cursor/hit bounds, selected-action visibility, mouse/keyboard
callback parity, wheel endpoints and preview rollback. Two of those tests use
real POSIX PTYs: an input dialog survives an 8×2 resize with its complete value,
and a 32×6 dirty-exit confirmation exposes a visible Cancel target that is
clicked using actual SGR pointer input. Both preserve the source file and
complete normal terminal cleanup. Native platform/font acceptance remains
separate.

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

The global row bound is checked again before each parent's next sibling.
Previously, a child that filled the tree could still let every ancestor append
one extra row while returning; a depth-32 regression produced 20,032 rows.
Flat and nested fixtures now retain exactly the first 20,000 rows at depths
0, 1, 4 and 32, without visiting additional expanded directories.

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

## Caret visibility and interrupted pointer capture

A focused editor now keeps an already visible caret inside the viewport when
the terminal shrinks, a split moves, or ASCII/tab display geometry changes.
Each open document remembers its last editor dimensions and display mode.
The compositor checks visibility against those earlier dimensions before
adjusting scroll, so deliberately scrolling away from the caret is preserved.
Returning focus to Edit reveals the caret. These adjustments preserve source
position and selection, and do not move the independent preview reading row.
The geometry memory is transient and is not written into saved sessions.
An explicit preview-to-source reveal can keep an existing selection elsewhere;
that operation retains the requested source reading row instead of applying
the usual focus-return caret reveal.

Pointer capture now ends before new keyboard input or a new pointer press.
Editing, cutting, copying and navigation act on the selection currently
highlighted by the drag. A delayed mouse release cannot reselect freshly typed
text or apply the old tab's source anchor to another buffer. Explicit Escape,
terminal blur, and direct asynchronous model/tab/focus/modal changes still
roll back the original gesture; rollback also reveals its restored caret
after drag autoscroll or resize. Interrupted divider drags retain their
existing rollback behavior.

The regressions exercise rapid terminal changes from 120×40 down to 20×8,
source-to-pointer mapping, wide/combining/tab geometry, independent document
scroll positions, manual scroll-away, focus restoration, text/paste and edit
commands during a drag, context menus, tab activation, replacement models and
late pointer events. Two Linux PTY scenarios deliver actual mouse/key/resize
sequences: typing `X`, releasing the earlier drag, then typing `Z` saves
`alpha XZ gamma`, and shrinking around source row 71 retains the visible
caret and saves the insertion at that row. Native terminal/font behavior on
other platforms remains separately qualified.

## Document reading state on activation

Tab activation previously restored each document's memories and then treated
the model switch as an edit. The common command dispatcher moved both Edit
and View back to the caret and invalidated an already completed preview.
A reader scrolled to preview row 40 therefore returned to row 0 when switching
back through a tab, the document picker or a navigation command.

The dispatcher now invalidates and reveals the caret only after a source edit
to the same model. Document binding remains responsible for restored reading
positions and preview validity. Explicit source/search navigation still
reveals its requested position, and edits still invalidate stale previews.
Pointer tabs, the picker, palette, Previous document and closing the active
neighbor retain independent Edit/View/Contents scroll, source selection,
selected preview link and completed preview state. A real Linux PTY test
scrolls through twenty rendered paragraphs, opens another file, and returns
through Ctrl+B to the same visible reading block without modifying either file.

Filesystem and Contents parent navigation also reveal their newly selected
row. Previously, Left could select ancestor row 0 while keeping scroll at
row 80, leaving the highlight and the next Enter target offscreen. Left/Right
now apply the same visibility adjustment as vertical navigation. Wheel
scrolling remains independent until another selection navigation key is used.
The regression checks both navigators at full and compact terminal sizes.

## Ownership of painted preview targets

Preview links and source-row targets now retain a host validation callback for
the document, source revision, local root/base path, GitHub location, display
policy and exact preview layout that painted them. Hit testing rejects an
obsolete target before pointer focus or selection changes, and consumes the
cell instead of falling through to an underlying target.

The reproduced race rendered a relative link from `one/source.md`, activated
an already cached `two/source.md` before the next frame, then clicked the old
link cells. The old handler resolved that visible link against `two/` and
opened the wrong file. Generation checks on the new tab's valid preview did
not identify the old hit. The new ownership check also covers asynchronous
same-generation width reflow, where a numeric preview row can map to a
different source line. A fresh frame creates targets for the new owner.
Deterministic controller tests retain newer focus, selection and document state
across tab/source/base/root/repository/policy/layout replacement and verify
that freshly painted relative links continue to open normally.

Filesystem targets likewise retain the exact completed row array and rooted
local/remote context. Contents targets retain their parsed source, filter and
collapse revision. The collapse revision is a transient counter, so validating
a pointer does not copy or compare a potentially large collapsed-heading set.
An inserted file or changed heading filter cannot silently repoint an older
painted row to a different source.

Editor press targets retain their painted viewport and scroll offsets. Wheel
events may accumulate before the next frame; a subsequent press still refers
to the cells on screen and starts its drag in that same coordinate system.
Ongoing captures use live autoscroll. Document/revision/display-policy changes
reject obsolete editor targets, while five-event wheel bursts accumulate
normally in all four tiles. Regressions include vertical and horizontal
pending scroll through CJK, combining text and tabs, followed by press/release.

## Opaque modal controls and replacement ownership

An opaque dialog now blocks pointer targets in every lower drawing layer,
including beneath its message text, empty cells and borders. The earlier
implementation could reuse a lower confirmation's action row under a larger
dialog's message and apply that row number to the top confirmation. A message
click could consequently invoke the top dialog's Overwrite action even though
its visible button was elsewhere.

Each painted modal control now belongs to its overlay. Confirmation actions
and fields carry overlay tags; replaced picker/menu rows retain their painted
item identity. A stale target consumes input before outside-click dismissal,
focus changes or capture changes. A newly pushed modal also waits for its
first composition before accepting pointer input, so coordinates from the
previous workspace cannot dismiss or operate it. Keyboard input continues to
reach the new dialog immediately. Live parent menu rows remain available
through their visible submenu chain; a parent menu close dismisses that chain.
Menu title/border cells do not masquerade as hidden scrolled rows for hover.

The active modal retains wheel ownership over its opaque body, independently
of the blocked lower controls. Real temporary-file conflict tests at 120×40
and 40×24 verify that message clicks preserve known external bytes, dirty
edits, focus and selection. Only a subsequent click on the visibly painted
top Overwrite button publishes the intended edited bytes. Other regressions
cover replaced result rows, replaced dialogs before their first frame,
stale confirmation tags, old Edit/View targets, submenu border occlusion,
visible parent close controls and wheel behavior.

Delayed submenu opening and closing retain the painted row guard and the
specific submenu chain that armed them. A new overlay, keyboard/text input,
pointer press or modal wheel input cancels earlier hover intent. Entering a
submenu, including its border, cancels an ancestor's pending close. Timers
validate unchanged item/scroll/geometry ownership before opening or closing;
ordinary identical redraws do not starve hover activation.

The timer regression reproduced an older hover opening that removed a newly
presented file-conflict confirmation and replaced it with a submenu. The fix
keeps the actual conflict dialog, default Cancel choice, external bytes and
unsaved edits intact. Separate tests cover replaced menu rows, resize, keyboard
and wheel intent, entering child controls/borders, a changed child chain, and
the ordinary eligible delayed-open/delayed-close paths.

Open submenus now follow their parent row on every composition instead of
keeping an absolute opening coordinate. Growing a terminal previously left
the child overlapping the newly wider parent and hiding its close control;
changing menu height could also detach the child from its scrolled parent row.
The parent tag/row relationship survives nested resize chains, including
compact layouts and a later return to full width.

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
gate, physical-terminal latency, Windows qualification or measurements of
non-ASCII long lines. The later Unicode checkpoint probe is described above.
Source edits still rebuild the compact line index and require fresh Markdown
parsing.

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
