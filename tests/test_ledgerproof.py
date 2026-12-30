import copy
import json
import random
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from ledgerproof import InputError, parse_export, reconcile

ROOT = Path(__file__).resolve().parents[1]


def fixture(name="clean"):
    return parse_export((ROOT / "examples" / (name + ".json")).read_bytes())


def codes(report):
    return [f.code for f in report.findings]


class ReconciliationTests(unittest.TestCase):
    def test_clean_split_settlement(self):
        r = reconcile(fixture())
        self.assertTrue(r.passed)
        self.assertEqual((r.postings_read, r.statement_rows_read), (4, 1))
        self.assertEqual((r.match_groups, r.matched_groups), (1, 1))

    def test_difference_direction(self):
        r = reconcile(fixture("difference"))
        self.assertFalse(r.passed)
        self.assertEqual(r.to_dict()["findings"], [{
            "code": "amount_mismatch", "source": "comparison", "key": "batch-001",
            "currency": "INR", "ledger_minor": 9750, "statement_minor": 9650,
            "difference_minor": 100,
        }])

    def test_ledger_lower_than_statement(self):
        doc = fixture()
        doc["statement"][0]["amount_minor"] = 9800
        self.assertEqual(reconcile(doc).findings[0].difference_minor, -50)

    def test_repeated_id_must_not_pass_even_when_balances_match(self):
        doc = fixture()
        doc["postings"] *= 2
        doc["statement"] *= 2
        r = reconcile(doc)
        self.assertFalse(r.passed)
        self.assertEqual((r.match_groups, r.matched_groups), (1, 1))
        self.assertEqual(codes(r), ["duplicate_entry_id"] * 5)
        self.assertTrue(all(f.count == 2 for f in r.findings))

    def test_ids_are_per_source(self):
        doc = fixture()
        doc["statement"][0]["entry_id"] = "p01"
        self.assertTrue(reconcile(doc).passed)

    def test_distinct_statement_entries_can_be_netted(self):
        doc = fixture()
        doc["statement"] = [
            {"entry_id":"s01", "reference":"batch-001", "currency":"INR", "amount_minor":10000},
            {"entry_id":"s02", "reference":"batch-001", "currency":"INR", "amount_minor":-250},
        ]
        self.assertTrue(reconcile(doc).passed)

    def test_same_reference_multiple_currencies_isolated(self):
        doc = fixture()
        doc["statement"][0]["currency"] = "USD"
        r = reconcile(doc)
        self.assertEqual(codes(r), ["missing_in_ledger", "missing_in_statement"])
        self.assertEqual([f.currency for f in r.findings], ["USD", "INR"])
        self.assertEqual([f.difference_minor for f in r.findings], [-9750, 9750])
        self.assertNotIn("ledger_minor", r.findings[0].to_dict())
        self.assertNotIn("statement_minor", r.findings[1].to_dict())

    def test_journal_never_nets_across_currencies(self):
        doc = fixture()
        doc["postings"][1]["currency"] = "USD"
        r = reconcile(doc)
        self.assertEqual(codes(r), ["single_account_journal"] * 2 + ["unbalanced_journal"] * 2)
        self.assertEqual(r.matched_groups, 1)

    def test_equal_but_incomplete_journal_fails(self):
        doc = fixture()
        doc["postings"].pop(1)
        r = reconcile(doc)
        self.assertEqual(codes(r), ["single_account_journal", "unbalanced_journal"])
        self.assertEqual(r.findings[-1].ledger_minor, 10000)
        self.assertEqual(r.matched_groups, 1)

    def test_other_accounts_do_not_enter_comparison(self):
        doc = fixture()
        doc["postings"][1]["reference"] = "unrelated"
        self.assertTrue(reconcile(doc).passed)

    def test_zero_present_not_missing(self):
        doc = fixture()
        doc["postings"][2]["amount_minor"] = -10000
        doc["postings"][3]["amount_minor"] = 10000
        doc["statement"][0]["amount_minor"] = 0
        self.assertTrue(reconcile(doc).passed)
        doc["statement"][0]["reference"] = "other"
        r = reconcile(doc)
        self.assertEqual(codes(r), ["missing_in_ledger", "missing_in_statement"])
        self.assertEqual([f.difference_minor for f in r.findings], [0, 0])

    def test_large_totals_exact(self):
        doc = fixture()
        amount = 2**63 - 1
        doc["postings"][0]["amount_minor"] = doc["postings"][2]["amount_minor"] = amount
        doc["postings"][1]["amount_minor"] = doc["postings"][3]["amount_minor"] = -amount
        doc["statement"][0]["amount_minor"] = amount
        r = reconcile(doc)
        self.assertEqual(r.findings[0].ledger_minor, amount * 2)
        self.assertEqual(r.findings[0].difference_minor, amount)

    def test_deterministic_under_reordering(self):
        doc = fixture()
        doc["postings"] += copy.deepcopy(doc["postings"])
        doc["statement"][0]["currency"] = "JPY"
        expected = reconcile(doc).to_dict()
        for seed in range(10):
            random.Random(seed).shuffle(doc["postings"])
            self.assertEqual(reconcile(doc).to_dict(), expected)

    def test_empty_sources_fail(self):
        doc = fixture()
        doc.update(postings=[], statement=[])
        self.assertEqual(codes(reconcile(doc)), ["empty_source", "empty_source"])

    def test_wrong_account_is_not_a_pass(self):
        doc = fixture()
        doc["control_account"] = "other-account"
        self.assertIn("control_account_absent", codes(reconcile(doc)))

    def test_output_is_new_and_input_is_unchanged(self):
        doc = fixture("difference")
        before = copy.deepcopy(doc)
        report = reconcile(doc)
        report.to_dict()["findings"].clear()
        self.assertEqual(doc, before)
        self.assertEqual(len(report.findings), 1)


