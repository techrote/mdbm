# Security model

Status: highest-precedence contract.

## Boundaries

Themes are untrusted TOML data. The compiler receives bytes and already-authorized theme objects, never a document, path, key event, environment, clipboard or application command callback. Theme inheritance resolves stable IDs in the host-discovered catalog, not paths or imports. Unknown fields, unsupported schema versions, terminal controls, style injection, invalid references, cycles and over-budget objects fail validation atomically. No eval, exec, import-by-theme, expression interpolation or terminal escape passthrough is permitted.

Theme and configuration resources must be regular files. Named pipes and other
special files are rejected during discovery; POSIX reads use nonblocking open
and validate the opened descriptor so a FIFO replacement cannot stall startup.
Ordinary symlinks to regular config/theme files remain supported, and the
existing input-byte limits apply to the actual read.

Only host commands mutate documents, files, focus, layout and processes. Decorative visibility is allowed; functional visibility is not theme-controlled. Themes draw into host-declared decorative slots. Normal content and all protected indicators are composed afterwards. Host menus, alerts, confirmations, selection, cursor and focused borders are never occluded by a theme. Immersive mode permits only behind-content decoration and never changes this precedence.

## Display safety

Every untrusted display string is converted to safe grapheme cells. C0/C1 controls, ESC sequences, bidi controls, surrogate code points and unsafe widths are rejected in themes and visibly replaced when displaying existing source or metadata. Newlines and tabs in source have host-defined geometry, not escape behavior. Theme strings never become prompt_toolkit styles verbatim: validated colours and whitelisted flags are compiled to styles. Clipboard paste is sanitized at insertion. Existing file contents are not silently rewritten just because the renderer suppresses a control character.

## Resource envelope

Theme bytes ≤1 MiB; named objects ≤4096; nesting/reference depth ≤16; inheritance ≤8; each string ≤16 KiB; scene layers ≤64; art extent ≤256×256; total decoded art ≤262144 cells; animation frames ≤256; active tracks ≤32; configured FPS ≤30, default 12. Pattern evaluation is viewport-clipped and charged to a per-frame operation budget. Iteration bounds and finite numbers are validated before expansion. The host can disable all motion. Potentially flash-like whole-style, palette and visibility tracks remain capped at two transitions per second; spatial/shape animation may use the bounded theme cadence up to the 30 FPS ceiling. Final composition also compares visible decoration with a fixed half-second anchor and holds changes exceeding one eighth of the viewport, across all properties, layers and cues. Host content and controls always remain current. This logical-cell cadence guard does not establish physical flash-threshold conformance. No inverse/blink style or full-screen inversion exists. Unfocused/invisible tracks pause.

Files and recovery have explicit size limits. Undo uses bounded edit deltas rather than unbounded full-document snapshots. Background parsing has one running job and a latest-generation request, not an unbounded queue. Script output has a fixed byte budget while the pipe continues to drain.

Editor mutations enforce the configured UTF-8 file budget before changing the
buffer, including preserved CRLF endings and a UTF-8 BOM. Replace All computes
its resulting byte and character sizes before allocating the replacement text.
Rejected edits leave text and undo/redo history intact. A previously oversized
buffer can still be reduced, including after restoring older recovery data.
Whole-range edits trim unchanged source edges before recording an undo delta.
Replace All prepares its bounded actual change before the existing confirmation;
if that change cannot fit undo storage, the confirmation labels it as having no
Undo and explains that it clears existing undo history.

Editor cell geometry retains at most 64 line/display-mode maps per document,
with at most 8192 sparse checkpoints per map and 32768 checkpoints across the
document. Source offsets and display columns use paired 32-bit arrays (at most
256 KiB of logical array data per document, excluding Python metadata and
allocator overhead). Checkpoints compact when necessary and hold no copied
source lines. Edits retain only unchanged prefixes and unaffected lines.
Glyph caches accept clusters of at most 64 source code points; longer clusters
still use the same display policy but bypass global caching. A first visit to
a distant unindexed column, or revisiting evicted geometry, still requires
scanning that source prefix.

