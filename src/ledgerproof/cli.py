"""A read-only, file-in / JSON-out command."""
import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import MAX_EXPORT_BYTES, InputError, parse_export, reconcile


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reconcile one local ledger and statement export.")
    parser.add_argument("input", help="UTF-8 JSON export path, or - for stdin")
    parser.add_argument("--pretty", action="store_true", help="indent the JSON report")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    try:
        if args.input == "-":
            raw = sys.stdin.buffer.read(MAX_EXPORT_BYTES + 1)
        else:
            with Path(args.input).open("rb") as stream:
                raw = stream.read(MAX_EXPORT_BYTES + 1)
        report = reconcile(parse_export(raw))
    except (OSError, InputError) as exc:
        # Do not echo a file path or the raw export on I/O failures.
        reason = "unable to read input file" if isinstance(exc, OSError) else str(exc)
        print(json.dumps({"error": "invalid_input", "message": reason}), file=sys.stderr)
        return 2
    print(json.dumps(report.to_dict(), indent=2 if args.pretty else None))
    return 0 if report.passed else 1
