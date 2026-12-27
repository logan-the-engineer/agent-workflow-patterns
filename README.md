# Trustworthy records for an AI-assisted multi-agent workflow

**A sanitized case study: one-writer discipline, append-only records, and fail-closed checks for
agent sessions that share one repository.**

Designed and operated by Logan Lara. Implementation was drafted with AI coding assistants under my direction and review. All design decisions, approvals, and incident responses were mine.

> This is a genericized study. The private workflow is not included, and no private repository,
> logs, transcripts, prompts, or personal data are reproduced here. The sample tools are new,
> simplified implementations written for this study.

## The problem

Several AI coding assistants work in the same repository at the same time. Each session takes
turns: it reads shared state, edits files, and appends records that other sessions will read. A
turn can stop and resume later, and a scheduled run can retry a turn that already happened.

The failures that matter here are quiet ones. Two turns allocate the same record number. One
commit carries another session's uncommitted files. A shared log silently loses entries. A
generated document claims a number or a date that no evidence supports. None of these throws an
error when it happens; they surface later as a stale file, a missing row, or a claim that cannot be
defended.

This study shows the design responses that worked, with runnable examples of three of them: the
single-writer lease and turn markers, the append-only ask ledger with defaults, and the fail-closed
claim validator.

## Architecture

```mermaid
flowchart LR
  H["Human owner / operator"] --> P["Agent session"]
  P --> L["Single-writer lease<br/>and turn markers"]
  L --> W["Working tree"]
  W --> I["Isolated commit builder"]
  I --> R[("Repository")]
  P <--> A[("Append-only ask ledger")]
  A --> D["Defaults and decisions"]
  P --> C["Fail-closed claim validator"]
  F[("Verified fact base")] --> C
  C -->|"refuse on any unbacked claim"| W
  P --> E["Blind expert-panel review"]
```

## Roles and design constraints

- **Human owner and operator** approves one-way doors (publishing, sending, spending, deleting),
  sets the rules, and decides incident responses.
- **Agent sessions** propose and draft work. They do not widen their own authority.
- **One writer at a time.** A session holds a lease for the duration of a turn.
- **Append-only records.** Shared state is event rows; corrections are new rows, not rewrites.
- **Explicit ownership.** Every path has an owner, and a turn commits only the paths it names.
- **Fail-closed checks.** A check that cannot verify a claim stops the output instead of guessing.
- **Defaults on every question.** A question that waits on a person records the recommendation and
  the default, so silence leaves the safe state in place.
- **Advisory review, human decision.** Independent reviewers report findings; they do not edit.

## What is in this repository

| Path | What it shows |
|---|---|
| `docs/design-notes.md` | Five short notes on the mechanisms and the reasoning |
| `docs/failure-modes.md` | Five observed failure modes and the check that catches each |
| `tools/lease.py` | Single-writer lease with turn markers |
| `tools/ledger.py` | Append-only ask ledger with defaults and read-back append |
| `tools/claim_check.py` | Fail-closed claim validator over a verified fact base |
| `tools/tests/` | Unit tests and negative cases for all three tools |
| `NOTICE` | Authorship, AI-assistance statement, and limitations |

## Run the tests

From the repository root:

```bash
python3 -m unittest discover -s tools/tests -v
```

The tools use only the Python standard library and require a POSIX system (they use `fcntl` file locks).

## Limitations

- This is a personal workflow system and a study, not a production service: no external users, no
  service-level objectives, no scale claims.
- The sample tools are deliberately small and genericized. They demonstrate the patterns rather
  than reproduce the private originals.
- Every measured or quoted figure is either dated and reproducible by a command in this repository,
  or omitted. No measured metrics are claimed.
- The implementation was drafted with AI coding assistants under my direction and review; it is not
  presented as hand-written code.

## Out of scope

- The private workflow, its code, logs, prompts, transcripts and data.
- Multi-host coordination, tamper-evident storage and production incident response.
- Benchmarks, external users, service-level objectives or scale claims.
