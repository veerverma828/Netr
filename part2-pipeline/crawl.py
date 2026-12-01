"""Crawl QuickShelf into a SQLite ledger. Safe to stop and run again.

    python crawl.py                       # everything: 12 stores x 12 keywords x 14 days
    python crawl.py --days 2026-11-14     # just one day
    python crawl.py --retry-unavailable   # also retry pages that failed with 502 earlier
"""
import argparse
import json
import sys

from pipeline.crawler import ALL_DAYS, CatalogError, Crawl, load_catalog, summarize
from pipeline.fetcher import Fetcher
from pipeline.ledger import Ledger


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://127.0.0.1:8765")
    ap.add_argument("--db", default="data/quickshelf.db")
    ap.add_argument("--rate", type=float, default=8.0, help="requests per second, shared by all workers")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--days", nargs="+", default=ALL_DAYS)
    ap.add_argument("--stores", nargs="+", help="store ids; default all")
    ap.add_argument("--keywords", nargs="+", help="keywords; default all")
    ap.add_argument("--retry-unavailable", action="store_true")
    args = ap.parse_args(argv)

    ledger = Ledger(args.db)
    fetcher = Fetcher(args.base_url, rate=args.rate)
    run_id = ledger.start_run(vars(args))
    try:
        stores, keywords = load_catalog(fetcher, ledger)
        if args.stores:
            stores = [s for s in stores if s["store_id"] in args.stores]
        if args.keywords:
            keywords = [k for k in keywords if k["keyword"] in args.keywords]
        crawl = Crawl(ledger, fetcher, workers=args.workers, retry_unavailable=args.retry_unavailable)
        crawl.run(run_id, stores, keywords, args.days)
    except CatalogError as err:
        print(f"Cannot start: {err}. Is the mock running? (python quickshelf_mock.py)")
        return 2
    finally:
        fetcher.close()

    summary = summarize(ledger, stores, keywords, set(args.days))
    ledger.finish_run(run_id, summary)
    print(json.dumps(summary, indent=2))
    ledger.close()
    if crawl.interrupted:
        print("Stopped early. Run the same command to continue.")
        return 130
    return 1 if summary["failed_count"] or summary["page1_searches_without_data"] else 0


if __name__ == "__main__":
    sys.exit(main())
