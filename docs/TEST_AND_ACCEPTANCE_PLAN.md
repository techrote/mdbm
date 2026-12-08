# Test and acceptance plan

Status: contract; `CONTINUATION_PASS_2026-12-08.md` lists current verification.
`EXTENSION_PASS_2026-11-03.md` and `IMPLEMENTATION_REPORT.md` retain the earlier
measurements and their original qualification boundaries.

Run `python -m pytest -q`. Tests cover strict theme/config validation, hostile Unicode, bounds, inheritance/reference cycles, RLE expansion, all patterns, masks and layer modes; document edit deltas and grapheme navigation; source mapping; atomic save, conflict and symlink guards; recovery; geometry; command parity; pointer capture/rollback; overlay click-through; theme preview rollback; and safe script arguments/cancellation.

Deterministic randomized tests mutate nested TOML-like objects, strings, geometry, visibility/order combinations and edit sequences. They use seeded standard-library randomness so they remain runnable without a property-testing framework. Golden cell hashes cover 40×12, 80×24, 120×40 and 200×60 with three reference themes, colour-depth modes, ASCII/Unicode, reduced motion and immersion. Snapshots are cell buffers, not screenshots of an unrelated mock-up.

PTY acceptance launches the actual application in an alternate screen, sends real keys and mouse reports, edits/saves a file, tests dirty-exit cancellation and verifies exit status plus restored terminal echo. POSIX PTY cases run on Linux/macOS. Native Windows ConPTY cases separately verify all three standard handles, Unicode editing/Save/resize/Quit and dirty-exit Cancel/Discard. A draining bounded reader and VT screen reconstruction keep output and process cleanup observable. These checks do not establish physical Windows Terminal, Terminal.app or iTerm2 behavior. A source-bound platform matrix is recorded in the continuation report.

PTY visible-text assertions use a reconstructed VT screen because a physical
diff may skip characters already present on screen. Raw EOF and terminal-mode
cleanup assertions remain separate. The multi-document journey covers Ctrl+B,
searching another open buffer, Save All, and exact saved file contents.

Recovery regressions use actual persisted-session startup and explicit-file
startup, Later/Discard/Restore, sibling retention, current dirty conflicts,
invalid later records, capacity and identity collisions. Worker regressions
control pending requests and completion order, including inactive results,
overwritten slots, document replacement and ASCII-policy changes. State-lock
tests use a real live child PID and its subsequent exit on Linux and Windows.

The continuation adds schema3 and legacy32-document roundtrips, UTF-8/escaping
and metadata limits, quota failure retention, corruption handling, more than
64 archive discovery, bounded paging, live secondary ownership and true
simultaneous-process stale reclamation/crash cases. Recovery inventory actions
must retain the source archive on read/validation/publication failure, late
shutdown continuation and cancelled/superseded modal reads.

Background I/O regressions hold real disk jobs at explicit barriers while the
controller edits and composes frames. They verify immutable save baselines,
destination reservations, conflict confirmation, latest navigation ownership,
coalescing order, queue capacity and the final shutdown clear. Preview/search
regressions control request/completion interleavings and verify width-only parse
reuse, Unicode/control wrapping equivalence, cancellable chunked search and
fragment ownership across focus, document, generation and modal changes.

Workspace and appearance tests cover preview/apply/cancel, committed-only
session persistence, custom preset validation/capacity, exact maximize/restore,
keyboard/pointer routes, and usable scrolling/hit rows down to 20×6. Quiet Study
is checked across the representative sizes and colour/accessibility profiles.
The suite retains 96 golden configurations. Four high-contrast fixtures changed
after resolved content colours were repaired; the accessibility continuation
records the independent ratio audit and actual-cell comparison. The other 92
digests remain unchanged. Subsequent interaction, motion and Markdown fixes
must preserve those reviewed baselines unless their changed appearance is
explicitly justified.

Permanent CI runs Ubuntu Python 3.11/3.13, Windows Python 3.13/3.14 and macOS
Python 3.13 without filtering the Windows suite. Every job verifies release Markdown plugins and
installs the built wheel into fresh target and prefix directories outside the
source tree, then compiles all packaged themes and exercises the console entry
point. Platform-specific cases are skipped only where their native APIs are
unavailable. The Linux 3.13 job builds a source archive and checks helper/fixture
completeness. The Windows 3.14 job verifies a portable evaluator after relocation
to a path containing spaces, with external Python settings deliberately made
unusable. The evaluator checks dependencies, themes, Save, a trusted Unicode
script and the actual batch launcher before its artifact is uploaded.

The workflow pins the reviewed Node 24 action releases
[checkout 7.0.1](https://github.com/actions/checkout/releases/tag/v7.0.1),
[setup-python 7.1.0](https://github.com/actions/setup-python/releases/tag/v7.1.0)
and [upload-artifact 7.0.2](https://github.com/actions/upload-artifact/releases/tag/v7.0.2)
to their exact commit IDs. Checkout credentials are not retained for subsequent
steps. Slow-test durations are recorded on every platform. Windows also dumps
blocked-thread traces after 120 seconds; the watchdog is disabled for POSIX
jobs because its native thread itself makes `forkpty()` run in a multithreaded
process. A direct watchdog/no-watchdog probe reproduced that warning before this
platform distinction was made.

Network regressions use loopback HTTP/TLS peers and controlled cancellation.
They retain the one-second connected-read close requirement on Windows and
POSIX, including when cross-thread socket shutdown does not wake a blocked
operation. Partial/chunked bodies, delayed reads, proxy CONNECT, default TLS
verification, ambiguous framing, bounded cache eviction and stale-result
ownership receive separate coverage. Host DNS calls cannot be forcibly stopped;
their late results must be rejected without starting a connection.

Markdown regressions count block, inline, nested-label and generated note/task
tokens during parsing. Oversized expansion must produce a visible diagnostic
without modifying source or undo history. Cancellation must work inside long
delimiter emission and linear checklist processing. Differential oracles cover
ordinary nested list semantics, while explicit regressions cover plugin edge
cases corrected by the host.

Performance probes report distributions at 160×50, not a single best sample. Measure composition and end-to-end terminal latency separately: a fast composition result does not establish p95 input-to-frame <50 ms. Exercise a 100000-line source, bounded undo, preview work queue and script output. Verify unchanged frames have zero logical damage and local caret changes do not force an application-wide terminal clear.

`python tests/measure_responsiveness.py --lines 100000` separately reports
initial parse/layout and width-only reflow, parser invocation count, request
latency, input-handler-to-composed-frame distributions, composition-only
distributions and an eight-buffer search. Its JSON includes the runtime source
digest. It excludes physical terminal presentation; record maximum observations
as well as p50/p95, and never treat it as native reference-machine acceptance.

Manual checks still required on Windows Terminal, Linux VTE/xterm and macOS Terminal/iTerm2: all button releases, both divider buttons, Alt latching, emoji/CJK widths, native clipboard behavior, resize while dragging, terminal focus events, Ctrl+S/XON-XOFF handling, crash restoration, Send2Trash integration, filesystem permissions/junctions and process cancellation. Reference-machine timing and accessibility review are release gates, not assertions inferred from passing unit tests.
