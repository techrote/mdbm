# Trusted script lifecycle

MDBM runs only explicitly confirmed, allowlisted Python siblings. A script is
trusted code with the user's permissions. Process ownership prevents accidental
orphans and terminal hangs; it is not a security sandbox.

## Input and output

Each invocation uses the current interpreter, a fixed working directory and an
argument vector with no shell. Standard input is EOF, so a script cannot consume
keystrokes from the editor. Standard output and error share a continuously
drained pipe. The configured UTF-8 byte cap applies to captured output and launch
diagnostics; unsafe control characters are displayed as replacements. A partial
UTF-8 sequence at EOF is replaced rather than silently lost.

The child interpreter ignores inherited Python settings such as `PYTHONHOME`,
`PYTHONPATH` and `PYTHONIOENCODING`. This keeps an isolated application launch
from handing a broken or different Python import environment to its script.
UTF-8 mode is explicit. Approved sibling-module imports still work, and ordinary
program environment variables remain available to the trusted script.

## Process ownership

On POSIX the script starts in a new session and process group. Cancellation sends
TERM to that group, allows one second for exit/output drain, then sends KILL if
needed. Cleanup still addresses the group after its leader exits, because a
child may retain the inherited output pipe. Normal completion also cleans up
remaining members of the invocation's process group.

On Windows the parent creates an unnamed job with
`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. A small bootstrap blocks on a one-byte
standard-input gate until the child has been assigned to that job. Only then does
it execute the selected script, preserving arguments and sibling imports. Job
creation/assignment failure refuses execution. Closing the parent-held job handle
on cancellation, normal completion or process teardown terminates remaining job
members. No console-wide CTRL_C_EVENT is sent. This uses Windows nested-job support
available on the supported modern Windows versions.

The bootstrap prepends the script's directory while preserving configured runtime
import paths. A normal `-c` launch may have an empty current-directory slot, but
an isolated embedded interpreter starts with its standard-library ZIP instead.
Replacing that first entry removed `pkgutil` and broke otherwise valid portable
scripts. Cross-platform subprocess regressions run the exact gated bootstrap
with an isolated ZIP import path, sibling modules and spaced/Unicode arguments;
the relocated Windows evaluator also executes a real owned script.

The Windows job/structure definitions follow Microsoft's
[job-object documentation](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects),
[assignment API](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject),
and [extended limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information).
The separate bounded pipe reader avoids the inherited-pipe wait described by
[Python's subprocess documentation](https://docs.python.org/3.13/library/asyncio-subprocess.html).

## Cancellation and boundaries

Concurrent cancellation requests share one cleanup task. Cancellation before
launch prevents execution; cancellation during asynchronous creation retains the
process handle and cleans up the eventual child. A cancelled controller task also
performs cleanup. Completion means both process status and output cleanup have
settled, so the quit continuation does not reopen the same running-script prompt.

A trusted POSIX program can deliberately detach from its process group. Such a
process is outside this ownership mechanism. An escaped process retaining an
output handle cannot keep MDBM blocked indefinitely: after bounded cleanup the
reader closes its side and reports it. Arbitrary hostile subprocess containment
and forced cleanup of deliberately detached POSIX processes are not promised.

`tests/test_script_lifecycle.py` executes real subprocesses for descendant
cancellation, inherited output after leader exit, TERM-resistant children,
creation-time cancellation, stdin, argument/import preservation, output limits
and incomplete UTF-8. Platform-specific Windows job behavior requires the Windows
matrix, rather than inference from Linux results.
