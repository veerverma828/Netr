"""Collect Zepto search results for the assignment's localities and keywords.

    python crawl.py --localities koramangala
    python crawl.py                          # all three

Stop it at any time. Running it again with the same --run (default: today's
date) skips every page already saved.
"""
import argparse
import csv
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from zepto import client as zc
from zepto import parse

LOCALITIES = {
    "koramangala": {"name": "Koramangala 5th Block", "pincode": "560095",
                    "search": "Koramangala 5th Block", "must_contain": ["koramangala", "5th block"]},
    "whitefield": {"name": "Whitefield (ITPL Main Road)", "pincode": "560066",
                   "search": "ITPL Main Road, Whitefield", "must_contain": ["itpl", "whitefield"]},
    "yelahanka": {"name": "Yelahanka New Town", "pincode": "560064",
                  "search": "Yelahanka New Town", "must_contain": ["yelahanka new town"]},
}
KEYWORDS = ["protein bar", "peanut butter", "greek yogurt", "cold coffee", "energy drink",
            "dark chocolate", "muesli", "ice cream", "chips", "paneer"]
PAGES = 2
COLUMNS = ["locality", "keyword", "position", "product", "brand", "sponsored", "price",
           "in_stock", "units_available", "store_id", "crawled_at"]
IST = timezone(timedelta(hours=5, minutes=30))


def now():
    return datetime.now(IST).isoformat(timespec="seconds")


