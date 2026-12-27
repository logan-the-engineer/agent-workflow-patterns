"""Genericized fail-closed claim validator over a verified fact base.

Genericized example inspired by the workflow; not the private system.

A claim document starts with a provenance line carrying the canonical hash of the
fact base it was built from. The validator refuses anything it cannot back with an
approved fact: numbers, month-year dates, configured lexicon terms, email addresses,
and URLs. Only facts marked verified and approved count. Claim strength is preserved:
a plain number in the fact base does not back a claim that adds a plus sign or a
percent sign.

Usage:
    python3 claim_check.py --factbase factbase.json --document claims.txt [--json]

Exit codes: 0 pass, 1 violations found, 2 invalid fact base or unreadable file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

PROVENANCE_RE = re.compile(
    r"^<!--\s*provenance:\s*factbase_sha256=([0-9a-f]{64})\s*-->$"
)
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
DATE_RE = re.compile(r"\b(?:" + "|".join(MONTHS) + r")\s+\d{4}\b")
NUMBER_RE = re.compile(
    r"(?<![\w.])\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"(?:st|nd|rd|th)?[kKmMbBxX]?%?\+?(?![\w])"
)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL_RE = re.compile(r"https?://\S+|www\.\S+")
REQUIRED_FACT_KEYS = ("fact_id", "kind", "normalized", "status", "approved")


@dataclass(frozen=True)
class Violation:
    kind: str
    token: str
    detail: str


def canonical_sha256(facts: list[dict]) -> str:
    """Hash the fact base over its identity, kind, value, status and approval."""
    canonical = sorted(
        (
            {
                "fact_id": fact["fact_id"],
                "kind": fact["kind"],
                "normalized": fact["normalized"],
                "status": fact["status"],
                "approved": bool(fact["approved"]),
            }
            for fact in facts
        ),
        key=lambda row: row["fact_id"],
    )
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _validate_factbase(document) -> tuple[list[dict], list[str]]:
    if not isinstance(document, dict) or not isinstance(document.get("facts"), list):
        raise ValueError("fact base must be an object with a 'facts' list")
    lexicon = document.get("lexicon", [])
    if not isinstance(lexicon, list) or not all(
        isinstance(term, str) and term for term in lexicon
    ):
        raise ValueError("'lexicon' must be a list of non-empty strings")
    facts = document["facts"]
    if not facts:
        raise ValueError("fact base has no facts")
    seen: set[str] = set()
    for fact in facts:
        if not isinstance(fact, dict):
            raise ValueError("each fact must be an object")
        for key in REQUIRED_FACT_KEYS:
            if key not in fact:
                raise ValueError(f"fact lacks required key {key!r}")
        if not isinstance(fact["normalized"], str) or not fact["normalized"]:
            raise ValueError(f"fact {fact['fact_id']!r} has an empty normalized value")
        if fact["fact_id"] in seen:
            raise ValueError(f"duplicate fact_id {fact['fact_id']!r}")
        seen.add(fact["fact_id"])
    return facts, lexicon


def check_claims(factbase_document, text: str) -> list[Violation]:
    """Return every claim token that is not backed by a verified, approved fact."""
    facts, lexicon = _validate_factbase(factbase_document)
    violations: list[Violation] = []
    expected_hash = canonical_sha256(facts)

    lines = text.splitlines()
    if not lines or not PROVENANCE_RE.match(lines[0].strip()):
        violations.append(
            Violation("provenance", "", "missing provenance header on the first line")
        )
        body = text
    else:
        found = PROVENANCE_RE.match(lines[0].strip()).group(1)
        if found != expected_hash:
            violations.append(
                Violation(
                    "provenance",
                    found,
                    f"fact base hash mismatch; expected {expected_hash}",
                )
            )
        body = "\n".join(lines[1:])

    approved = [
        fact
        for fact in facts
        if fact["status"] == "verified" and fact["approved"] is True
    ]
    numbers = {fact["normalized"] for fact in approved if fact["kind"] == "number"}
    dates = {fact["normalized"].lower() for fact in approved if fact["kind"] == "date"}
    terms = {fact["normalized"] for fact in approved if fact["kind"] == "term"}
    contacts = {fact["normalized"] for fact in approved if fact["kind"] == "contact"}

    masked = list(body)

    def blank(match) -> None:
        for index in range(match.start(), match.end()):
            masked[index] = " "

    for match in DATE_RE.finditer(body):
        token = match.group(0)
        if token.lower() not in dates:
            violations.append(
                Violation("date", token, "date is not backed by an approved fact")
            )
        blank(match)

    remaining = "".join(masked)
    for match in NUMBER_RE.finditer(remaining):
        token = match.group(0).lstrip("$")
        if token not in numbers:
            violations.append(
                Violation("number", token, "number is not backed by an approved fact")
            )
    for match in EMAIL_RE.finditer(body):
        token = match.group(0)
        if token not in contacts:
            violations.append(
                Violation("contact", token, "email is not backed by an approved fact")
            )
    for match in URL_RE.finditer(body):
        token = match.group(0).rstrip(".,;:)")
        if token not in contacts:
            violations.append(
                Violation("contact", token, "URL is not backed by an approved fact")
            )
    for term in lexicon:
        if term in terms:
            continue
        pattern = r"(?<!\w)" + re.escape(term) + r"(?!\w)"
        if re.search(pattern, body):
            violations.append(
                Violation("term", term, "term is not backed by an approved fact")
            )
    return violations


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Fail-closed claim validator over a verified fact base."
    )
    parser.add_argument("--factbase", required=True)
    parser.add_argument("--document", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        factbase_document = json.loads(Path(args.factbase).read_text(encoding="utf-8"))
        text = Path(args.document).read_text(encoding="utf-8")
        violations = check_claims(factbase_document, text)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"claim_check: error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(
            json.dumps(
                {
                    "ok": not violations,
                    "factbase_sha256": canonical_sha256(factbase_document["facts"]),
                    "violations": [asdict(violation) for violation in violations],
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        for violation in violations:
            print(f"{violation.kind}: {violation.token!r} - {violation.detail}")
        if not violations:
            print("PASS: every checked claim is backed by an approved fact")
    return 0 if not violations else 1


if __name__ == "__main__":
    raise SystemExit(main())
