"""Turn the crawl ledger into tables the rest of the system reads.

Reads `fetches` (raw, never modified). Rebuilds, from scratch and inside one
transaction: stores, keywords, products, serp_items, serp_coverage, build_info,
and the v_* views. Safe to run any number of times.

Analytics code must read the v_* views, not the tables. The views are where a
store that duplicates another is merged away, so the merge lives in one place.
"""
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .crawler import ALL_DAYS
from .ledger import OK, UNAVAILABLE
from .validate import PAGE_SIZE, pages_needed

MIN_COMPARABLE_PAGES = 20   # pages two stores must share before we trust "identical"
MAX_PAGES = 3

DERIVED = """
-- Verdicts describe one build's data, so a rebuild must not leave old ones behind.
DROP TABLE IF EXISTS check_results; DROP TABLE IF EXISTS trust; DROP TABLE IF EXISTS measurement_notes;
DROP VIEW IF EXISTS v_serp_coverage; DROP VIEW IF EXISTS v_serp_items; DROP VIEW IF EXISTS v_stores;
DROP TABLE IF EXISTS serp_coverage; DROP TABLE IF EXISTS serp_items; DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS keywords; DROP TABLE IF EXISTS stores; DROP TABLE IF EXISTS build_info;

CREATE TABLE stores (
    store_id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, lat REAL, lng REAL,
    duplicate_of TEXT,        -- what the alias config declares
    merge_status TEXT NOT NULL CHECK (merge_status IN ('canonical', 'merged', 'alias_mismatch', 'alias_unverified')),
    merged_into TEXT,         -- set only when the declaration was verified against the data
    evidence TEXT);
CREATE TABLE keywords (keyword TEXT PRIMARY KEY, monthly_searches INTEGER NOT NULL);
CREATE TABLE products (
    product_id TEXT PRIMARY KEY, title TEXT NOT NULL, brand TEXT NOT NULL, mrp INTEGER NOT NULL);
CREATE TABLE serp_items (
    store_id TEXT NOT NULL REFERENCES stores, keyword TEXT NOT NULL REFERENCES keywords,
    day TEXT NOT NULL, position INTEGER NOT NULL, product_id TEXT NOT NULL REFERENCES products,
    brand TEXT NOT NULL, price REAL NOT NULL, mrp REAL NOT NULL,
    in_stock INTEGER NOT NULL CHECK (in_stock IN (0, 1)), sponsored INTEGER NOT NULL CHECK (sponsored IN (0, 1)),
    PRIMARY KEY (store_id, keyword, day, position));
CREATE TABLE serp_coverage (
    store_id TEXT NOT NULL REFERENCES stores, keyword TEXT NOT NULL REFERENCES keywords, day TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('complete', 'partial', 'empty', 'not_measured')),
    total INTEGER,                  -- results the platform says exist; NULL if page 1 was never read
    pages_expected INTEGER, pages_ok INTEGER NOT NULL, pages_unavailable INTEGER NOT NULL,
    pages_failed INTEGER NOT NULL, pages_not_tried INTEGER NOT NULL,
    items_measured INTEGER NOT NULL,
    measured_through INTEGER NOT NULL,   -- positions 1..N were all read; the rest are unknown
    truncated INTEGER NOT NULL,          -- more results exist than the 3 pages the API serves
    PRIMARY KEY (store_id, keyword, day));
CREATE TABLE build_info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX serp_items_by_day ON serp_items (day, keyword, store_id);
CREATE INDEX serp_items_by_brand ON serp_items (brand, day);

CREATE VIEW v_stores AS SELECT * FROM stores WHERE merged_into IS NULL;
CREATE VIEW v_serp_items AS
    SELECT i.*, s.city FROM serp_items i JOIN stores s USING (store_id) WHERE s.merged_into IS NULL;
CREATE VIEW v_serp_coverage AS
    SELECT c.*, s.city FROM serp_coverage c JOIN stores s USING (store_id) WHERE s.merged_into IS NULL;
"""


def _signature(body):
    return (body["total"], tuple((r["product_id"], r["price"], r["in_stock"], r["sponsored"]) for r in body["results"]))


def compare_stores(pages_by_store, store_city):
    """{(a, b): (identical, comparable)} for store pairs in the same city."""
    result, ids = {}, sorted(pages_by_store)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if store_city[a] != store_city[b]:
                continue
            shared = set(pages_by_store[a]) & set(pages_by_store[b])
            same = sum(pages_by_store[a][k] == pages_by_store[b][k] for k in shared)
            result[(a, b)] = (same, len(shared))
    return result


def resolve_aliases(declared, comparisons):
    """Verify each declared duplicate against the data. Returns (status per store, warnings)."""
    status, warnings = {}, []
    for alias, spec in declared.items():
        target = spec["duplicate_of"]
        same, shared = comparisons.get(tuple(sorted((alias, target))), (0, 0))
        evidence = f"{same} of {shared} shared pages identical to {target}"
        if shared < MIN_COMPARABLE_PAGES:
            status[alias] = ("alias_unverified", None, evidence)
            warnings.append(f"{alias}: declared a duplicate of {target} but only {shared} shared pages to check; not merged")
        elif same != shared:
            status[alias] = ("alias_mismatch", None, evidence)
            warnings.append(f"{alias}: declared a duplicate of {target} but differs on {shared - same} of {shared} pages; NOT merged")
        else:
            status[alias] = ("merged", target, evidence)
    declared_pairs = {tuple(sorted((a, s["duplicate_of"]))) for a, s in declared.items()}
    for pair, (same, shared) in comparisons.items():
        if shared >= MIN_COMPARABLE_PAGES and same == shared and pair not in declared_pairs:
            warnings.append(f"{pair[0]} and {pair[1]} are identical on all {shared} shared pages but no alias is declared")
    return status, warnings


