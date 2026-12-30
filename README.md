# LedgerProof

[![Tests](https://github.com/akzarma/ledgerproof/actions/workflows/test.yml/badge.svg)](https://github.com/akzarma/ledgerproof/actions/workflows/test.yml) [![MIT License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Reconcile a settlement account against a statement, and check that its journals balance.** LedgerProof is a small Python library and command-line tool for offline financial reconciliation. It compares normalized, user-supplied exports by reference and currency. No credentials, service, network calls or runtime dependencies are required.

A payout batch posts 10,000 minor units and a fee of 250. The settlement statement should show 9,750. If the statement instead says 9,650, the journal can still balance perfectly. LedgerProof identifies the **100-minor-unit difference** and the affected reference. All examples here are fictional.

## Try it in a minute

Python 3.10+. Install from this source repository into a virtual environment:

```sh
git clone https://github.com/akzarma/ledgerproof.git
cd ledgerproof
python -m venv .venv
. .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install .
ledgerproof examples/clean.json
ledgerproof --pretty examples/difference.json   # exits 1: a finding is expected
```

The second export produces this finding:

```json
{"code":"amount_mismatch","source":"comparison","key":"batch-001","currency":"INR","ledger_minor":9750,"statement_minor":9650,"difference_minor":100}
```

Use a normalizer for your own export format and pipe the result to `ledgerproof -`. To embed the control instead of spawning a process:

```python
from pathlib import Path
from ledgerproof import InputError, parse_export, reconcile

document = parse_export(Path("examples/difference.json").read_bytes())
report = reconcile(document)
assert not report.passed
assert report.findings[0].difference_minor == 100
payload = report.to_dict()  # JSON-serializable
```

## Input contract

Supply **one control account and one complete, comparable window** for both sources. Map currencies, signs and external batch references before calling. Positive increases the control-account balance on both sides; do not use debit/credit labels with opposite meanings. Convert amounts to integer minor units with the correct exponent upstream (JPY and INR are not interchangeable). The library never uses FX, floating-point tolerances, fuzzy references or time-window guesses.

| Location | Required fields | Meaning |
| --- | --- | --- |
| Root | `schema_version`: 1, `control_account`, `postings`, `statement` | One JSON document; both source arrays required. |
| Each posting | `entry_id`, `journal_id`, `account`, `currency`, `amount_minor` | Include both sides of each complete journal. `reference` is required on the control account and optional elsewhere. |
| Each statement row | `entry_id`, `reference`, `currency`, `amount_minor` | Every row belongs to the selected account. Supply only that account's statement. |

Open [the complete, balanced example](examples/clean.json) or [a matching journal with a statement difference](examples/difference.json).

Identifiers are nonempty printable strings of at most 128 characters with no outer whitespace. They are case-sensitive and not normalized. Currencies must have exactly three uppercase ASCII letters; the caller owns the code list, precision and sign convention. Amounts are signed 64-bit JSON integers; sums use Python integers. Never route amounts through a floating-point JSON parser that cannot preserve them. Unexpected object fields and duplicate JSON object keys are rejected by the parser. The file reader accepts UTF-8 JSON up to 16 MiB, at most 100,000 rows per source. Calling `reconcile` on an already parsed mapping cannot detect duplicate JSON keys, nor can it enforce a pre-parse byte limit. Use `parse_export` at this boundary.

## What gets checked

1. **Completeness signals.** Empty sources fail the check. A nonempty ledger with no posting to the selected control account also fails. This conservative policy does not certify no-activity periods.
2. **Row identity.** Entry IDs must be unique within each source. A duplicate is reported with its count; all actual rows still contribute to the displayed totals. There is no guess about which copy is correct, and duplicates always prevent a passing report.
3. **Double-entry journals.** Every `(journal_id, currency)` group must net to zero and include at least two accounts. Non-control accounts are included here, not in the statement comparison. Cross-currency journals need balancing settlement or clearing legs per currency.
4. **Settlement matching.** Net control-account postings and statement rows separately by `(reference, currency)`. Distinguish an absent group from an actual zero-net group. Keep currencies separate even when references are identical. Output is deterministic for the same valid inputs, independent of row order.

| Finding | What to investigate |
| --- | --- |
| `empty_source`, `control_account_absent` | The cut-off, selected account or extraction completeness. |
| `duplicate_entry_id` | Replayed exports or a non-unique source key. |
| `unbalanced_journal`, `single_account_journal` | Incomplete journal legs or wrong account/sign/currency mappings. |
| `missing_in_ledger`, `missing_in_statement` | Timing, omitted batches or an incorrect reference. |
| `amount_mismatch` | Compare the net ledger and statement legs for the exact reference and currency. |

`difference_minor` is **ledger minus statement**. In missing-side findings the missing field is omitted and difference uses zero for that side. `match_groups` counts distinct comparison groups, including missing groups; `matched_groups` counts those present and equal on both sides. A group can match while other controls fail. Always inspect the top-level `passed` flag.

### CLI exit status

| Status | Meaning |
| --- | --- |
| 0 | All implemented checks passed; JSON report on stdout. |
| 1 | At least one finding; JSON report on stdout. |
| 2 | Invalid input, file error or invalid CLI usage. Invalid document or file errors produce a short JSON error on stderr. |

## Boundaries

Reconciliation differences are **investigation leads**, not proof of fraud. The tool does not verify the origin of exports, that the complete population was delivered, or whether source records were authorized. Equal omissions on both sides and offsetting errors within the same net group may not be visible. Use more granular reference IDs if batch-level netting is insufficient. Opening/closing balances, settlement ageing, signatures, FX, connectors and automated remediation are out of scope. Use redacted or synthetic snapshots for development. Reports contain input identifiers; restrict access appropriately.

For broader governance background, see the [NIST Cybersecurity Framework 2.0](https://doi.org/10.6028/NIST.CSWP.29) and the [Reserve Bank of India's IT governance directions](https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12562). Neither publication certifies this library or makes a passing report evidence of compliance.

## Develop and contribute

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
```

Contributions with synthetic fixtures are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and the [MIT licence](LICENSE).

## Related projects

Complementary, independent tools for financial engineering and security-control reviews:

- [PolicyProof](https://github.com/akzarma/policyproof) — review of change approval and separation-of-duties evidence.
- [VendorBoundary](https://github.com/akzarma/vendorboundary) — vendor inventory and attestation review.
- [PrivacyScope](https://github.com/akzarma/privacyscope) — schema-based data minimisation and retention.
- [RecoveryProof](https://github.com/akzarma/recoveryproof) — synthetic restore exercise evidence and recovery objectives.
- [IncidentEvidence](https://github.com/akzarma/incidentevidence) — incident claim, source and review tracking.

Each tool is independently installable. These are early open-source releases with synthetic examples, not audited production security products.
