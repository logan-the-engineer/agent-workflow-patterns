# Design notes

Five mechanisms carry most of the weight. Each note says what the mechanism is, why the obvious
alternative failed, and, where a sample exists, which tool in `tools/` demonstrates it.

## 1. A single-writer lease and idempotent turn markers

Every session that wants to write takes a lease before its turn begins and releases it when the
turn ends. The lease records the holder, the turn number, and the time it was acquired. A second
writer that arrives while the lease is live is refused with `LeaseHeld`; it does not take over, and
its caller waits and retries after release or expiry. A lease older than its timeout can be
reclaimed, so a crashed session does not block the workspace forever. Allocation and expiry checks
run under a short file lock, so two writers cannot both acquire the lease at once. The lease is
advisory: a writer whose turn outlives its timeout must stop, because the sample does not fence
writes.

Turn markers make retries safe. Before doing work, a turn records a marker keyed by holder and
turn number, created exclusively. If the marker already exists, the turn is a replay: the session
reads the existing marker and stops instead of doing the work twice. This matters because
automated schedulers retry, and a retried write is how duplicate records are born.

What the alternative cost: telling writers to be careful is not a mechanism. Two turns that start
at about the same time both believe they are the only writer, and nothing in the tooling
contradicts them.

Sample: `tools/lease.py`.

## 2. Append-only stores: event rows, locked appends, read-back

Shared records are append-only JSON Lines files. Every row names an operation and its data; state
is folded from the rows in file order. Nothing is edited or deleted in place. A correction is a
new row.

The appender takes an exclusive lock on the file, reads the file, allocates the next record id
from what it reads, validates the state transition, appends the encoded line, flushes it to disk,
and then reads the file back to confirm it contains exactly what was written. If the read-back
does not match, the append fails loudly. A record number chosen by reading the file outside the
lock is a collision waiting for the right interleaving. Append-only is a writer discipline
enforced by the locked appender, not tamper-evidence: the ledger records who supplied an answer
but does not authenticate it.

Why append-only: restoring an older snapshot succeeds silently and deletes every row added since
the snapshot, with no trace left in the file. When a shared store loses rows, the repair is to
re-append the rows that exist in the committed copy of the record but are missing from the working
file, in record order, not to write the snapshot back.

Sample: `tools/ledger.py`.

## 3. Isolated commits

A turn that commits stages its files in a private index composed from the branch tip and adds only
the paths the turn names. The default Git index is shared across writers in the same working tree,
so staging for one commit sweeps in whatever another session had already staged. A gate compares
the commit's path list with the named list and refuses anything else.

The same shared-worktree problem shows up in comparisons. A file can be present on a writer's
branch and still be reported missing when the check compares the working tree to whatever commit
happens to be checked out. The rule is to name the ref being compared and to compare against the
writer's own branch ref, never an unnamed checkout head.

Sample: none included; the commit builder and the ref rule are described only.

## 4. Fail-closed verification

Generated documents do not go out on trust. Each document starts with a provenance header carrying
a hash of the verified fact base it was built from. A validator scans the body and checks each
recognized number, month-year date, configured term, and contact detail against approved facts.
Only facts marked verified and approved count. Claim strength is preserved: a fact that says a
plain number does not support a claim that adds a plus sign or a percent sign. Matching is
token-level, so numbers glued to letters can escape and a backed number is not checked for
meaning. The hash detects a stale fact base or an edited document; it is a checksum, not a
signature.

The validator fails closed. An unbacked token is a violation, not a warning, and the command
exits non-zero. Negative tests for each kind of invented claim are part of the deliverable,
because the positive path is the easy half.

Sample: `tools/claim_check.py`.

## 5. An ask ledger, defaults, and blind expert panels

Anything that waits on a person is recorded as an ask: who is asking, who can answer, the
question, the recommendation, the default, and a reason for the default. The ask ledger is the
append-only store from note 2. An ask opens, and then it is answered, or its default applies, or
it is withdrawn; nothing moves a closed ask. Defaults keep the safe state in place when the person
is slow, and routing checks that every item has an owner who can be reached. Each routed item
also records whether it was delivered to a party that can be woken, so an unreachable target
stays visible rather than counting as pending.

For decisions that benefit from independent judgment, several reviewers are given separate
contexts and deliberately different lenses, for example a systems reviewer, a security reviewer,
and a communications reviewer. They receive the same frozen evidence and answer the same bounded
questions without seeing each other's findings. The session chairing the review verifies the
facts independently, reconciles the reports, ranks findings, keeps dissent visible, and routes
anything that needs authority back to the person. The panel is advisory; the person decides.

Sample: `tools/ledger.py` (the ask ledger is a specialization of it).