Recovery v3 accepts at most 32 documents, each within the configured UTF-8
source-byte limit, and a manifest at most 16 MiB. The pool accounts for both
manifests and content blobs, with a limit of
`max(64 MiB, 4 × (32 × max_file_bytes + 16 MiB))`. Exceeding a limit preserves
the previous published snapshot and reports an error. Archived snapshots
are not automatically evicted. Content collection removes only blobs proved
unreferenced under the shared publication guard; an unreadable archive prevents
collection because it may still reference useful data.

The preview worker's extra LRU is limited to four parses and eight Mi source
characters. A parse stops before emitting more than 500,000 block/inline tokens,
including nested labels, temporary delimiter tokens and generated notes/tasks.
A separate 500,000-source-line preflight runs before newline normalization and
line-index allocation; nested block parses share the indexed-line budget.
Exhausting either limit publishes a visible preview diagnostic while retaining
the editable source. These counts do not represent a hard heap-byte quota.
Search has one pending query and one latest result, with at most
200 matches. Disk work has at most 72 accepted jobs; replaceable pending state
jobs are coalesced and no accepted atomic write is silently abandoned. These
are explicit work limits, not a claim that Python object memory equals source
byte size or that full-document parsing has constant latency.

## File system

Workspace operations reject traversal outside the canonical root and symbolic-link components, including safe-looking links pointing back into the root. `.mdbm` internals are not user mutation targets. Saves use a temporary sibling, content-fingerprint conflict checks and atomic publication. On POSIX, staging permission bits are applied **before** fsync so the same sync covers the file bytes and mode metadata; chmod/fsync failure preserves the original and removes the temporary sibling. Creation uses an exclusive no-clobber path. Reads and saves recheck path safety. Unix no-follow file flags are used where available. This is protection against malicious file names, links and ordinary concurrent edits, not a claim of isolation against a hostile process with the same OS account racing directory replacement. Windows junction/reparse behavior requires the native acceptance pass.

