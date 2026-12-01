"""Judge whether the stored data can be trusted. Run after build.py.

    python check.py            # prints the verdicts and what was not measured
    python check.py --strict   # exit code 1 if anything is not trusted
"""
import argparse
import sqlite3
import sys

from pipeline.checks import run_checks


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/quickshelf.db")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args(argv)
    try:
        report = run_checks(args.db)
    except RuntimeError as err:
        print(f"Cannot check: {err}")
        return 2
    db = sqlite3.connect(args.db)
    print("Verdicts (day x city x family):", report["verdicts"])
    for label in ("not_trusted", "caveats"):
        for item in report[label]:
            print(f"  {label}: {item}")
    print("Checks that failed:", report["checks_failed"] or "none", "| warned:", report["checks_warned"] or "none")
    print("\nWhat was and was not measured:")
    for day, city, kind, text in db.execute("SELECT day, city, kind, text FROM measurement_notes ORDER BY kind, day, city"):
        print(f"  [{kind}] {text}")
    return 1 if args.strict and report["verdicts"].get("not_trusted") else 0


if __name__ == "__main__":
    sys.exit(main())