def build(db_path, aliases_path):
    aliases = json.loads(Path(aliases_path).read_text(encoding="utf-8")) if Path(aliases_path).exists() else {}
    db = sqlite3.connect(str(db_path))
    db.row_factory = sqlite3.Row
    try:
        return _build(db, aliases)
    finally:
        db.close()


def _build(db, aliases):
    catalog = {name: json.loads(body) for name, body in db.execute("SELECT name, body FROM catalog")}
    if "stores" not in catalog or "keywords" not in catalog:
        raise RuntimeError("the ledger has no stores/keywords catalog; run crawl.py first")
    stores, keywords = catalog["stores"]["stores"], catalog["keywords"]["keywords"]
    store_city = {s["store_id"]: s["city"] for s in stores}

    fetch_rows = db.execute("SELECT store_id, keyword, day, page, state, total, body FROM fetches").fetchall()
    days = sorted(set(ALL_DAYS) | {r["day"] for r in fetch_rows})
    state = {(r["store_id"], r["keyword"], r["day"], r["page"]): r["state"] for r in fetch_rows}
    page_one_total = {}
    items, pages_by_store, products, warnings = [], defaultdict(dict), {}, []
    for r in fetch_rows:
        if r["state"] != OK:
            continue
        body = json.loads(r["body"])
        pages_by_store[r["store_id"]][(r["keyword"], r["day"], r["page"])] = _signature(body)
        if r["page"] == 1:
            page_one_total[(r["store_id"], r["keyword"], r["day"])] = r["total"]
        for x in body["results"]:
            items.append((r["store_id"], r["keyword"], r["day"], x["position"], x["product_id"], x["brand"],
                          x["price"], x["mrp"], int(x["in_stock"]), int(x["sponsored"])))
            known = products.setdefault(x["product_id"], (x["title"], x["brand"], x["mrp"]))
            if known != (x["title"], x["brand"], x["mrp"]):
                warnings.append(f"product {x['product_id']} changed title, brand or MRP between responses")

    comparisons = compare_stores(pages_by_store, store_city)
    alias_status, alias_warnings = resolve_aliases(aliases, comparisons)
    warnings += alias_warnings

    coverage = []
    measured = defaultdict(set)
    for it in items:
        measured[it[:3]].add(it[3])
    for s in stores:
        for k in keywords:
            for d in days:
                key = (s["store_id"], k["keyword"], d)
                total = page_one_total.get(key)
                if total is None:
                    expected, status = None, "not_measured"
                else:
                    expected = pages_needed(total, MAX_PAGES) if total else 0
                    status = "empty" if total == 0 else None
                page_states = [state.get(key + (p,)) for p in range(1, (expected or 1) + 1)]
                ok = sum(x == OK for x in page_states)
                unavailable = sum(x == UNAVAILABLE for x in page_states)
                failed = sum(x not in (None, OK, UNAVAILABLE) for x in page_states)
                not_tried = sum(x is None for x in page_states)
                if status is None:
                    status = "complete" if ok == expected else "partial"
                positions = measured.get(key, set())
                through = 0
                while through + 1 in positions:
                    through += 1
                coverage.append((*key, status, total, expected, ok, unavailable, failed, not_tried,
                                 len(positions), through, int(bool(total and total > MAX_PAGES * PAGE_SIZE))))

    db.executescript("BEGIN;" + DERIVED.replace("\n\n", "\n"))
    rows = []
    for s in stores:
        merge_status, merged_into, evidence = alias_status.get(s["store_id"], ("canonical", None, None))
        rows.append((s["store_id"], s["name"], s["city"], s.get("lat"), s.get("lng"),
                     aliases.get(s["store_id"], {}).get("duplicate_of"), merge_status, merged_into, evidence))
    db.executemany("INSERT INTO stores VALUES (?,?,?,?,?,?,?,?,?)", rows)
    db.executemany("INSERT INTO keywords VALUES (?,?)", [(k["keyword"], k["monthly_searches"]) for k in keywords])
    db.executemany("INSERT INTO products VALUES (?,?,?,?)", [(pid, *v) for pid, v in sorted(products.items())])
    db.executemany("INSERT INTO serp_items VALUES (?,?,?,?,?,?,?,?,?,?)", items)
    db.executemany("INSERT INTO serp_coverage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", coverage)
    report = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ledger_rows": len(fetch_rows), "items": len(items), "products": len(products),
        "coverage_by_status": {k: v for k, v in db.execute("SELECT status, COUNT(*) FROM serp_coverage GROUP BY 1")},
        "merged_stores": {a: v[1] for a, v in alias_status.items() if v[0] == "merged"},
        "warnings": sorted(set(warnings)),
    }
    db.executemany("INSERT INTO build_info VALUES (?, ?)", [(k, json.dumps(v)) for k, v in report.items()])
    db.execute("COMMIT")
    return report
