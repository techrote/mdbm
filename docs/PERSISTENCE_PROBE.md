# Sustained workspace persistence probe

`tools/persistence_probe.py` is an opt-in development qualification tool. It is
outside normal pytest collection and has no effect on application startup or
normal test-suite duration. It uses the installed runtime dependencies and the
same private-state and serial-disk-worker implementations as an interactive
workspace.

Run a short qualification before a longer session:

```sh
python tools/persistence_probe.py --duration 30 --output /tmp/mdbm-persistence-30s
python tools/persistence_probe.py --duration 5400 --progress-seconds 30 \
  --output /tmp/mdbm-persistence-90m
```

The output directory must be new. `--source /path/to/mdbm.py` selects another
source checkout; the tool immediately copies that file to a read-only
`mdbm-frozen.py` in its output directory and imports that copy. The code tested
does not change if development continues in the original checkout. Every event
includes its SHA-256. `run.json` records the nearby Git revision and whether the
copied source exactly matched that revision's file; the source SHA is the
authoritative identity. No Git or network writes occur.

## Workload and independent checks

The default run keeps four documents open, each initially 128 KiB of normalized
UTF-8 source. Files vary between LF/CRLF and with/without a UTF-8 BOM. A seeded
random schedule replaces small ranges with ASCII, Unicode, escapes and newlines
at up to 20 edits per second. Document length stays bounded. Source strings
maintained by the probe are updated with Python string splices, independently
of `DocumentModel`'s editing, digest, baseline and recovery implementations.

The real disk worker has eight accepted-work slots by default. The workload
submits periodic and burst recovery snapshots, session records, round-robin
explicit Saves and inventory reads immediately cancelled with Esc. Replaceable
pending snapshots and cancelled read completions compete with ordinary writes.
Every successful Save is compared byte-for-byte with the exact independent
source string captured when it was submitted, including its newline/BOM policy.
The probe updates its saved-text oracle before allowing the controller's Save
completion to publish follow-up recovery.

Each progress checkpoint drains accepted work, publishes the latest recovery
and session state, and verifies document text, saved baselines, dirty flags,
source bytes, recovery text/digests/baselines/fingerprints, session document IDs
and active selection. Six retained archives mix legacy v1/v2 JSON and v3
manifests. Their content hashes, device/inode, byte sizes and modification
timestamps must remain unchanged throughout normal writes, garbage collection,
restart, Restore and final clean exit.

After the workload, the tool closes the first owner with dirty recovery intact,
reopens the workspace, accepts its actual recovery prompt and checks every
restored document against the independent oracle. It then explicitly discards
the probe's current temporary edits through the normal guarded Quit flow and
verifies that its disk thread, active recovery, owner record and leases were
released. Retained historical archives must still be intact.

## Reports and bounds

`progress.jsonl` contains periodic JSON events, immediate failure records and
the final outcome. `summary.json` includes operation totals, all recorded
failures up to the bounded detail limit, retained-archive identities, restart
and teardown results, and resource peaks. Exit code 0 requires all checks and
the final restart/teardown sequence to succeed; a failure returns 1. The tool
stops generating edits after an observed integrity failure, drains accepted
work where possible and records any further teardown failure.

Progress records include accepted queue peaks, recovery metadata cache entries
and encoded-byte usage, current/peak Python allocations from `tracemalloc`,
Linux resident memory when `/proc` is available, undo-history lengths, temporary
file count/bytes and independent saved-source SHA-256 values. Python allocation
measurements exclude some interpreter/native allocations; Linux RSS includes
the interpreter and dependencies. The oracle and tracing add their own memory
and CPU costs. These are resource trends for this workload, not an end-to-end
terminal latency measurement or a universal memory limit.

Temporary documents and state live under `/tmp` by default where available;
`--temp-dir` selects another temporary volume. The workspace is removed on
completion unless `--keep-on-failure` is explicitly requested and a failure
occurred. Reports and the frozen source remain in the chosen output directory.
The workload limits documents to 16, initial source to 1 MiB each, retained
archives to 32, and duration to 24 hours. Progress spacing automatically prevents
more than approximately 4,096 periodic reports, with an additional hard 32 MiB
JSONL output limit. No unbounded file history is generated.

Use `--seed`, `--documents`, `--document-bytes`, `--edit-hz`,
`--retained-archives`, `--queue-capacity` and `--progress-seconds` to reproduce
or vary a recorded workload. A fixed seed reproduces edit choices; exact timing,
coalescing and operation counts depend on the machine and filesystem.

## Scope

This tool qualifies one running process and its actual local persistence
transactions, including re-acquiring ownership after a controlled restart. It
does not drive a physical terminal, run the preview/search/network workers,
simulate arbitrary hostile filesystem mutation, start concurrent OS processes,
or prove durability across power loss. Dedicated regression tests cover those
separate boundaries, including cross-process ownership and versioned recovery
selection. A long run should supplement those tests, not replace them.

## Navigation metadata comparison

`tools/navigation_persistence_benchmark.py` separately measures construction of
session metadata for long-lived workspaces with accumulated navigation keys:

```sh
PYTHONHASHSEED=0 python tools/navigation_persistence_benchmark.py \
  --baseline BASELINE_COMMIT --candidate CANDIDATE_COMMIT \
  --output /tmp/mdbm-navigation-comparison.json
```

Both `mdbm.py` files are read from Git and frozen before import. The report
records each full runtime SHA-256 and Git revision, the helper's own SHA-256,
dependency versions, hash seed and exact selection-function source. The
default workload has 32 documents, each retaining 20,000 distinct keys with
100 Unicode characters per key. Document IDs and source text are fixed. After
one warmup per runtime, five samples alternate baseline/candidate ordering.
`--documents`, `--keys`, `--unicode-characters` and `--samples` vary the bounded
workload; at least three samples are required.

Every sample must retain the same whole-session encoded bytes. The final
comparison requires byte-equivalent baseline/candidate sessions, unchanged
live key sets and unchanged document identities/source text. Private state is
disabled and its absence is checked. The temporary workspace and frozen source
copies are removed after the comparison; the JSON report remains. This measures
metadata construction, excluding disk writes, parsing, terminal rendering and
network work. Hash seed and machine load affect timings.

The recorded [navigation-prefix comparison](verification/navigation-persistence-prefix-2026-12-08.json)
contains the baseline/candidate identities, all sample times and correctness
checks for the bounded sorted-prefix change.
