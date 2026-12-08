# December 2026 continuation

MDBM 1.0.0a5 remains an implementation alpha under review. This record covers
the combined continuation in [PR 13](https://github.com/techrote/mdbm/pull/13).
The review branch retains the integrated donor history; it does not merge or
release the candidate onto `main`. Earlier implementation and November reports
remain historical records of their own sources.

Three parallel workstreams cover persistence and ownership, GitHub/network and
delivery, and terminal interaction. The integration work adds Markdown and
accessibility improvements, checks cross-platform failures against their native
jobs, and keeps measurement results tied to exact source hashes. Counts below
belong to individual source checkpoints; targeted test totals must not be added
together and presented as one full-suite result.

Try the [hands-on workspace tour](../examples/continuation-tour.md), or inspect
the [actual-cell review gallery](screenshots/continuation/README.md) for the
Review layout, editable local copy, compact save guard and parser-limit warning.

## Delivered behavior

### Public GitHub documents and local editing

Public repository folders and Markdown files open without a clone. Remote tabs
remain read only, use a bounded private cache and restore available cached
content without a startup network request. Relative Markdown links, directory
navigation and heading fragments stay within the application. Creating an
editable local copy opens a separate unsaved tab, including for an empty remote
source, and enters the normal Save As, recovery and dirty-exit lifecycle.

The transport retains verified HTTPS and ordinary HTTP framing, refuses
redirects, bounds response bodies and rejects incomplete or ambiguous framing.
An eight-second request deadline covers connected I/O. Connected reads and
writes poll cancellation independently of whether cross-thread socket shutdown
wakes the operating system. DNS and default certificate-store loading remain
host-controlled; their elapsed time counts toward the deadline, and a late
result cannot start a connection after cancellation. Cache publication stops on shutdown,
and only the primary state owner evicts disposable cache files.

Generated directory indexes account for escaped Markdown/URL bytes before
publication. Truncation remains visible. GitHub's 1,000-entry Contents API
boundary, the 20,000-row displayed tree budget and depth 32 limit retain useful
status notices. Recursive local folder listings obey the same row ceiling
across returns from expanded descendants. Ref names containing slashes retain
their identity through cache, session and generated URL paths.

### Responsive editing and source navigation

Local file/session startup and folder discovery prepare their results away from
the interactive input loop. A newer edit, document choice or dialog supersedes
the older intent. A temporary welcome document cannot replace the last valid
session when startup is interrupted.

Long Unicode lines use bounded sparse source/cell checkpoints for caret motion,
pointer hits, status columns and horizontal rendering. CJK, combining marks,
tabs and the existing grapheme-replacement policy retain their semantics.
Small edits near a distant viewport reuse unchanged prefix checkpoints. Word
selection scans the pointed run instead of copying/scanning its whole prefix;
word movement and selection do not stop inside a grapheme.

Resize and reflow preserve a source caret that was already visible, including
in compact layouts, while deliberate scrolling away remains possible. Explicit
preview-to-source navigation can retain an earlier selection without the next
frame pulling the source viewport back to that selection. Editor capture is
finished or cancelled before its document owner changes, so a late mouse
release cannot reuse an old long-document anchor in a different short tab.

Pointer actions belong to the rows and document coordinates that were actually
painted. A queued scroll, inserted filesystem row or newer document cannot
reinterpret an older hit. Opaque dialogs own their full rectangle: clicking a
message above an older Save button cannot activate the new dialog's Overwrite
action. New overlays block pointer actions until painted. Delayed submenu work
retains its parent menu/row identity and is cancelled by newer dialog intent;
open submenu anchors follow their parent's geometry after terminal resizing.

Find, Replace, Go to line, close/quit continuations, asynchronous opens and
inventory actions retain their document/root/revision/context ownership.
Pending writes reserve their destinations through controller acknowledgement.
Replace All checks the actual UTF-8/BOM/newline publication budget before
mutation and asks about an edit that exceeds undo capacity without misreporting
a blocked All action as a successful replacement.

Details and source-bound interaction measurements are in
[the interaction record](INTERACTION_CONTINUATION_2026-12-08.md).

### Markdown correctness and bounded parsing

Task-list processing keeps a stack of open parents during one token traversal.
It no longer searches backward through all preceding items for every checkbox.
Valid non-space separators after task markers retain their checkbox, and
cancellation remains available during postprocessing.

The parser charges block, inline, nested-label and generated note/task tokens
before constructing them. Intermediate delimiter tokens count even if later
rules collapse them into plain text. The 500,000-token budget produces a visible
preview diagnostic while keeping the original source and undo history editable.
An additional 500,000-source-line preflight prevents newline-only documents from
allocating large parser indexes before token emission. These count limits are
not a process-memory quota; source normalization, token contents and highlighting
have their own costs.

Authored heading IDs keep their links when generated footnotes need similarly
named destinations. Notes beginning with a heading, table, code fence or rule
remain navigable. Release-parser source ranges replace ambiguous raw scans of
note definitions. Bare URLs preserve balanced parentheses, and image
placeholders wrapped in a link retain that parent destination.

See [the Markdown record](MARKDOWN_CONTINUATION_2026-12-08.md) for differential
oracles, specific parser boundaries and the measured checklist workload.

### Persistence and recovery

Recovery metadata caching is bounded by both entries and encoded bytes. Every
reuse still verifies the streamed content digest; timestamp equality alone
cannot make stale or modified metadata valid. Returned metadata is detached
from cached state, ownership remains fresh, and hydration checks source blobs.

Recovery inventory reads can be cancelled or superseded without publishing
late overlays. Accepted confirmed writes finish, but their continuation cannot
replace newer document, navigation, root or dialog intent. File-specific
discovery, sibling retention and partial Discard compare paths through one
rooted lexical/native-case identity, including relative archived paths.

Final shutdown attempts recovery and session publication independently before
releasing ownership. A failed final write is observable through diagnostics and
the process result rather than being silently treated as success. Explicit
Discard is not recreated as a dirty archive during shutdown.
Save failures first observed while draining accepted writes also reach stderr
and a failing process result. An unreadable, oversized or unsupported prior
session remains byte-for-byte intact through an untouched fallback workspace;
actual new work or an explicit no-restore session can replace it.

Persisted navigation keys and filters have encoded-byte budgets separate from
document text. A real 600-heading CJK document previously wrote a 1,459,108-byte
session that its own 1 MiB reader could not reopen. Its bounded session is
32,926 bytes while the live navigation state and document remain intact. Essential
metadata that still exceeds the session limit is rejected before replacing the
previous valid record, with a visible and retryable error.
Prefix selection now bounds sorting work before exact encoded-byte accounting,
while retaining the same deterministic persisted prefix. Real child-process
crash tests cover publication boundaries, source replacement and live secondary
ownership; these simulate process death, not power loss.

The [storage record](RECOVERY_STORAGE.md) specifies schemas, bounds and failure
retention. The opt-in [sustained probe](PERSISTENCE_PROBE.md) freezes its source
and runs real edits, byte-verified Saves, recovery/session publication, cancelled
inventory reads, retained archives, restart/Restore and final cleanup. Its
independent text oracle does not reuse document serialization to validate itself.

### Scripts and distribution

Each trusted script invocation owns a POSIX process group or Windows job,
including ordinary descendants and inherited output pipes. Windows starts the
child behind a one-byte gate until job assignment succeeds. Input is EOF,
output is incrementally decoded and bounded, and cancellation has bounded
TERM/KILL and pipe cleanup. The documented deliberate POSIX-detachment boundary
remains. No document or theme can invoke arbitrary code.
Approved child interpreters ignore inherited Python path/home settings while
retaining script-local imports and ordinary program environment variables.

The Windows evaluator bundles the pinned official Python 3.14.10 x64 embedded
runtime and declared dependencies. Its manifest records the exact source commit,
runtime/wheel hashes and payload hashes. Qualification extracts it to a path
containing spaces, removes reliance on external Python settings, and exercises
dependencies, themes, Unicode Save/rendering, a trusted script and `0Start.cmd`.
An evaluator is uploaded only after that relocated smoke succeeds.
Build inputs come from captured Git blob identities, so a concurrent working
tree edit cannot change the payload beneath its recorded source revision.
Both platform launchers retain the caller's working directory and relative
document arguments; the Windows launcher quotes its own path and preserves
literal special characters with delayed expansion disabled.

Snapshot dimensions are checked before configuration or source reads. An
explicit source that cannot be loaded produces a failing export instead of a
successful welcome-page snapshot. Configuration and theme readers reject special
files, including named pipes, while allowing ordinary symlinked regular files.

The ordinary wheel is installed into fresh target and prefix layouts on every
platform job. Linux also builds a source archive and checks the included tools,
tests, fixtures, launchers and data. The single-runtime-source architecture is
preserved; test and development helpers stay outside the runtime package.

See [script lifecycle](SCRIPT_LIFECYCLE.md), the
[workflow](../.github/workflows/tests.yml),
[portable builder](../tools/build_windows_portable.py) and
[relocated smoke](../tests/portable_smoke.py).

### Appearance and accessibility

High contrast now resolves every built-in content role against explicit black,
removes dimming and retains a foreground only if it reaches 7:1 after the
selected reference-palette quantization. Otherwise it uses white. An audit of
1,653 role/palette pairs found a minimum computed ratio of 7.138:1. Four
high-contrast golden cases changed with reviewed actual-cell before/after images;
the other 92 golden digests remain unchanged.

The compositor also holds large changes in visible decorative cells to a fixed
half-second interval, including gradual cumulative wipes. It operates after
host composition and leaves document text, cursor, menus, selection and hit
geometry intact. Sparse decoration continues at its ordinary cadence. The
one-eighth viewport rule is an implementation bound, not a physical luminance
or visual-angle certification.

[The accessibility record](ACCESSIBILITY_CONTINUATION_2026-12-08.md) contains the
calculation, screenshots, exact source identities and whole-scene limitations.

## Source-bound qualification

The permanent matrix uses Ubuntu Python 3.11/3.13, Windows Python 3.13/3.14 and
macOS Python 3.13. It checks the exact PR head, not a different synthetic merge.
All five jobs require the declared release Markdown plugins and run the full
applicable regression suite. POSIX PTY and Windows ConPTY tests run where their
native APIs are available.

| Checkpoint | Full matrix and package result | Subsequent finding |
| --- | --- | --- |
| [`0d56b842`](https://github.com/techrote/mdbm/commit/0d56b8427796b0bb2f8dbd9803a1449d9b5a2d37), [run 67](https://github.com/techrote/mdbm/actions/runs/47972620674) | All five full suites and installed wheels passed; Windows 3.14 reported 1,519 passed / 35 skipped. | The relocated evaluator exposed a selected workspace root using a Windows 8.3 alias. |
| [`de02bb38`](https://github.com/techrote/mdbm/commit/de02bb38b4a2c64cb7f3440ef9c0819a17c1e68c), [run 68](https://github.com/techrote/mdbm/actions/runs/47974845824) | All five full suites and installed wheels passed; Windows 3.14 reported 1,636 passed / 36 skipped. | The embedded script bootstrap replaced its standard-library ZIP search path. |
| [`d7e940c0`](https://github.com/techrote/mdbm/commit/d7e940c006139a0fb79ab8c1e3ffdf570e50614d), [run 69](https://github.com/techrote/mdbm/actions/runs/47976810957) | Linux and macOS passed. Windows 3.13 reported 1,738 passed / 38 skipped with one failure. | A new connected-body cancellation regression proved that socket shutdown alone could leave a Windows worker blocked. |
| [`60bfcee7`](https://github.com/techrote/mdbm/commit/60bfcee76db451d65c52d629ecca1c517a18b079), [run 70](https://github.com/techrote/mdbm/actions/runs/47979661556) | Linux/macOS passed; both Windows versions reported 1,830 passed / 40 skipped and one new fixture failure. The original blocked-body close test passed on both. | The send-pressure fixture's fixed 1 MiB write did not fill Windows buffers, so it never reached its cancellation step. Its correction fills bounded chunks until actual backpressure, retaining the one-second cancellation assertion. |
| [`9593a830`](https://github.com/techrote/mdbm/commit/9593a830144dd612b508997f3cd156365dc5a38c), [run 71](https://github.com/techrote/mdbm/actions/runs/47981729591) | Linux/macOS passed. Windows 3.14 full suite passed with 1,866 passed / 41 skipped, followed by installed-wheel and embedded-runtime/script checks. | Windows 3.13's short TLS fixture deadline expired during cold certificate setup; the corrected fixture separates bounded setup from the measured header deadline. The portable batch invocation exposed quoting in a spaced relocation path; the corrected native launcher and command helper require a subsequent run. |

The native runtime findings above produced concrete code and regression changes:
chosen-root alias normalization without relaxing descendant checks; insertion of
the script directory without removing the embedded standard-library path; and
short guarded socket waits with the original one-second close assertion intact.
Passing Linux tests alone was not treated as qualification of those Windows
behaviors. A completed portable result must be recorded before describing an
evaluator as qualified.

A separate isolated environment also ran every runtime dependency at its declared
minimum, plus pytest 8.0, against local source `ac8043c`: **1,849 passed and 22
native-Windows skips in 373.23 seconds**. The
[version/source record](verification/minimum-dependencies-ac8043c-2026-12-08.json)
and [JUnit evidence](verification/minimum-dependencies-ac8043c-2026-12-08.xml)
identify that checkpoint. It predates the later source-line preflight and
persistence/navigation changes. The normal environment's markdown-it-py 4.3.0
also matched all 73 non-RECORD files in its published wheel; the
[provenance record](verification/markdown-it-py-4.3.0-provenance-2026-12-08.json)
distinguishes installer-generated metadata from package source.

The later parser-budget implementation also passed 121 focused cases with the
minimum parser/plugin dependencies at source `b6f2310`; its runtime is identical
to integrated source `65aab05`. The [minimum-parser record](verification/minimum-parser-b6f2310-2026-12-08.json)
and [JUnit results](verification/minimum-parser-b6f2310-2026-12-08.xml) identify
the exact boundary checks. A subsequent integrated Linux full suite at source
`f083d3e` passed **1,972 tests with 27 Windows-only skips** in 427.81 seconds;
[its source record](verification/integrated-f083d3e-2026-12-08.json) and
[JUnit results](verification/integrated-f083d3e-2026-12-08.xml) preserve that
checkpoint. Later additions require their own full native run.

## Measurements and reproducibility

Committed JSON files include the SHA-256 of the measured runtime. They identify
particular checkpoints rather than asserting that every later source revision
was benchmarked. Samples ran on a shared host; no result below establishes
physical key-to-pixel latency or a hardware-independent service level.

| Workload | Recorded result | Evidence |
| --- | --- | --- |
| 10,000 task-list items | Median parse 10,203.717 ms to 629.421 ms; cancellation armed at task postprocessing 9,628.726 ms to 0.010 ms. | [Baseline](verification/tasklist-baseline-2026-12-08.json), [candidate](verification/tasklist-candidate-2026-12-08.json), [probe](../tests/measure_markdown_tasklists.py). |
| 500,000 display-column Unicode lines after indexing | Movement/caret/80×24 frame examples fell from seconds to single-digit milliseconds; cold indexing remains proportional to source size. | [Paired Unicode measurement](verification/unicode-lines-alternating-2026-12-08.json), [interaction explanation](INTERACTION_CONTINUATION_2026-12-08.md). |
| Pointed word selection on a 500,000-character line | 58.463 ms to 0.010 ms in the recorded case. | [Baseline](verification/word-selection-baseline-2026-12-08.json), [candidate](verification/word-selection-candidate-2026-12-08.json). |
| Dense decorative scene at simulated 30 FPS | 40 large decorative transitions to four during two seconds, at both measured sizes; all 58 candidate scene/size cases stayed at or below four. | [Baseline](verification/decorative-motion-baseline-2026-12-08.json), [candidate](verification/decorative-motion-candidate-2026-12-08.json). |
| Resolved high-contrast content | 1,653 combinations; minimum computed ratio 7.138:1. | [Audit](verification/high-contrast-2026-12-08.json), [actual-cell comparison](screenshots/accessibility/high-contrast-comparison.png). |
| Navigation persistence: 32 tabs × 20,000 Unicode keys | Median session preparation 322.75 ms to 63.07 ms; identical 541,868-byte output and unchanged live navigation/source state. | [Alternating five-sample record](verification/navigation-persistence-prefix-2026-12-08.json), [probe](../tools/navigation_persistence_benchmark.py). |
| One million newline characters | Preview preparation 425.025 ms to 2.719 ms; peak RSS 155.30 MiB to 33.10 MiB. The candidate deliberately returns the line-budget warning instead of building the oversized parser indexes. | [Baseline](verification/markdown-budget-baseline-2026-12-08.json), [candidate](verification/markdown-budget-candidate-2026-12-08.json). |

Reproduction commands and interpretation belong with each focused report.
Correctness assertions accompany measurement helpers, but benchmark timings are
not made into brittle CI thresholds. The sustained persistence probe is excluded
from ordinary pytest so that CI does not spend 90 minutes on each checkpoint.

## Open qualification and scope limits

- Physical Windows Terminal, macOS Terminal/iTerm2 and Linux VTE/xterm journeys
  still need the native acceptance checklist: real paste/drop behavior, Alt
  latching, focus/release events, CJK/emoji fonts, clipboard, system trash,
  filesystem permissions and terminal restoration.
- Source edits still require a full-document Markdown parse. Valid width/ASCII
  reflow reuses the parsed source, while initial indexing and cold parse/layout
  costs remain. Some administrative file operations are synchronous.
- Resolved contrast and logical decorative-cell bounds do not establish full
  accessibility, screen-reader operation or physical-display flash compliance.
- Trusted scripts execute with the user's permissions. GitHub browsing supports
  public read-only content; it provides no credentials, private repositories,
  Git writes or PR editing. The clipboard remains application-local.
- Portable evaluators are experimental review artifacts. This branch does not
  authorize a release, tag or main-branch merge, and donor PRs remain available
  for review and provenance.

The [test and acceptance plan](TEST_AND_ACCEPTANCE_PLAN.md) and
[roadmap](ROADMAP.md) distinguish delivered mechanisms from those remaining gates.