The explicitly selected workspace root is resolved once, and its original
spelling remains a recognized alias. This matters when Windows supplies an
8.3 directory name through the working directory or launch arguments. Absolute
targets under that chosen spelling map onto the canonical root before every
descendant link/junction check; unrelated aliases are not accepted. Returned
paths use their canonical spelling, and custom protected state paths receive
the same root-alias normalization. Parent traversal and Windows device/stream
names remain rejected. See Python's
[Windows real-path behavior](https://docs.python.org/3.14/library/os.path.html#os.path.realpath).

On POSIX, workspace document reads open with `O_NONBLOCK` before checking
that the opened descriptor is a regular file. This prevents an externally
substituted FIFO from indefinitely blocking the disk worker during Open,
fingerprint/conflict checks, Move or Save. The regular-file size, fingerprint,
root and no-follow checks remain in place. Windows retains its native
reparse-point limitations; no universal hostile-filesystem isolation is
claimed. Regression tests exercise each affected operation in a subprocess
with a finite deadline so a failed nonblocking guarantee cannot hang CI.

File Move stages the exact original bytes in a synced temporary sibling before
an exclusive hard-link publication. On POSIX, the staging inode also receives
the source's permission bits (including read-only and executable modes)
and its observed access/modification timestamps before fsync and publication.
The access time is observed after reading and may reflect that read. Failed
chmod, timestamp setting, write or publication leaves the source and any
competing destination intact, without exposing an incomplete destination;
temporary siblings are cleaned up. The source inode is checked before
staging, and the full source fingerprint is checked again after staging but
**before** linking a destination. A concurrent edit or deletion during staging
therefore aborts without publishing an unsolicited stale copy. Windows retains
the previous mode and timestamp
behavior; ACLs and extended attributes are not preserved by this copy-based
Move. POSIX timestamp preservation requires descriptor-based `utime` support;
unsupported hosts fail closed rather than publishing a metadata-damaged file.
A source edit in the narrow race window **after the prepublication fingerprint
check** is detected by the postpublication check, which deliberately retains
both copies for manual resolution rather than deleting the modified source.
No cross-process atomic compare-and-delete guarantee is claimed. As with new-file Save, filesystems lacking
atomic hard-link creation fail closed rather than falling back to an
overwrite-prone copy.

Directory Move also requires an atomic **no-replace** rename, rather than
trusting an earlier destination-existence check. A racing empty destination
can otherwise be silently replaced by ordinary POSIX rename. Linux uses
`renameat2(RENAME_NOREPLACE)`, macOS uses `renamex_np(RENAME_EXCL)`, and
Windows uses `os.rename` (which rejects an existing destination). Other
platforms or filesystems without the required primitive fail closed. This
protects destination ownership; it does not claim to prevent a hostile
same-account process replacing the source between validation and rename.
On a successful directory rename, MDBM also requests directory-entry
synchronization for the destination parent and, when different, the source
parent. Same-parent moves request it once. This is best-effort durability:
`_sync_dir` deliberately tolerates directory-fsync errors on unsupported
filesystems and cannot promise crash persistence on every platform.
Regression tests cover both direct publication and an intervening empty
directory created after the initial check, plus both parent-sync paths.

Local links resolve relative to the active source and must remain within the workspace. Only HTTP, HTTPS and mailto may be handed to a browser, after explicit confirmation; credential-bearing URLs and terminal controls are rejected. No Markdown image is fetched. External links never become shell commands or user-supplied process argument lists; confirmed URLs are passed only to the browser dispatcher.

Recovery files are plaintext, private-permission local data, not encrypted. Treat the workspace account as trusted. Recovery preserves the old disk fingerprint so restoring a snapshot cannot erase a subsequent external edit without conflict confirmation. Malformed or oversized state is ignored with a diagnostic. The state directory may not be a symbolic link. Concurrent state writers are isolated or locked; normal document conflict guards remain in force regardless.

Primary ownership uses a lifetime OS lock on a persistent guard, with atomic
complete ownership metadata. Another guard serializes recovery read,
publication, discard and collection across instances. Live secondary snapshots
cannot be consumed by a different instance. Deferred UI reads also carry
workspace/modal ownership, so cancellation, workspace replacement or shutdown
cannot publish a late restore into an unrelated buffer.

## Scripts

Configuration is trusted operational data, but it does not imply permission to run a script automatically. Only explicit allowlisted sibling basenames ending in `.py` are eligible, excluding `mdbm.py` case-insensitively and by resolved identity. Arguments are a JSON array, never a shell string. Execution uses the current Python interpreter with shell disabled, a fixed working directory and bounded output capture. Cancellation and normal completion clean up the owned POSIX process group or Windows kill-on-close job. Windows scripts wait for job assignment before running; script stdin is EOF on both platforms. Deliberately detached POSIX processes remain outside group ownership, and inherited output cannot block cleanup indefinitely. See [the script lifecycle contract](SCRIPT_LIFECYCLE.md). Themes, document events and recovery never launch scripts.

## Failure policy

A failed theme retains the last known-good compiled scene or falls back to embedded Minimal. A failed preview leaves editing usable. Failed saves retain dirty state and recovery. Failed trash operations retain the source. Invalid config values fall back individually; unrecognized keys produce diagnostics. Emergency palette, restore and exit bindings remain host-owned. No destructive default or silent overwrite is acceptable.


## Public GitHub Markdown transport

GitHub browsing is a separate, explicitly read-only source type; no remote URL becomes a local SafeFiles pathname. Only credential-free HTTPS URLs on `github.com` and `raw.githubusercontent.com` enter the native path. Requests use bounded, non-redirecting GitHub REST GETs exclusively to `api.github.com` with no token or cookie forwarding. API paths use validated repository owners, names, references, normalized repository-relative paths and encoded query parameters. Traversal, encoded separators, unsafe controls, non-Markdown file types and unsupported schemes are refused. Remote Markdown remains untrusted rendered text: HTML is literal, images are not fetched, links never execute scripts, and external browser navigation still needs confirmation.

Remote document models reject all mutations. Workspace Save/Save As, mutation commands and remote-tree rename/trash/mkdir are explicitly blocked; paste and Vim edit paths are guarded in addition to the document-level check. Remote content is cached as key-checked, size-bounded, integrity-hashed private JSON in the existing state store, not under the local workspace tree. Explicit refresh may use stale cache on network failure; it never overwrites a local file. The cache and session restoration store public Markdown as local plaintext. The public GitHub API has rate limits and availability constraints; no authenticated GitHub reading or writing is provided by this implementation.

Synthetic directory indexes preflight UTF-8 label escaping and percent-encoded
href sizes before constructing link strings. The generated document stays within
the configured file budget, with a visible truncation marker when necessary;
cached session restoration uses the same bound. The separately cached tree
retains the bounded directory listing. Creating an editable local copy checks
the source byte count before allocating a new document, including for sources
loaded under an older or larger budget.

### GitHub concurrency and cache identity

Interactive GitHub reads have a dedicated serial worker with eight accepted
requests, including completed results waiting for the controller. It does not
share the durable disk-save queue. New document publication checks the originating
workspace and recent document/caret/modal context; earlier distinct requests
remain available as background tabs without stealing newer input. Refresh owns
the original tab and model and cannot resurrect a closed tab. Shutdown abandons
queued reads and disables cache publication before state ownership is released;
an already running network call can finish within its transport timeout.

Cache keys encode owner, repository, reference and path as separate components.
For example, `feature/docs` plus `README.md` cannot alias `feature` plus
`docs/README.md`. New session records store the same components explicitly,
and generated URLs encode slash-bearing references. Disposable old cache
identities are not trusted as new-format cache entries.

The cache enforces 128 entries, 32 MiB of encoded payload in memory and
64 MiB on disk. Disk eviction is serialized and only the primary state owner
may publish or evict exact `gh-<sha256>.json` names. Recovery manifests,
content-addressed recovery blobs, session metadata and source files are excluded.
Cache writes are best effort; unavailable storage does not discard a successful
remote read. These limits describe encoded cache payloads, not Python object
overhead, active document memory or the recovery pool.

Remote directory rows are virtual POSIX paths, independent of the host's local
path flavour. Repository names such as `C:notes.md` cannot become drive-relative
Windows filesystem paths. CLI URL requests start after the terminal and bounded
network worker are ready; nonterminal interactive invocations fail before any
remote request.

Connected I/O uses nonblocking sockets with at most 100 ms polling slices and
checks the monotonic deadline and cancellation before/after each wait. This
does not depend on cross-thread shutdown waking a Windows socket operation.
TLS WantRead/WantWrite and partial sends keep their retry state, while a guarded
raw reader retains ordinary buffered HTTP parsing without socket-timeout
poisoning. DNS and default certificate-store loading remain host-controlled;
elapsed setup counts toward the deadline and late results are rejected before
starting a connection. JSON is
bounded by response bytes, 64 nested
container levels and 100,000 structural members before transport data is used.
Malformed/incomplete responses can use an intact, semantically valid stale
cache. A valid envelope hash alone does not admit a cache body of the wrong
source type, directory, reference or document encoding.

Tree rendering and expansion checks use memory-only cache lookups. Cold
interactive listings queue work on the bounded GitHub lane; disk reads,
validation, eviction and publication do not hold the memory-reader lock. Cache
shutdown first refuses new memory reads/publications, then drains accepted disk
publication before releasing its StateStore reference. This preserves the
no-late-write ownership boundary while keeping rendering independent of disk
latency. Headless rendering does not start implicit network requests.

Local interactive filesystem scans likewise run on a dedicated read worker,
independent of durable file/state writes. Results belong to an exact rooted
SafeFiles object, expanded-directory snapshot and request ID; root changes,
remote-tab activation, refresh and shutdown reject obsolete completions. The
worker performs no mutations. Symlink/junction and depth/row limits remain in
force; opaque OS reads are not claimed to be forcibly interruptible.

### Coordinating open buffers and file operations

Queued/running file opens reserve their source path and enclosing directory
against Rename/Move and Trash, just as pending saves do. A delayed move/trash
callback belongs to the original rooted `SafeFiles` instance. Rename also rejects
a destination already represented by another open buffer, including a retained
buffer whose file was removed externally. These checks prevent an asynchronous
open from attaching to an already moved path and prevent two document identities
from silently acquiring the same destination.
