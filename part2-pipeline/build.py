"""Build the tables and views the page, checks and ask-box read from the crawl ledger.

    python build.py
"""
import argparse
import json
import sys

from pipeline.build import build


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/quickshelf.db")
    ap.add_argument("--aliases", default="config/store_aliases.json")
    args = ap.parse_args(argv)
    try:
        report = build(args.db, args.aliases)
    except RuntimeError as err:
        print(f"Cannot build: {err}")
        return 2
    print(json.dumps(report, indent=2))
    for warning in report["warnings"]:
        print(f"WARNING: {warning}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
