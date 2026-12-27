"""Genericized append-only ask ledger with defaults and read-back append.

Genericized example inspired by the workflow; not the private system.

Each line of the JSON Lines file is an event row. State is folded from the rows in
file order. Appends take an exclusive lock, allocate the next id from the file at
write time, validate the transition, write the line, flush it to disk, and read the
file back to prove the line survived. Anything unexpected fails closed.
"""
from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

OPEN = "open"
ANSWERED = "answered"
DEFAULTED = "defaulted"
WITHDRAWN = "withdrawn"


class LedgerError(RuntimeError):
    """Raised when a ledger row or transition is invalid."""


class UnknownAsk(LedgerError):
    """Raised when an operation names an ask id that does not exist."""


class ReadbackError(LedgerError):
    """Raised when what was written is not what the file contains."""


@dataclass(frozen=True)
class Ask:
    id: str
    of: str
    question: str
    recommendation: str
    default: str
    kind: str
    state: str
    asked_at: str
    answer: str = ""
    answered_by: str = ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AskLedger:
    """Append-only ask ledger with a small state machine and read-back appends."""

    def __init__(self, path) -> None:
        self.path = Path(path)

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                handle.seek(0)
                content = handle.read()
                yield handle, content
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _load(self, content: str) -> dict[str, Ask]:
        state: dict[str, dict] = {}
        for lineno, raw in enumerate(content.splitlines(), start=1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise LedgerError(f"line {lineno} is not valid JSON: {exc}") from exc
            if not isinstance(row, dict) or "op" not in row:
                raise LedgerError(f"line {lineno} is not an event row")
            op = row["op"]
            if op == "ask":
                ask_id = row.get("id")
                if not isinstance(ask_id, str) or not ask_id.strip() or ask_id in state:
                    raise LedgerError(f"line {lineno}: missing or duplicate ask id")
                for field in ("of", "question", "recommendation", "default"):
                    if not isinstance(row.get(field), str) or not row[field].strip():
                        raise LedgerError(f"line {lineno}: ask {ask_id} lacks {field}")
                state[ask_id] = {
                    "id": ask_id,
                    "of": row["of"],
                    "question": row["question"],
                    "recommendation": row["recommendation"],
                    "default": row["default"],
                    "kind": row.get("kind", "auto"),
                    "asked_at": row.get("asked_at", ""),
                    "state": OPEN,
                    "answer": "",
                    "answered_by": "",
                }
            elif op in ("answer", "default", "withdraw"):
                ask_id = row.get("id")
                if ask_id not in state:
                    raise LedgerError(f"line {lineno}: unknown ask {ask_id!r}")
                current = state[ask_id]
                if current["state"] != OPEN:
                    raise LedgerError(
                        f"line {lineno}: ask {ask_id} is {current['state']}, cannot {op}"
                    )
                if op == "answer":
                    if not row.get("answer") or not row.get("by"):
                        raise LedgerError(f"line {lineno}: answer needs 'answer' and 'by'")
                    current["state"] = ANSWERED
                    current["answer"] = row["answer"]
                    current["answered_by"] = row["by"]
                elif op == "default":
                    current["state"] = DEFAULTED
                    current["answer"] = current["default"]
                    current["answered_by"] = "default"
                else:
                    current["state"] = WITHDRAWN
            else:
                raise LedgerError(f"line {lineno}: unknown op {op!r}")
        return {ask_id: Ask(**ask) for ask_id, ask in state.items()}

    def _append(self, handle, content: str, row: dict) -> str:
        if content and not content.endswith("\n"):
            raise LedgerError("ledger does not end with a newline; refusing to append")
        line = json.dumps(row, sort_keys=True)
        expected = content + line + "\n"
        handle.seek(0, os.SEEK_END)
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())
        handle.seek(0)
        actual = handle.read()
        if actual != expected:
            raise ReadbackError("append read-back did not match the expected file")
        return line

    def asks(self) -> dict[str, Ask]:
        with self._locked() as (_, content):
            return self._load(content)

    def get(self, ask_id: str) -> Ask:
        asks = self.asks()
        if ask_id not in asks:
            raise UnknownAsk(f"no ask {ask_id}")
        return asks[ask_id]

    def ask(
        self,
        of: str,
        question: str,
        recommendation: str,
        default: str,
        kind: str = "auto",
    ) -> Ask:
        for name, value in (
            ("of", of),
            ("question", question),
            ("recommendation", recommendation),
            ("default", default),
        ):
            if not isinstance(value, str) or not value.strip():
                raise LedgerError(f"an ask needs a non-empty {name}")
        with self._locked() as (handle, content):
            asks = self._load(content)
            numbers = [
                int(ask_id.split("-")[-1])
                for ask_id in asks
                if isinstance(ask_id, str)
                and ask_id.startswith("REQ-")
                and ask_id.split("-")[-1].isdigit()
            ]
            next_id = f"REQ-{max(numbers, default=0) + 1:04d}"
            asked_at = _now()
            row = {
                "op": "ask",
                "id": next_id,
                "of": of,
                "question": question,
                "recommendation": recommendation,
                "default": default,
                "kind": kind,
                "asked_at": asked_at,
            }
            self._append(handle, content, row)
            return Ask(
                id=next_id,
                of=of,
                question=question,
                recommendation=recommendation,
                default=default,
                kind=kind,
                state=OPEN,
                asked_at=asked_at,
            )

    def answer(self, ask_id: str, by: str, text: str) -> Ask:
        if not by or not text:
            raise LedgerError("an answer needs 'by' and 'text'")
        with self._locked() as (handle, content):
            asks = self._load(content)
            if ask_id not in asks:
                raise UnknownAsk(f"no ask {ask_id}")
            if asks[ask_id].state != OPEN:
                raise LedgerError(f"ask {ask_id} is {asks[ask_id].state}, cannot answer")
            row = {"op": "answer", "id": ask_id, "by": by, "answer": text, "at": _now()}
            self._append(handle, content, row)
        return self.get(ask_id)

    def apply_default(self, ask_id: str, reason: str = "") -> Ask:
        if not reason:
            raise LedgerError("applying a default needs a reason")
        with self._locked() as (handle, content):
            asks = self._load(content)
            if ask_id not in asks:
                raise UnknownAsk(f"no ask {ask_id}")
            if asks[ask_id].state != OPEN:
                raise LedgerError(
                    f"ask {ask_id} is {asks[ask_id].state}, cannot apply default"
                )
            row = {"op": "default", "id": ask_id, "reason": reason, "at": _now()}
            self._append(handle, content, row)
        return self.get(ask_id)

    def withdraw(self, ask_id: str, reason: str = "") -> Ask:
        if not reason:
            raise LedgerError("withdrawing an ask needs a reason")
        with self._locked() as (handle, content):
            asks = self._load(content)
            if ask_id not in asks:
                raise UnknownAsk(f"no ask {ask_id}")
            if asks[ask_id].state != OPEN:
                raise LedgerError(f"ask {ask_id} is {asks[ask_id].state}, cannot withdraw")
            row = {"op": "withdraw", "id": ask_id, "reason": reason, "at": _now()}
            self._append(handle, content, row)
        return self.get(ask_id)

    def state(self, ask_id: str) -> str:
        return self.get(ask_id).state