class InputTests(unittest.TestCase):
    def test_amount_must_be_i64_not_bool_or_float(self):
        for value in (True, False, 1.0, "1", None, 2**63, -(2**63)-1):
            with self.subTest(value=value), self.assertRaises(InputError):
                doc = fixture()
                doc["postings"][0]["amount_minor"] = value
                reconcile(doc)

    def test_invalid_currency(self):
        for value in ("usd", "US", "", " USD", "IN1", "ÅBC", None):
            with self.subTest(value=value), self.assertRaises(InputError):
                doc = fixture()
                doc["statement"][0]["currency"] = value
                reconcile(doc)

    def test_unusable_identifiers(self):
        for value in ("", " p01", "p01 ", "p\n01", "q"*129, None, 5):
            with self.subTest(value=value), self.assertRaises(InputError):
                doc = fixture()
                doc["postings"][0]["entry_id"] = value
                reconcile(doc)

    def test_schema_version_not_coerced(self):
        for value in (True, 1.0, 0, "1"):
            with self.subTest(value=value), self.assertRaises(InputError):
                doc = fixture()
                doc["schema_version"] = value
                reconcile(doc)

    def test_unknown_and_missing_fields(self):
        doc = fixture()
        doc["postings"][0]["extra"] = "unused"
        with self.assertRaisesRegex(InputError, "unexpected"):
            reconcile(doc)
        doc = fixture()
        del doc["statement"][0]["currency"]
        with self.assertRaisesRegex(InputError, "currency"):
            reconcile(doc)

    def test_reference_required_for_control_account(self):
        doc = fixture()
        del doc["postings"][0]["reference"]
        with self.assertRaisesRegex(InputError, "required on control-account"):
            reconcile(doc)

    def test_array_bound(self):
        with patch("ledgerproof.core.MAX_ROWS_PER_SOURCE", 3), self.assertRaises(InputError):
            reconcile(fixture())

    def test_no_duplicate_keys(self):
        with self.assertRaisesRegex(InputError, "duplicate JSON"):
            parse_export('{"nested": {"a":1, "a":2}}')

    def test_invalid_json_and_encoding(self):
        for value in ('{"x":NaN}', '{"x":Infinity}', "[]", "false", b'\xff', "{", None):
            with self.subTest(value=value), self.assertRaises(InputError):
                parse_export(value)

    def test_enforces_encoded_size(self):
        with patch("ledgerproof.core.MAX_EXPORT_BYTES", 10), self.assertRaises(InputError):
            parse_export('{"x":"üüü"}')

    def test_row_type_and_container(self):
        for value in ([None], {}, None):
            with self.subTest(value=value), self.assertRaises(InputError):
                doc = fixture()
                doc["statement"] = value
                reconcile(doc)


class CLITests(unittest.TestCase):
    def run_cli(self, *args, data=None):
        return subprocess.run([sys.executable, "-m", "ledgerproof", *args], input=data,
                              capture_output=True, check=False)

    def test_cli_clean(self):
        proc = self.run_cli(str(ROOT / "examples/clean.json"))
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(json.loads(proc.stdout)["passed"])
        self.assertFalse(proc.stderr)

    def test_cli_stdin_findings(self):
        proc = self.run_cli("--pretty", "-", data=(ROOT / "examples/difference.json").read_bytes())
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(json.loads(proc.stdout)["passed"])

    def test_cli_bad_input(self):
        proc = self.run_cli("-", data=b"[]")
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(proc.stdout)
        self.assertEqual(json.loads(proc.stderr)["error"], "invalid_input")

    def test_cli_unavailable_path(self):
        proc = self.run_cli(str(ROOT / "examples/missing-input.json"))
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn(b"missing-input", proc.stderr)

    def test_cli_version(self):
        proc = self.run_cli("--version")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), b"0.1.0")


if __name__ == "__main__":
    unittest.main()
