"""Tests for the genericized append-only ask ledger."""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.ledger import (  # noqa: E402
    ANSWERED,
    DEFAULTED,
    OPEN,
    WITHDRAWN,
    AskLedger,
    LedgerError,
    UnknownAsk,
)


def open_ask(ledger: AskLedger, n: int = 1):
    return ledger.ask(
        of="reviewer",
        question=f"Question {n}?",
        recommendation="Do the safe thing.",
        default="Hold.",
    )


class LedgerTests(unittest.TestCase):
    def test_ask_requires_recommendation_and_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "asks.jsonl"
            ledger = AskLedger(path)
            with self.assertRaises(LedgerError):
                ledger.ask(of="reviewer", question="Why?", recommendation="", default="Hold.")
            with self.assertRaises(LedgerError):
                ledger.ask(of="reviewer", question="Why?", recommendation="Act.", default=" ")
            self.assertFalse(path.exists())

    def test_ids_are_allocated_from_the_file_at_write_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "asks.jsonl"
            first = open_ask(AskLedger(path), 1)
            second = open_ask(AskLedger(path), 2)
            third = open_ask(AskLedger(path), 3)
            self.assertEqual(
                [first.id, second.id, third.id], ["REQ-0001", "REQ-0002", "REQ-0003"]
            )
            self.assertEqual(len(AskLedger(path).asks()), 3)

    def test_answer_moves_open_to_answered_and_a_second_answer_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = AskLedger(Path(tmp) / "asks.jsonl")
            ask = open_ask(ledger)
            self.assertEqual(ask.state, OPEN)
            answered = ledger.answer(ask.id, by="owner", text="Approved.")
            self.assertEqual(answered.state, ANSWERED)
            self.assertEqual(answered.answer, "Approved.")
            self.assertEqual(answered.answered_by, "owner")
            with self.assertRaises(LedgerError):
                ledger.answer(ask.id, by="owner", text="Approved again.")
            self.assertEqual(ledger.state(ask.id), ANSWERED)

    def test_default_applies_when_the_ask_is_still_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = AskLedger(Path(tmp) / "asks.jsonl")
            ask = open_ask(ledger)
            defaulted = ledger.apply_default(ask.id, reason="Due date passed.")
            self.assertEqual(defaulted.state, DEFAULTED)
            self.assertEqual(defaulted.answer, "Hold.")
            self.assertEqual(defaulted.answered_by, "default")
            with self.assertRaises(LedgerError):
                ledger.answer(ask.id, by="owner", text="Too late.")

    def test_withdraw_and_unknown_ask(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = AskLedger(Path(tmp) / "asks.jsonl")
            ask = open_ask(ledger)
            withdrawn = ledger.withdraw(ask.id, reason="Duplicate.")
            self.assertEqual(withdrawn.state, WITHDRAWN)
            with self.assertRaises(UnknownAsk):
                ledger.answer("REQ-9999", by="owner", text="Nope.")
            with self.assertRaises(LedgerError):
                ledger.withdraw(ask.id, reason="Again.")

    def test_corrupt_or_partial_rows_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "asks.jsonl"
            path.write_text("{not json}\n", encoding="utf-8")
            with self.assertRaises(LedgerError):
                AskLedger(path).asks()
            path.write_text('{"op": "ask", "id": "REQ-0001"', encoding="utf-8")
            with self.assertRaises(LedgerError):
                open_ask(AskLedger(path))

    def test_non_string_ask_id_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "asks.jsonl"
            path.write_text(
                '{"op": "ask", "id": 123, "of": "reviewer", "question": "Q?", '
                '"recommendation": "Act.", "default": "Hold."}\n',
                encoding="utf-8",
            )
            with self.assertRaises(LedgerError):
                AskLedger(path).asks()

    def test_second_answer_row_in_a_handcrafted_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "asks.jsonl"
            rows = (
                '{"op": "ask", "id": "REQ-0001", "of": "reviewer", "question": "Q?", '
                '"recommendation": "Act.", "default": "Hold."}\n'
                '{"op": "answer", "id": "REQ-0001", "by": "owner", "answer": "Yes."}\n'
                '{"op": "answer", "id": "REQ-0001", "by": "owner", "answer": "Yes again."}\n'
            )
            path.write_text(rows, encoding="utf-8")
            with self.assertRaises(LedgerError):
                AskLedger(path).asks()

    def test_concurrent_appends_produce_unique_ids_and_intact_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "asks.jsonl"
            ids: list[str] = []
            errors: list[Exception] = []

            def worker(worker_id: int) -> None:
                ledger = AskLedger(path)
                try:
                    for item in range(10):
                        ask = ledger.ask(
                            of="reviewer",
                            question=f"Worker {worker_id} item {item}?",
                            recommendation="Act.",
                            default="Hold.",
                        )
                        ids.append(ask.id)
                except Exception as exc:  # pragma: no cover - failure path
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            self.assertEqual(len(ids), 40)
            self.assertEqual(len(set(ids)), 40)
            self.assertEqual(len(AskLedger(path).asks()), 40)


if __name__ == "__main__":
    unittest.main()
