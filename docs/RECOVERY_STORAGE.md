# Recovery storage and inventory

Recovery is private workspace state. It never overwrites a source document;
restoration creates dirty buffers and retains the saved disk fingerprints for
the normal guarded Save operation.

## Format and limits

New snapshots use `mdbm-recovery/3.0`. A JSON manifest records the workspace,
document identities, paths, selections, tile memories, baseline fingerprints,
and immutable content references. UTF-8 text is stored in
`content-<sha256>.bin` files, shared when snapshots contain identical text.
The digest and exact byte length are checked on every read. A fresh write can
repair a corrupt content file when the current buffer provides the matching
original text.
During v3 publication, documents sharing a content digest must declare exactly
the same byte length. Conflicting sizes are rejected before any publication or
partial-discard replacement; this prevents an inconsistent manifest from
replacing a restorable snapshot. Correctly shared content remains deduplicated.

Recovery publication also rejects duplicate document identities and duplicate
workspace-normalized document paths (including relative/absolute aliases) before touching durable manifests or content. Restore
already rejects these ambiguities; accepting them at publication would replace
a readable snapshot with a bundle that cannot be safely restored.

For both ordinary publication and selected-document replacement, the writer
also rejects a missing, relative, lexically unnormalized or embedded-NUL workspace root;
a malformed per-document baseline SHA-256; or a document path that is neither
text nor null. Non-empty paths must remain lexically within that workspace,
must name a file rather than the root, and cannot enter protected `.mdbm`
state or use unsafe control characters (or Windows reserved names/streams).
These are Restore preconditions: accepting invalid metadata into a new manifest
could replace recoverable unsaved work with an archive Restore cannot hydrate.
Rejections leave the previous manifest and its content references unchanged.
On Windows, original path components are checked *before* OS path
normalization, which can silently strip trailing dots or spaces from names.
Such ambiguous spellings are rejected in both ordinary publication and guarded
partial replacement; an inspected recoverable snapshot is retained.

Publication does **not** stat or open the document paths: a missing source,
changed on-disk file or a later symlink substitution must not by itself prevent
MDBM preserving unsaved buffer text. Restore still performs its separate
filesystem, symlink/junction and fingerprint checks before applying buffers.

The writer serializes manifests using strict JSON. Non-finite numbers
(`NaN`, `Infinity`, `-Infinity`), unsupported objects and excessive nesting in
allowed metadata fields are rejected before touching durable content. This
applies to ordinary publication and guarded partial replacements alike, so
invalid metadata cannot replace a recoverable unsaved snapshot. Format admission
is enforced by the shared publisher, including direct `write_recovery` and
partial-discard replacement: an unknown/missing envelope schema cannot be
silently converted merely because it supplies a familiar `source_schema` hint.

The writer and reader enforce the same limits: at most 32 documents, each
within the configured `application.max_file_mib` UTF-8 byte budget, and a
manifest no larger than 16 MiB. Text no longer expands into ASCII-escaped JSON
or competes for a reader budget sized for only eight documents. Metadata that
exceeds the manifest budget is rejected before publication, retaining the
previous snapshot.

The recovery pool has a hard limit of four complete maximum-size snapshots,
including four 16 MiB manifest allowances. At the default 16 MiB document
limit this is 2,112 MiB. Before writing, MDBM accounts for all manifests and
content files, deduplicates content, and reclaims only unreferenced blobs. If
the new snapshot cannot fit, the old manifest remains intact and the UI
reports how to open the recovery inventory. Saved archives do not expire or
get evicted automatically.

Legacy `mdbm-recovery/1.0` and `/2.0` snapshots remain readable. A streaming
JSON reader processes fields and documents individually, with an encoded
envelope large enough for all 32 documents and JSON escaping. Inventory
inspection skips their text strings instead of allocating every buffer.
Restoration checks each document's decoded UTF-8 size and digest. Subsequent
publication uses v3; there is no destructive bulk migration at startup.
Captured non-text metadata, including framing punctuation and JSON whitespace,
is limited to 16 MiB across the whole envelope, with at most 64 fields per
envelope/document object. JSON line endings retain their original bytes, so
CRLF framing counts as two bytes rather than being normalized before accounting.
Inline legacy source-text values retain their separate
per-document budget: indentation and extra separators cannot borrow that larger
text allowance. A whitespace-heavy malformed archive is rejected while streaming
rather than being scanned up to the much larger source-envelope limit. Oversized metadata remains
listed as an unreadable archive and is retained until explicitly discarded.

