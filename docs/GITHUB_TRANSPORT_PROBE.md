# GitHub transport and cache probe

The opt-in tools/github_transport_probe.py measures request completion,
cancellation, descriptor/thread retention, TLS validation and cache ownership.
It contacts loopback peers only. It sends no request to GitHub or another
external service and does not require GitHub credentials.

## Run

Use the project's Python environment, with the OpenSSL command available:

    python tools/github_transport_probe.py \
      --output docs/verification/github-transport-local.json

The output filename must not already exist. The --source option selects an
explicit mdbm.py; the default is the source beside this repository's tools
directory. The probe copies those bytes into a private temporary directory
before import. Its report records the source SHA-256, Git revision, whether the
source matches that revision, the probe script's SHA-256, Python and platform.

The defaults run 600 HTTP cycles, 600 primary cache writes, 200 secondary cache
write attempts, and 32 real TLS cases. For a quick harness check:

    python tools/github_transport_probe.py --cycles 6 --cache-writes 4 \
      --tls-repetitions 1 --output /tmp/github-probe-check.json

The --openssl option accepts an explicit executable path. OpenSSL creates two
ephemeral self-signed test certificates: one for api.github.com, and one
deliberately for the wrong hostname. Only the probe's private client context
trusts them. Certificates and private keys are deleted when the probe exits.
They are never included in the JSON report, distribution, or repository.

## HTTP cases

Each six-cycle group covers successful reads, close during a partial body,
drip-fed headers reaching the request deadline, HTTP 403, refused redirect,
and an authenticated proxy CONNECT followed by a public API request.

These cycles use actual TCP sockets, HTTP parsing and buffered response reads.
TLS is replaced only for this first section, with a stand-in that checks the
verified context and original API hostname. The separate TLS section uses
actual encrypted sockets.

The peer's captured requests must show no Authorization or Cookie header on
the API request. Proxy credentials must appear only on CONNECT. The peer sees
one API request, or a CONNECT and one API request; a redirect must never cause
another request. Failed reads must preserve valid stale content; closing the
client must produce a closed-client error instead of a stale-cache success.

Every other cycle disables the socket-shutdown wakeup. This checks the
cooperative wait path independently of how an operating system handles
cross-thread shutdown. The one-second close bound is unchanged. It catches the
Windows cancellation defect found by hosted tests, where relying on shutdown
alone left a timed body read blocked.

After each 100 cycles, the probe requires request and timer threads to return
to their baseline and compares open file-descriptor counts where /proc is
available. It records live RSS where supported and traced Python allocations.
The retained-allocation allowance is 512 KiB after warmup. These observations
are finite-run measurements, not a proof that every operating-system resource
or every possible workload is leak-free.

## Real TLS cases

The default real TLS section runs ten successful reads, ten closes during
partial bodies and ten drip-header deadlines. Shutdown wakeups are disabled in
every real TLS case. This exercises the guarded reader through actual
SSLSocket buffering and the nonblocking handshake.

Two additional cases require certificate rejection before any HTTP request:
an untrusted certificate and a trusted test certificate for the wrong hostname.
Default hostname checking and CERT_REQUIRED remain enabled. The DNS override
maps the allowed API authority to the local listener; it does not change the
hostname given to TLS verification.

The ordinary regression suite additionally covers interrupted sends, partial
writes, SSL operations that request the opposite readiness direction,
fixed-length and chunked bodies with idle intervals, and subprocess exit while
the host resolver remains blocked.

## Cache cases

A primary and secondary StateStore share a private temporary directory.
Primary writes must respect the entry and encoded-byte budgets. Memory byte
accounting must equal the sum of individual record accounting. Two hundred
secondary write attempts must leave the complete disk cache snapshot unchanged.
An additional write after cache closure must leave that snapshot unchanged.

The default 600 writes exceed the 128-entry budget repeatedly. This checks real
cache files and real ownership locks; it does not simulate physical power loss.
Local documents and recovery records are outside this probe's write namespace.

## Evidence and interpretation

The checked-in candidate report identifies the exact mdbm.py bytes used.
Use its source_matches_git_head field together with source_git_revision and
source_sha256 when comparing runs. A passing local report does not replace
the native Windows regression gate: the original shutdown-only implementation
passed Linux loopback and TLS probes but failed Windows's body-close assertion.

Earlier ad-hoc probes on a291d0b completed 600 HTTP cases and cache ownership
checks, and on e48f14c completed 32 real TLS cases. Those observations motivated
this reusable probe. The current report includes the subsequent portable
cancellation change and deliberately disables shutdown wakeups; it supersedes
the earlier local-only cancellation evidence.

DNS resolution and default certificate-store loading remain controlled by the
host. A cancellation or deadline that arrives during either prevents a late
result from starting a connection. The separate setup regression advances a
controlled clock inside TLS-context creation and verifies that an expired
request cannot reach DNS; the partial-header test arms its short deadline only
after a header barrier, independently of cold certificate-store loading.
The daemon network worker and timer do not keep the interpreter alive while a
resolver is still blocked. There is no claim that the operating system's DNS
call itself can be interrupted by this implementation.
