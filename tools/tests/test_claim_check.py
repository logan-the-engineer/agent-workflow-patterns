"""Tests for the genericized fail-closed claim validator."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools import claim_check  # noqa: E402

SCRIPT = ROOT / "tools" / "claim_check.py"


def make_facts() -> list[dict]:
    return [
        {
            "fact_id": "F-1",
            "kind": "number",
            "normalized": "400+",
            "status": "verified",
            "approved": True,
        },
        {
            "fact_id": "F-2",
            "kind": "date",
            "normalized": "December 2026",
            "status": "verified",
            "approved": True,
        },
        {
            "fact_id": "F-3",
            "kind": "term",
            "normalized": "Python",
            "status": "verified",
            "approved": True,
        },
        {
            "fact_id": "F-4",
            "kind": "contact",
            "normalized": "person@example.com",
            "status": "verified",
            "approved": True,
        },
        {
            "fact_id": "F-5",
            "kind": "contact",
            "normalized": "https://example.com/profile",
            "status": "verified",
            "approved": True,
        },
        {
            "fact_id": "F-6",
            "kind": "number",
            "normalized": "97%",
            "status": "unverified",
            "approved": False,
        },
    ]


def make_factbase(facts: list[dict] | None = None) -> dict:
    return {"facts": make_facts() if facts is None else facts, "lexicon": ["Python", "Kubernetes"]}


def make_document(body: str, hash_value: str | None = None, facts: list[dict] | None = None) -> str:
    factbase = make_factbase(facts)
    if hash_value is None:
        hash_value = claim_check.canonical_sha256(factbase["facts"])
    return f"<!-- provenance: factbase_sha256={hash_value} -->\n{body}\n"


class ClaimCheckTests(unittest.TestCase):
    def test_backed_claims_pass(self):
        factbase = make_factbase()
        text = make_document(
            "Handled 400+ cases in December 2026 with Python; contact "
            "person@example.com or https://example.com/profile.",
            facts=factbase["facts"],
        )
        self.assertEqual(claim_check.check_claims(factbase, text), [])

    def test_invented_number_fails(self):
        factbase = make_factbase()
        text = make_document("Handled 900+ cases.", facts=factbase["facts"])
        violations = claim_check.check_claims(factbase, text)
        self.assertEqual([(v.kind, v.token) for v in violations], [("number", "900+")])

    def test_strength_cannot_be_upgraded(self):
        facts = [fact for fact in make_facts() if fact["fact_id"] != "F-1"]
        facts.append(
            {
                "fact_id": "F-7",
                "kind": "number",
                "normalized": "400",
                "status": "verified",
                "approved": True,
            }
        )
        factbase = make_factbase(facts)
        self.assertEqual(
            claim_check.check_claims(factbase, make_document("Handled 400 cases.", facts=facts)),
            [],
        )
        violations = claim_check.check_claims(
            factbase, make_document("Handled 400+ cases.", facts=facts)
        )
        self.assertEqual([(v.kind, v.token) for v in violations], [("number", "400+")])

    def test_suffix_and_ordinal_tokens_are_not_backed_by_bare_numbers(self):
        facts = make_facts() + [
            {
                "fact_id": "F-8",
                "kind": "number",
                "normalized": "10",
                "status": "verified",
                "approved": True,
            },
            {
                "fact_id": "F-9",
                "kind": "number",
                "normalized": "5",
                "status": "verified",
                "approved": True,
            },
        ]
        factbase = make_factbase(facts)
        violations = claim_check.check_claims(
            factbase, make_document("10x faster and 5th place.", facts=facts)
        )
        self.assertEqual(
            sorted((v.kind, v.token) for v in violations),
            [("number", "10x"), ("number", "5th")],
        )

    def test_unapproved_fact_does_not_back_a_claim(self):
        factbase = make_factbase()
        violations = claim_check.check_claims(
            factbase, make_document("Reached 97% coverage.", facts=factbase["facts"])
        )
        self.assertEqual([(v.kind, v.token) for v in violations], [("number", "97%")])

    def test_unbacked_date_fails(self):
        factbase = make_factbase()
        violations = claim_check.check_claims(
            factbase, make_document("Graduated May 2027.", facts=factbase["facts"])
        )
        self.assertEqual([(v.kind, v.token) for v in violations], [("date", "May 2027")])

    def test_unbacked_lexicon_term_fails(self):
        factbase = make_factbase()
        violations = claim_check.check_claims(
            factbase, make_document("Used Kubernetes with Python.", facts=factbase["facts"])
        )
        self.assertEqual([(v.kind, v.token) for v in violations], [("term", "Kubernetes")])

    def test_missing_provenance_fails(self):
        factbase = make_factbase()
        violations = claim_check.check_claims(factbase, "Handled 400+ cases.\n")
        self.assertEqual([v.kind for v in violations], ["provenance"])

    def test_stale_provenance_hash_fails(self):
        factbase = make_factbase()
        text = make_document("Handled 400+ cases.", hash_value="0" * 64, facts=factbase["facts"])
        violations = claim_check.check_claims(factbase, text)
        self.assertEqual([v.kind for v in violations], ["provenance"])

    def test_unbacked_email_and_url_fail(self):
        factbase = make_factbase()
        violations = claim_check.check_claims(
            factbase,
            make_document(
                "Write to other@example.com or visit https://example.org/other.",
                facts=factbase["facts"],
            ),
        )
        self.assertEqual(
            sorted((v.kind, v.token) for v in violations),
            [("contact", "https://example.org/other"), ("contact", "other@example.com")],
        )

    def test_bad_factbase_is_refused(self):
        facts = make_facts()
        del facts[0]["normalized"]
        with self.assertRaises(ValueError):
            claim_check.check_claims(make_factbase(facts), "text")
        duplicated = make_facts() + [dict(make_facts()[0])]
        with self.assertRaises(ValueError):
            claim_check.check_claims(make_factbase(duplicated), "text")
        with self.assertRaises(ValueError):
            claim_check.check_claims({"facts": []}, "text")

    def test_cli_exit_codes_and_json_output(self):
        factbase = make_factbase()
        good = make_document("Handled 400+ cases.", facts=factbase["facts"])
        bad = make_document("Handled 900+ cases.", facts=factbase["facts"])
        with tempfile.TemporaryDirectory() as tmp:
            fb_path = Path(tmp) / "factbase.json"
            fb_path.write_text(json.dumps(factbase), encoding="utf-8")
            good_path = Path(tmp) / "good.txt"
            good_path.write_text(good, encoding="utf-8")
            bad_path = Path(tmp) / "bad.txt"
            bad_path.write_text(bad, encoding="utf-8")

            ok = subprocess.run(
                [sys.executable, str(SCRIPT), "--factbase", str(fb_path), "--document", str(good_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertIn("PASS", ok.stdout)

            failed = subprocess.run(
                [sys.executable, str(SCRIPT), "--factbase", str(fb_path), "--document", str(bad_path), "--json"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(failed.returncode, 1)
            payload = json.loads(failed.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(
                [(v["kind"], v["token"]) for v in payload["violations"]], [("number", "900+")]
            )

            missing = subprocess.run(
                [sys.executable, str(SCRIPT), "--factbase", str(Path(tmp) / "nope.json"), "--document", str(good_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