## Metadata reuse

Each open state store keeps up to 128 immutable metadata entries with at most
4 MiB of encoded JSON payload. Legacy source text is excluded. Oversized
metadata is read normally without entering this disposable cache, and closing
the store clears its entries. Returned mappings are detached copies, so a
caller's mutation cannot change a later restore, inventory or cleanup result.

Entries are selected by the regular-file descriptor revision and the exact
reader budgets. Every potential hit also streams the entire archive through
SHA-256 before reusing its parse. This preserves byte identity after same-size
edits, restored modification times or platform-specific ctime behavior.
Replacing a file or changing a size/metadata/document-count budget requires a
fresh parse. A cold parse records its digest while streaming; malformed padding
still fails early at the metadata limit rather than requiring a preliminary
whole-file hash.

This avoids repeatedly parsing escaped legacy source during inventory and
the pre/post-publication blob reachability checks. It does not skip archive
reads, ownership checks or source integrity verification. Lease metadata is
read afresh, full restoration still validates content sizes/digests, and an
unreadable archive continues to defer blob collection. No archive is converted,
expired or removed to populate the cache.

## Inventory and retention

**File → Recovery inventory**, also available through the command palette,
shows 24 snapshots per page. Discovery inspects every matching snapshot name
before ordering by filesystem publication time; it does not truncate the
directory before sorting. Rows show date, document count, content size,
workspace and live/saved state. Enter and clicking a row use the same inspect
command. Previous/next page controls remain reachable through the same command
system.

Startup's deferred-recovery scan uses a newest-first keyset cursor consisting
of the archive's modification time and filename, rather than repeatedly
advancing an offset into a changing directory. Removal of a newer archive by
another instance between page reads therefore cannot skip an older candidate.
An archive created later *above* the cursor is visible on the next startup
or through the interactive inventory. The legacy `StateStore.recovery_candidates()` compatibility iterator also
uses the keyset cursor, preventing a concurrent discard from skipping
complete older archives during a multi-page scan. Interactive **Next page**
now also carries the last (mtime, filename) key from the preceding page.
A one-entry lookahead detects remaining older archives independently of the
current aggregate count, so deletion of newer archives cannot hide older
recovery material. **Previous page** retains the prior anchor but rereads
the live directory; this is not a frozen transactional snapshot. Archives
published above an existing cursor appear after reopening the inventory.
Direct numeric-offset command calls remain supported for compatibility,
without concurrent-mutation guarantees. No archive is automatically deleted.

Interactive CLI startup queues archive discovery on the existing serial disk
worker after the terminal application starts, so enumeration and legacy
metadata streaming do not delay the first workspace frame. The initial
archive is still preserved before normal autosnapshots can begin. Headless
`Workspace` callers retain synchronous discovery unless they explicitly request
`defer_recovery=True`; diagnostics/snapshots remain non-persistent.

Saved document preparation is deferred by the interactive CLI as well. The
initial frame uses a temporary welcome page while the disk worker reads local
sources or cached GitHub documents, checks fingerprints, constructs document
models and prepares their line indexes. An explicit local file takes precedence
over the saved tab list. The normal file-size and open-document limits apply;
no remote network request is needed to restore cached tabs. Source reads check
cancellation between 65,536-byte chunks, and line-index/control scans check
between 65,536-character chunks. An individual filesystem syscall or short
whole-buffer decoding/hash operation must still finish.

The prepared set is installed together only if its original document objects,
edit generations, selection, active tab, workspace, layout, modal context and
open/command intent remain current. New work cancels or suppresses the older
load. Valid records survive individual unreadable or invalid files; duplicate
paths are omitted and colliding IDs are repaired. Session document publication
precedes recovery discovery, preserving untitled-tab identity during Restore.
Direct/headless `Workspace` callers retain synchronous document loading unless
they request `defer_documents=True`.

An untouched startup page cannot overwrite the prior session during loading,
after cancellation/failure, or on an immediate clean exit. New document work
releases this preservation guard. Committed theme, appearance, layout or preset
changes can still be saved while retaining the previous tab/root records.
This prevents a failed or interrupted load from replacing a useful session
with a lone temporary page.

