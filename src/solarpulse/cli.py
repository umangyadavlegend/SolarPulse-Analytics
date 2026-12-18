"""Command-line interface — the same pipeline the dashboard uses.

Examples (Windows PowerShell, from the project folder):
    .\\.venv\\Scripts\\python.exe -m solarpulse.cli sample_data\\solar_readings.csv
    .\\.venv\\Scripts\\python.exe -m solarpulse.cli sample_data\\solar_readings.csv --verify --analytics
    .\\.venv\\Scripts\\python.exe -m solarpulse.cli --api-url https://example.com/api/readings --verify

Exit code is 0 when every file processed without extraction errors,
1 otherwise — handy for the PowerShell test script.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import analytics, history, storage
from .pipeline import fetch_api, process_file, verify_and_standardise


def _print_result(result) -> None:
    print(f"\n=== {result.filename} ===")
    print(f"Detected format : {result.detection.detected_format} "
          f"({result.detection.mime_guess}, {result.detection.size_bytes} bytes)")
    print(f"Classification  : {result.category.value}")
    print(f"Reason          : {result.classification_reason}")
    print(f"Rows extracted  : {len(result.rows)}")
    if result.columns:
        print(f"Columns         : {', '.join(result.columns)}")
    if result.suggested_mapping:
        print("Suggested mapping:")
        for src, dst in result.suggested_mapping.items():
            print(f"  {src!r} -> {dst}")
    if result.detected_parameters:
        print(f"Detected parameters (unverified): "
              f"{json.dumps(result.detected_parameters, default=str)[:400]}")
    print(f"Validation      : {result.validation.summary()}")
    for issue in result.validation.issues[:10]:
        where = f" row {issue.row}" if issue.row else ""
        print(f"  [{issue.severity}] {issue.field}{where}: {issue.message}")
    if len(result.validation.issues) > 10:
        print(f"  ... and {len(result.validation.issues) - 10} more issue(s)")
    for warning in result.warnings:
        print(f"  [warning] {warning}")
    for error in result.errors:
        print(f"  [ERROR] {error}")
    if result.text.strip():
        preview = result.text.strip().replace("\n", " ")[:300]
        print(f"Text preview    : {preview}...")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="solarpulse",
        description="SolarPulse Analytics — Universal Multimodal Data Import")
    parser.add_argument("files", nargs="*", help="Files to import (any supported format)")
    parser.add_argument("--api-url", help="Fetch a JSON/CSV API endpoint instead of files")
    parser.add_argument("--verify", action="store_true",
                        help="Confirm you reviewed the data; enables storage/analytics")
    parser.add_argument("--analytics", action="store_true",
                        help="Print summary statistics + ML model (needs --verify)")
    parser.add_argument("--save-csv", metavar="PATH", help="Save verified rows to CSV")
    parser.add_argument("--save-sqlite", metavar="PATH",
                        help="Save verified rows to a SQLite database")
    parser.add_argument("--save-mysql", action="store_true",
                        help="Save verified rows to MySQL (configured in .env)")
    parser.add_argument("--json", action="store_true", help="Machine-readable JSON output")
    parser.add_argument("--no-history", action="store_true",
                        help="Do not append to data/processing_history.jsonl")
    args = parser.parse_args(argv)

    if not args.files and not args.api_url:
        parser.print_help()
        return 2
    if (args.analytics or args.save_csv or args.save_sqlite or args.save_mysql) and not args.verify:
        print("Refusing: storage/analytics need --verify, confirming a human "
              "reviewed the extracted data first.", file=sys.stderr)
        return 2

    results = []
    exit_code = 0
    try:
        if args.api_url:
            results.append(fetch_api(args.api_url))
        for path in args.files:
            results.append(process_file(path))
    except FileNotFoundError as exc:
        print(f"File not found: {exc.filename}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Import failed safely: {exc}", file=sys.stderr)
        return 1

    summaries = []
    for result in results:
        if result.errors:
            exit_code = 1
        if args.json:
            summaries.append(result.to_summary_dict())
        else:
            _print_result(result)
        if not args.no_history:
            history.record(result)

        if args.verify:
            try:
                standardised, report = verify_and_standardise(
                    result, user_confirmed=True)
            except ValueError as exc:
                print(f"\n[{result.filename}] Not imported: {exc}")
                continue
            print(f"\n[{result.filename}] VERIFIED: {len(standardised)} standardised "
                  f"row(s); validation: {report.summary()}")
            if args.save_csv:
                n = storage.save_to_csv(standardised, args.save_csv)
                print(f"Saved {n} row(s) to {args.save_csv}")
            if args.save_sqlite:
                n = storage.save_to_sqlite(standardised, args.save_sqlite, result.filename)
                print(f"Saved {n} row(s) to SQLite {args.save_sqlite}")
            if args.save_mysql:
                try:
                    n = storage.save_to_mysql(standardised, result.filename)
                    print(f"Saved {n} row(s) to MySQL solar_measurements")
                except RuntimeError as exc:
                    print(f"MySQL save failed: {exc}", file=sys.stderr)
                    exit_code = 1
            if args.analytics:
                summary = analytics.summarise(standardised)
                print("Analytics summary:")
                print(json.dumps(summary, indent=2))
                corr = analytics.correlation(standardised, "irradiance_w_m2", "power_w")
                if corr is not None:
                    print(f"Correlation irradiance vs power: {corr}")
                model = analytics.predict_power(standardised)
                print("ML model (irradiance -> power):")
                print(json.dumps(model, indent=2))
            if not args.no_history:
                history.record(result, action="verified_import",
                               rows_imported=len(standardised))

    if args.json:
        print(json.dumps(summaries, indent=2, default=str))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