def save_json(path, data):
    """Write through a temp file, so a stop mid-write never leaves a half file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def page_file(run_dir, key, keyword, page):
    return run_dir / "raw" / key / f"{keyword.replace(' ', '-')}__p{page}.json"


def load_templates(capture, needs_location):
    """Every request this run needs, all from one capture, checked before anything is sent.

    There is deliberately no fallback to older captures: their tokens go stale
    and Zepto challenges them.
    """
    wanted = {"search": (zc.SEARCH_PATH, {"mode": "AUTOSUGGEST", "pageNumber": "0"})}
    if needs_location:
        wanted.update(suggest=(zc.SUGGEST_PATH, {}), details=(zc.DETAILS_PATH, {}), store=(zc.PAGE_PATH, {}))
    found, missing = {}, []
    for name, (path, params) in wanted.items():
        try:
            found[name] = zc.load_template([capture], path, **params)
        except zc.CaptureMissing:
            missing.append(name)
    if missing:
        raise zc.CaptureMissing(f"{capture} is missing these requests: {', '.join(missing)}. "
                                "Nothing was sent. See CAPTURE.md.")
    return found


def resolve_location(client, templates, run_dir, key):
    """Address text -> suggestion -> coordinates -> serving store, as the website does."""
    saved = run_dir / "locations" / f"{key}.json"
    if saved.exists():
        return load_json(saved)
    spec = LOCALITIES[key]
    suggest = templates["suggest"]
    body = client.get_json(suggest, {**suggest.params, "place_name": spec["search"]}, f"{key} suggest")
    choice = parse.pick_suggestion(body, spec["must_contain"])

    details = templates["details"]
    body = client.get_json(details, {**details.params, "place_id": choice["place_id"]}, f"{key} details")
    lat, lng, pincode, address = parse.place_details(body)

    page = templates["store"]
    body = client.get_json(page, {**page.params, "latitude": lat, "longitude": lng}, f"{key} store")
    store_id, secondary = parse.serving_store(body)

    location = {"suggestion": choice["description"], "address": address, "pincode_returned": pincode,
                "pincode_expected": spec["pincode"], "lat": lat, "lng": lng,
                "store_id": store_id, "secondary_store_ids": secondary, "resolved_at": now()}
    save_json(saved, location)
    return location


def crawl_search(client, template, run_dir, key, keyword, location):
    """Fetch the missing pages of one search. Returns a problem description or None."""
    for page in range(PAGES):
        path = page_file(run_dir, key, keyword, page)
        if path.exists():
            if load_json(path)["response"].get("hasReachedEnd"):
                return None
            continue
        label = f"{key} '{keyword}' p{page}"
        params = {**template.params, "query": keyword, "pageNumber": str(page)}
        headers = zc.with_store(template.headers, location["store_id"], location["secondary_store_ids"])
        problem = None
        for _ in range(2):  # one extra try for a 200 that carries bad data
            try:
                body = client.get_json(template, params, label, headers)
                cards, others = parse.search_page(body, page)
                break
            except (zc.FetchFailed, parse.BadResponse) as err:
                problem = str(err)
                client.retries.append((label, problem))
        else:
            return f"page {page}: {problem}"
        allowed = {location["store_id"], *location["secondary_store_ids"]}
        strangers = sorted({c["productResponse"]["storeId"] for c in cards} - allowed)
        if strangers:
            return f"page {page}: products from a store that does not serve this address: {strangers}"
        save_json(path, {"locality": key, "keyword": keyword, "page": page, "crawled_at": now(),
                         "store_id_requested": location["store_id"], "other_product_widgets": others,
                         "response": parse.scrub(body)})
        print(f"  {label}: {len(cards)} products")
        if body.get("hasReachedEnd"):
            return None
    return None


def export(run_dir):
    """Rebuild the CSV from saved pages and say what is missing from it."""
    rows, coverage = [], []
    for key, spec in LOCALITIES.items():
        for keyword in KEYWORDS:
            position, pages, others, complete = 0, 0, [], False
            seen, repeats = set(), 0
            for page in range(PAGES):
                path = page_file(run_dir, key, keyword, page)
                if not path.exists():
                    break
                saved = load_json(path)
                cards, notes = parse.search_page(saved["response"], page)
                for card in cards:
                    listing = parse.listing_id(card)
                    if listing is not None and listing in seen:
                        repeats += 1  # neighbouring pages overlap
                        continue
                    seen.add(listing)
                    position += 1
                    rows.append(parse.row(card, position, spec["name"], keyword, saved["crawled_at"]))
                others += saved["other_product_widgets"]
                pages += 1
                results_ended = any(n.startswith(parse.RELATED_NOTE) for n in notes)
                complete = page == PAGES - 1 or results_ended or bool(saved["response"].get("hasReachedEnd"))
                if complete:
                    break
            coverage.append({"locality": key, "keyword": keyword, "pages": pages, "rows": position,
                             "status": "complete" if complete else "partial" if pages else "not collected",
                             "repeats_dropped": repeats, "ignored_product_widgets": others})
    run_dir.mkdir(parents=True, exist_ok=True)
    # utf-8-sig so Excel shows non-English product names correctly.
    with open(run_dir / "results.csv", "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    save_json(run_dir / "coverage.json", coverage)
    return rows, coverage


def main(argv=None, client=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--localities", nargs="+", choices=list(LOCALITIES), default=list(LOCALITIES))
    ap.add_argument("--run", default=datetime.now(IST).date().isoformat(), help="run name, used to resume")
    ap.add_argument("--captures", type=Path, default=Path("captures"))
    ap.add_argument("--out", type=Path, default=Path("output"))
    ap.add_argument("--export-only", action="store_true", help="rebuild the CSV from saved pages")
    ap.add_argument("--pause", type=float, default=3.0, help="seconds between requests")
    args = ap.parse_args(argv)

    client = client or zc.Client(pause=args.pause)
    run_dir = args.out / args.run
    if args.export_only:
        rows, coverage = export(run_dir)
        print(f"{len(rows)} rows | {sum(c['repeats_dropped'] for c in coverage)} repeats dropped")
        return 0
    problems, stopped = [], None
    try:
        needs_location = any(not (run_dir / "locations" / f"{key}.json").exists() for key in args.localities)
        templates = load_templates(args.captures / "session.curl.txt", needs_location)
        for key in args.localities:
            try:
                location = resolve_location(client, templates, run_dir, key)
            except (zc.FetchFailed, parse.BadResponse) as err:
                problems.append(f"{key}: could not set location: {err}")
                continue
            print(f"{key}: store {location['store_id']} | {location['suggestion']}"
                  f" | pincode {location['pincode_returned']} (expected {location['pincode_expected']})")
            for keyword in KEYWORDS:
                problem = crawl_search(client, templates["search"], run_dir, key, keyword, location)
                if problem:
                    problems.append(f"{key} '{keyword}': {problem}")
                    print(f"  FAILED {key} '{keyword}': {problem}")
    except zc.SessionRefused as err:
        stopped = f"Zepto refused the session ({err}). Capture fresh requests, then run again."
    except zc.CaptureMissing as err:
        stopped = str(err)
    except KeyboardInterrupt:
        stopped = "Stopped by you. Run the same command to continue."

    rows, coverage = export(run_dir)
    wanted = [c for c in coverage if c["locality"] in args.localities]
    done = sum(c["status"] == "complete" for c in wanted)
    print(f"\n{done}/{len(wanted)} searches complete | {len(rows)} rows in {run_dir / 'results.csv'}"
          f" | {client.sent} requests sent, {len(client.retries)} failed attempts")
    for problem in problems:
        print(f"  problem: {problem}")
    if stopped:
        print(f"STOPPED: {stopped}")
        return 2
    return 0 if done == len(wanted) else 1


if __name__ == "__main__":
    sys.exit(main())