The same preservation applies when the previous session envelope is truncated,
too large, unsupported or otherwise unreadable. Its original bytes remain
untouched through autosave, a clean immediate exit and exceptional shutdown
while only the automatic placeholder exists. A diagnostic explains that the
session was retained. Preference-only changes remain live because they cannot
be safely merged into an unreadable record; opening/creating/editing a document
or changing workspace root releases the guard and saves the new session.
An explicit fresh launch target or `--no-restore` keeps its usual replacement
behavior. Recovery archives remain separately available.

A delayed discovery result can offer Restore only while the original workspace,
document models and edit generations, navigation, layout and modal context
remain current. Typing, navigation, another dialog, root changes or shutdown
cancel or suppress the old offer; the archives stay available in **File →
Recovery inventory**. Cancellation is checked during directory enumeration,
between archives and at each 65,536-character read boundary inside a legacy
metadata scan, releasing the disk queue for subsequent saves. Cancelling a
scan releases `recovery.guard` and preserves the archive. Discovery errors
leave the terminal usable and identify
the inventory as the retry route. At most 32 detailed malformed-archive
messages plus an aggregate count are retained per startup scan.

Explicit inventory, inspection and Restore reads use the same cancellation
boundary. Esc, replacement by another dialog, a workspace change or shutdown
cancels their read intent. A cancelled queued request performs no archive
read, and a running v3 Restore checks cancellation between 65,536-byte content
chunks. Read-only guard acquisition retries without blocking the worker in a
kernel lock wait, so cancellation also stops a read waiting behind another
instance's transaction. An individual filesystem syscall already in progress
must still finish. No cancellation changes an archive or publishes a partly
read document. Confirmed Discard, archive publication and source-file saves
remain ordered write transactions that finish once accepted.

After a confirmed Discard or cleanup, the inventory reopens automatically only
while the original documents, workspace, navigation and modal context remain
current. A newer Save As field, palette query or edit keeps its context when
the earlier mutation finishes. Cancelling a read can stop its disk work;
moving on after a confirmed mutation only suppresses its old UI continuation.

Owner-liveness labels are resolved with archive metadata in the queued disk
worker, never by synchronous lease reads in the overlay renderer. A failed
owner probe appears as **unknown**, not **saved**; liveness labels are
advisory snapshots rather than permission to discard. Discard authorization
is revalidated by the guarded transaction at the time of the operation.

Inspection offers Restore, explicit Discard and Back. A snapshot from another
workspace explains that its root must be opened to restore it. Unreadable
archives are visible and can be explicitly discarded by the primary instance;
an invalid archive is never silently treated as an empty snapshot. Live
snapshots belonging to another instance remain protected. The current
instance's active write slot is visible but cannot be discarded through the
inventory. An inspected, readable snapshot is also a versioned selection:
when its metadata changes before the guarded discard or partial replacement,
MDBM refuses that stale confirmation and retains the newer archive. This
check occurs while holding `recovery.guard` and before any rewrite or deletion.
The versioned selection rule also applies to direct storage API calls:
`discard_recovery` requires `expected_metadata` for **every readable
archive removal or partial replacement**. Calling without it fails before
acquiring the publication guard or mutating the snapshot, including when the
archive is still readable. The caller must inspect metadata and then present
its confirmation; under `recovery.guard`, the actual archive is compared with
that inspection. An explicit stale version is rejected even when the archive
is still owned by the same process. The active recovery writer's ordinary
`write_recovery`/guarded `write` entry points are unaffected.

The explicit **Discard unreadable snapshot** command binds its confirmation
to the inspected regular file's device/inode, size, and nanosecond modification
and change timestamps. The identity is captured with the metadata read while
holding `recovery.guard` and compared under that same guard immediately before
a confirmed deletion. It refuses a replacement even if the successor is also
unreadable (or has become readable). Missing, inaccessible and non-regular
entries have no valid destructive confirmation; refresh inventory instead.
This bounded identity check protects cooperating MDBM publications and routine
external replacements, but is not a cryptographic digest or a guarantee
against hostile unguarded writers that forge filesystem attributes. Programmatic invalid-archive deletion also requires that inspected revision;
there is no unversioned `allow_invalid=True` bypass. Callers must inspect,
present a confirmation and pass the same identity to guarded deletion.

