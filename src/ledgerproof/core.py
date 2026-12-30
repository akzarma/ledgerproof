"""Validate normalized export snapshots; never connect to or alter source systems."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

MAX_EXPORT_BYTES = 16 * 1024 * 1024
MAX_ROWS_PER_SOURCE = 100_000
_I64_MIN, _I64_MAX = -(2**63), 2**63 - 1
_CURRENCY = re.compile(r"[A-Z]{3}", re.ASCII)


class InputError(ValueError):
    """The input is not a supported complete schema-v1 document."""


def parse_export(raw: bytes | str) -> dict[str, Any]:
    """Decode bounded UTF-8 JSON. Reject ambiguous duplicate keys and non-finite numbers."""
    if not isinstance(raw, (bytes, str)):
        raise InputError("export must be UTF-8 bytes or a string")
    try:
        # Check character count before encoding a potentially large caller-provided string.
        if len(raw) > MAX_EXPORT_BYTES:
            raise InputError("export exceeds the 16 MiB limit")
        if isinstance(raw, str):
            if len(raw.encode("utf-8")) > MAX_EXPORT_BYTES:
                raise InputError("export exceeds the 16 MiB limit")
        else:
            raw = raw.decode("utf-8")

        def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for key, value in pairs:
                if key in result:
                    raise InputError("duplicate JSON object key")
                result[key] = value
            return result

        def reject_constant(_: str) -> None:
            raise InputError("non-finite numbers are not supported")

        value = json.loads(raw, object_pairs_hook=unique, parse_constant=reject_constant)
    except InputError:
        raise
    except (UnicodeError, RecursionError, ValueError):
        raise InputError("invalid UTF-8 JSON export") from None
    if not isinstance(value, dict):
        raise InputError("export must be a JSON object")
    return value


@dataclass(frozen=True)
class Finding:
    """Machine-readable exception; identifiers refer to the caller's own export."""
    code: str
    source: str
    key: str = ""
    currency: str | None = None
    count: int | None = None
    ledger_minor: int | None = None
    statement_minor: int | None = None
    difference_minor: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None and v != ""}


@dataclass(frozen=True)
class Report:
    control_account: str
    postings_read: int
    statement_rows_read: int
    match_groups: int
    matched_groups: int
    findings: tuple[Finding, ...]

    @property
    def passed(self) -> bool:
        return not self.findings

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "passed": self.passed,
            "control_account": self.control_account,
            "postings_read": self.postings_read,
            "statement_rows_read": self.statement_rows_read,
            "match_groups": self.match_groups,
            "matched_groups": self.matched_groups,
            "findings": [finding.to_dict() for finding in self.findings],
        }