File-specific startup restoration preserves unselected sibling documents.
Selection uses the same rooted lexical path identity and native case policy as
local document targeting. Relative legacy path spellings and their normalized
absolute equivalents select the same file, without source reads during
discovery. The original archive metadata stays unchanged for version checks;
Restore and partial Discard preserve only genuinely unselected siblings.
Workspace-root matching also follows the native case policy in startup,
inventory, prepared Restore and direct restoration. Windows case/separator
spellings of the same absolute root remain applicable; case-sensitive hosts
continue distinguishing differently spelled roots. This comparison is lexical
and does not resolve an archive's paths or alter its revision metadata.
The original archive is consumed only after the new recovery publication
succeeds. A failed load, validation, capacity check, sibling publication or
current publication retains the original archive. Restore is held while file
saves are pending so an asynchronous save cannot publish under a replaced
document model.

Legacy single-document recovery uses the same path targeting, dirty-conflict
and capacity checks as a multi-document bundle. It cannot replace an unrelated
active buffer. A GitHub read-only tab has no native path, but is not an
untitled local document: even a matching recovery document ID creates a
separate local buffer rather than replacing that remote tab. Its source identity,
read-only policy and any pending remote refresh remain attached to the original
remote model. Recovered local text can be saved normally and still obeys the
open-document capacity limit.

When a complete 32-document recovery set needs the last slot,
MDBM may retire its own untouched automatic Welcome/empty placeholder during
the same validated update. User-created or edited untitled documents retain
their capacity protection.

Recovery loading also constructs and validates document models, line indexes
and content hashes in the disk worker. The completion handler checks the
current workspace, pending saves, dirty conflicts and capacity before applying
those prepared models; it does not repeat full-document indexing or hashing.

Unreferenced **regular** content files are collected while holding the
publication guard. A directory, FIFO, device or symlink that merely has a
`content-<sha256>.bin`-shaped name is not treated as a deletable blob: it is
preserved rather than aborting unrelated snapshot publication. A referenced
non-regular blob remains unreadable and fails closed on restore/publication.
An unreferenced regular blob that cannot be *unlinked* (for example because
Windows still has an open file handle) is left in place and continues to
count toward the storage quota. A deduplicated diagnostic records deferred
cleanup, but publication may still proceed if the charged bytes fit.
In contrast, an orphan that cannot even be *statted* aborts publication
rather than silently undercounting its unknown size. Publication's storage
accounting is strict even if garbage collection was already suspended by an
unreadable manifest: inaccessible blob or archive metadata never disappears
from the quota calculation. An unsafe non-regular archive likewise prevents
publication until inspected or explicitly removed. The interactive inventory
remains best-effort so it can still display other archives and diagnostics.
If any archive cannot be inspected, automatic collection stops conservatively
because that archive might still reference useful content. Discarding the
unreadable archive explicitly makes later collection possible. The inventory
also exposes an explicit **Reclaim unreferenced recovery content** action.

## Ownership and publication

The primary instance holds a kernel lock on persistent `owner.guard` for its
lifetime: `flock` on POSIX and a byte-range lock on Windows. The guard is never
unlinked. Stale metadata inspection and new ownership publication occur under
that same guard, so simultaneous reapers cannot unlink a newly acquired
owner's metadata. Ownership JSON is fully written and flushed before an atomic
no-clobber hard link publishes it. A crash cannot leave a partially written
new ownership record.

On POSIX, both kernel guard files are opened with `O_NONBLOCK` and
`O_NOFOLLOW` before their descriptor types are validated. This avoids
blocking on an externally substituted FIFO/device at `owner.guard` or
`recovery.guard` before the regular-file test runs. This flag does **not**
make requested blocking kernel-lock acquisition nonblocking: lock contention
still follows the caller's explicit blocking policy. Special-file guards
fail closed; existing snapshots are not removed. Windows retains descriptor
validation and its documented path-level reparse-point limitations.

Modern ownership records identify this protocol. Acquiring the unheld kernel
guard proves a modern owner has gone even if its recorded PID was reused.
Unversioned legacy records still receive the conservative, non-signalling
process-liveness check. Unknown or inaccessible legacy owners are retained.

Closing a `StateStore` permanently disables that object before it releases
its kernel ownership. A closed follower cannot subsequently clear, rewrite or
read a recovery slot that a primary has reclaimed after its lease was removed;
ordinary disabled-state writes remain inert and direct recovery transactions
reject access. Repeated close is harmless. Workers must still be drained before
closing the store, as the interactive shutdown path does.

Other instances use their own recovery slots and leases. A *missing*
tokenized lease permits the owner to treat a foreign archive as stale, but an
*existing unreadable or inconsistent* lease is not evidence that the process
exited: the archive remains protected. This includes dangling lease symlinks:
MDBM checks whether the directory entry exists without following its target,
and treats filesystem metadata/permission errors as unknown ownership rather
than proof of absence. The same fail-closed check applies to
explicit removal of a damaged foreign archive. Only a demonstrably dead
valid process PID or an actually removed lease permits that reclamation;
invalid/unknown PIDs are preserved conservatively. A lease's `primary`
flag is not independent proof that its process exited: a live follower whose
lease is incorrectly marked primary remains protected even when `lock.json`
names the actual primary. Stale primary-marked leases with a demonstrably dead
PID remain reclaimable. This conservatively retains some PID-reuse cases rather
than risk overwriting unsaved text.
Every manifest/blob
publication, restore read, removal and garbage collection uses a separate
`recovery.guard`, serializing these operations across primary and secondary
instances. This prevents collection from deleting a blob between another
instance's content write and manifest publication. The UI queues these disk
operations with its persistence worker; only completion handlers mutate live
workspace state.

A confirmed **Restore** selection is versioned as well as an explicit
discard: its disk worker compares the previously inspected manifest metadata
with the current metadata while holding `recovery.guard`, before hydrating
text or updating any open buffer. If another instance has replaced that
archive, restore rejects the stale selection; it neither loads the replacement
nor consumes or rewrites the archive. This applies to v3 and bounded legacy
v1/v2 snapshots. A matching legacy archive may need a second bounded JSON
read for metadata verification. The guard covers the read transaction, not the
subsequent UI scheduling delay; a cooperating writer can still publish a new
revision *after* the verified read. In that case, subsequent guarded archive
consumption rechecks its original version and cannot delete the successor.

A live owner's archive is never replaceable by another instance through the
storage publication API. A secondary instance may update only its own
lease-token recovery slot; any existing unreadable archive is preserved for
explicit inspection rather than silently overwritten. Partial archive
replacement holds the publication guard from ownership verification through
manifest publication and orphan collection. Explicit discard and the inventory
UI's mutability check also honor a live follower lease identified by the
tokenized archive *filename*, independently of the manifest's owner fields.
An otherwise parseable archive with missing or inconsistent owner metadata
cannot be discarded or partially replaced while its original follower is live.
The primary may explicitly discard it only after that follower's lease is
demonstrably released. See
[Recovery transaction continuation](RECOVERY_TRANSACTION_CONTINUATION_2026-11-03.md).

The generic `StateStore.write` entry point also enforces this boundary. Names
matching `recovery.json` or `recovery-<token>.json` are accepted only with
supported recovery envelopes; invalid, non-object and future-version payloads
raise an explicit error without creating or replacing a file. They can never
fall through to ordinary JSON publication and bypass `recovery.guard` or the
live-owner check. Only the kernel-lock owner may publish the shared
`session.json`; secondary instances still read the session and publish their
own recovery slots, but cannot overwrite the primary's session on disk.
`lock.json` and tokenized `lease-*.json` records are private to the store
lifecycle and cannot be written through generic `StateStore.write`, because
forged owner metadata could make a live recovery archive appear reclaimable.
The primary's ordinary session writes remain supported.


Content-addressed `content-<sha256>.bin` files are likewise excluded from generic
JSON publication. These bytes can be created or repaired only while publishing
a validated recovery manifest under `recovery.guard`; an ordinary state write
cannot corrupt shared text referenced by multiple recovery archives.

Recovery manifest, content and ordinary state-JSON reads validate the
opened descriptor as a regular file, rather than trusting a path stat before
opening. This includes `lock.json` during owner startup and tokenized leases
during recovery-slot ownership checks: a present but unreadable special-file
lease must still be treated as possibly live, without indefinitely holding
`recovery.guard`. POSIX opens also use non-blocking and no-follow flags so
FIFOs/devices and replacement symlinks cannot stall or redirect these reads.
Windows retains path-level symlink/junction checks and descriptor validation;
atomic no-follow reparse-point opening is not claimed there. Unsafe material
fails closed for inspection/publication, without silently replacing the
manifest. POSIX regressions cover FIFO manifests and content blobs, while
the ordinary Windows regression and installed-wheel matrix remains required.
Additional POSIX regressions cover FIFO lease records and owner startup; no
claim is made that untrusted external processes cannot mutate the state folder.


### Fingerprint validation before publication