def _fields(
    value: object, required: set[str], optional: set[str], where: str
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not all(isinstance(k, str) for k in value):
        raise InputError(f"{where}: expected an object with string keys")
    missing = required.difference(value)
    if missing:
        raise InputError(f"{where}: missing required field(s): {', '.join(sorted(missing))}")
    if set(value).difference(required | optional):
        raise InputError(f"{where}: unexpected field(s); normalize to the v1 schema")
    return value


def _identifier(value: object, where: str) -> str:
    if (
        not isinstance(value, str) or not (1 <= len(value) <= 128)
        or value != value.strip() or not value.isprintable()
    ):
        raise InputError(f"{where}: expected 1–128 printable characters, without outer spaces")
    return value


def _currency(value: object, where: str) -> str:
    if not isinstance(value, str) or not _CURRENCY.fullmatch(value):
        raise InputError(f"{where}: expected three uppercase ASCII currency letters")
    return value


def _minor(value: object, where: str) -> int:
    if type(value) is not int or not (_I64_MIN <= value <= _I64_MAX):
        raise InputError(f"{where}: expected a signed 64-bit integer in minor units")
    return value


def _rows(value: object, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise InputError(f"{where}: expected an array")
    if len(value) > MAX_ROWS_PER_SOURCE:
        raise InputError(f"{where}: exceeds {MAX_ROWS_PER_SOURCE} rows")
    return value


@dataclass(frozen=True)
class _Row:
    entry_id: str
    currency: str
    amount: int
    reference: str
    journal: str = ""
    account: str = ""


def _load(rows: list[Any], postings: bool, control: str) -> list[_Row]:
    source = "postings" if postings else "statement"
    common = {"entry_id", "amount_minor", "currency"}
    required = common | ({"journal_id", "account"} if postings else {"reference"})
    optional = {"reference"} if postings else set()
    normalized = []
    for i, row in enumerate(rows):
        where = f"{source}[{i}]"
        obj = _fields(row, required, optional, where)
        account = _identifier(obj["account"], where + ".account") if postings else ""
        if postings and account == control and "reference" not in obj:
            raise InputError(f"{where}.reference: required on control-account postings")
        normalized.append(_Row(
            _identifier(obj["entry_id"], where + ".entry_id"),
            _currency(obj["currency"], where + ".currency"),
            _minor(obj["amount_minor"], where + ".amount_minor"),
            _identifier(obj["reference"], where + ".reference") if "reference" in obj else "",
            _identifier(obj["journal_id"], where + ".journal_id") if postings else "",
            account,
        ))
    return normalized


def reconcile(document: Mapping[str, object]) -> Report:
    """Return all control exceptions; raise InputError for an invalid v1 input.

    Checks are scoped to a complete snapshot of journals and a single settlement
    account for the same statement window. No inference of missing exchange rates,
    date ranges, sign conventions, or opening balances is performed.
    """
    header = _fields(document, {"schema_version", "control_account", "postings", "statement"}, set(), "export")
    if type(header["schema_version"]) is not int or header["schema_version"] != 1:
        raise InputError("schema_version: only integer version 1 is supported")
    control = _identifier(header["control_account"], "control_account")
    postings = _load(_rows(header["postings"], "postings"), True, control)
    statements = _load(_rows(header["statement"], "statement"), False, control)
    findings: list[Finding] = []

    for src, rows in (("postings", postings), ("statement", statements)):
        if not rows:
            findings.append(Finding("empty_source", src))
        for key, n in Counter(row.entry_id for row in rows).items():
            if n > 1:
                findings.append(Finding("duplicate_entry_id", src, key, count=n))

    # Do NOT guess which duplicate row is genuine or silently discard data.
    # Totals describe exactly the supplied rows; duplicate findings prevent a pass.
    journals: dict[tuple[str, str], int] = defaultdict(int)
    accounts: dict[tuple[str, str], set[str]] = defaultdict(set)
    ledger: dict[tuple[str, str], int] = defaultdict(int)
    statement: dict[tuple[str, str], int] = defaultdict(int)
    for row in postings:
        journal_key = (row.journal, row.currency)
        journals[journal_key] += row.amount
        accounts[journal_key].add(row.account)
        if row.account == control:
            ledger[(row.reference, row.currency)] += row.amount
    if postings and not ledger:
        findings.append(Finding("control_account_absent", "postings", control))
    for (journal_id, currency), total in journals.items():
        if total != 0:
            findings.append(Finding("unbalanced_journal", "postings", journal_id, currency, ledger_minor=total))
        if len(accounts[journal_id, currency]) < 2:
            findings.append(Finding("single_account_journal", "postings", journal_id, currency))
    for row in statements:
        statement[(row.reference, row.currency)] += row.amount
    keys = ledger.keys() | statement.keys()
    matched = 0
    for reference, currency in keys:
        left = ledger.get((reference, currency))
        right = statement.get((reference, currency))
        if left is None:
            code = "missing_in_ledger"
        elif right is None:
            code = "missing_in_statement"
        elif left != right:
            code = "amount_mismatch"
        else:
            matched += 1
            continue
        findings.append(Finding(code, "comparison", reference, currency,
                                ledger_minor=left, statement_minor=right,
                                difference_minor=(left or 0) - (right or 0)))
    findings.sort(key=lambda f: (f.code, f.source, f.key, f.currency or ""))
    return Report(control, len(postings), len(statements), len(keys), matched, tuple(findings))