Every recovery writer, including guarded partial replacement, now applies the
same optional file-fingerprint structural validation used by Restore.
Non-null fingerprints require the exact five fields `sha256`, `size`,
`mtime_ns`, `inode` and `device`, a lowercase 64-hex SHA-256 value,
and nonnegative **integer** metadata (booleans are not accepted as integers).
This check happens before blob writes, garbage collection and manifest
publication. A malformed fingerprint therefore cannot replace a readable
archive containing unsaved text merely to fail later during Restore. Null
fingerprints remain supported for unsaved/new files. This is structural
validation, not a claim that a saved source file still matches the fingerprint;
the existing file-conflict checks retain that responsibility.

### Unreadable archive deletion precondition

The storage API now requires the inspected, regular-file revision tuple for
**every** `discard_recovery(..., allow_invalid=True)` operation. Calling it
without `expected_unreadable` fails before any filesystem mutation, even if
the current archive is already corrupt. The interactive inventory obtains this
identity under `recovery.guard` and passes it with explicit discard confirmation.
The same guard then protects comparison, live-owner checks and unlink. This
prevents an unchecked programmatic call from deleting a replacement that is
*also* unreadable. Legacy internal callers must inspect first; there is no
unversioned destructive fallback. This is an application-level cooperative
revision check, not a defence against a hostile writer forging inode metadata.

## Guarded exit and workspace changes

Session publication shares the reader's 1 MiB encoded-JSON limit. Before any
replacement, an oversized session is rejected with a visible persistence error
and the previous record is retained. Document IDs, paths, saved fingerprints
and recovery source text are never shortened to make a state record fit.

Disposable navigation preferences have their own smaller budgets. Each
document retains its own deterministic prefix of collapsed-heading keys;
expanded-directory key lists use the same 16 KiB ASCII-escaped JSON budget.
Values longer than the reader accepts are omitted. Filter text retains a
prefix fitting 1 KiB of encoded JSON and the existing 1,024-character limit.
Ordinary navigation values round-trip unchanged, and these persistence limits
do not modify the live workspace's navigation. This prevents accumulated
Unicode headings, directory expansions or long filters from making a session
unreadable or crowding unsaved source out of a recovery manifest.

Selecting that prefix first bounds candidates by a conservative encoded-size
minimum, then applies the exact JSON budget. Large accumulated key sets do not
require sorting thousands of keys that cannot fit. The earliest excluded key
continues to block later keys, so a shorter later key never changes the
deterministic sorted-prefix contract. Unicode escaping, duplicate values and
the 4,096-item ceiling retain their previous results.

Quit and Change workspace root recheck the complete current document set after
each asynchronous save. A document created or first edited while another save
runs receives its own Save / Discard / Cancel choice before the action can close
its workspace or clear active recovery. A Discard choice authorizes only that
model's current edit generation: editing an earlier discarded buffer while a
later buffer saves requires a new choice. Unchanged approved discards are not
prompted repeatedly. Cancel retains the buffers and existing recovery archive.

The same revision check applies to explicitly scoped document guards, such as
Trash, while keeping unrelated buffers outside that operation's selection.
Changing the workspace object cancels an older continuation rather than applying
its decision to the replacement workspace. Actual file writes still use their
captured source snapshots and normal disk-conflict checks.

Shutdown first drains accepted disk work and acknowledges completed saves,
then independently attempts the final recovery and session writes. Failure of
one does not skip the other. An earlier recovery archive remains available
when its replacement cannot be published, and ownership is released after the
attempts. A completed explicit Discard is final: a later session-write failure
does not recreate that discarded text.

The process-crash regression suite terminates a real child process immediately
before and after blob or manifest replacement, and before and after source
creation/replacement. On restart it checks the complete old or new content,
archive identity, blob reachability and kernel-owner reclamation. A concurrent
follower continues publishing a different workspace through the primary's
death and replacement. These cases exercise abrupt process termination without
Python cleanup; they do not simulate power failure or storage hardware behavior.

Final persistence failures are reported on standard error and make an otherwise
normal CLI exit return code 2. An original terminal exception is preserved;
KeyboardInterrupt still returns 130 and reports the failed component instead
of claiming the latest unsaved text was retained. Interrupted startup loading
keeps its existing session-preservation guard during these final writes.
An accepted source Save that first reports an error or disk conflict during
the final drain is included with its destination in the shutdown report, even
when recovery successfully retains that document's text. Failures already
displayed and handled while the application was open do not invalidate a later
successful explicit Discard and exit.
