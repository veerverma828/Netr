"""Decide whether the stored data can be trusted, and say what was and was not measured.

Reads only the v_* views (so the S07 merge is already applied). Writes three tables,
rebuilt from scratch each time: check_results, trust and measurement_notes.

Two metric families are judged separately, because they depend on different pages:
  first_screen  positions 1-8, which come from page 1 of every search
  depth         positions 9-24, which need pages 2 and 3

Verdict per (day, city, family): trusted, caveat or not_trusted. Anything that shows
numbers must read `trust` first and refuse or label what is not trusted.
"""
import json
import statistics
from collections import defaultdict
from datetime import date, timedelta

import sqlite3

FIRST_SCREEN = 8
FAMILIES = ("first_screen", "depth")

# Thresholds. Shares are weighted by keyword search volume (see weights()).
PAGE1_PASS, PAGE1_WARN = 0.99, 0.90
DEPTH_PASS, DEPTH_WARN = 0.99, 0.80
STOCK_Z, STOCK_MIN_GAP = 4.0, 0.03     # out-of-stock rate: robust z-score and absolute gap
STALE_SHARE = 0.5                       # first screens identical to the previous day

SCHEMA = """
DROP TABLE IF EXISTS check_results; DROP TABLE IF EXISTS trust; DROP TABLE IF EXISTS measurement_notes;
CREATE TABLE check_results (
    check_name TEXT NOT NULL, family TEXT NOT NULL, day TEXT, city TEXT,
    status TEXT NOT NULL CHECK (status IN ('pass', 'warn', 'fail', 'info')),
    measured REAL, expected REAL, detail TEXT NOT NULL);
CREATE TABLE trust (
    day TEXT NOT NULL, city TEXT NOT NULL, family TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK (verdict IN ('trusted', 'caveat', 'not_trusted')),
    measured_share REAL NOT NULL, reasons TEXT NOT NULL,
    PRIMARY KEY (day, city, family));
CREATE TABLE measurement_notes (
    day TEXT, city TEXT, kind TEXT NOT NULL CHECK (kind IN ('not_measured', 'legit_zero', 'limit', 'freshness')),
    text TEXT NOT NULL);
"""

LIMITS = [
    "Only what a shopper sees in search results is measured: rank, price, stock flag and the sponsored flag.",
    "Not available from the platform: sales, search impressions, clicks, ad spend, or why a result moved.",
    "The platform serves at most 3 pages (24 results) per search; positions beyond 24 cannot be known.",
]


def _result(check, family, day, city, status, detail, measured=None, expected=None):
    return (check, family, day, city, status, measured, expected, detail)


def weights(db):
    return dict(db.execute("SELECT keyword, monthly_searches FROM keywords"))


def coverage_checks(db):
    """Page-1 and full-depth coverage per (day, city), weighted by search volume."""
    volume = weights(db)
    agg = defaultdict(lambda: {"w": 0.0, "first": 0.0, "depth": 0.0, "n": 0, "n_first": 0, "n_depth": 0})
    for keyword, day, city, status in db.execute("SELECT keyword, day, city, status FROM v_serp_coverage"):
        a, w = agg[(day, city)], volume[keyword]
        a["w"] += w
        a["n"] += 1
        if status != "not_measured":
            a["first"] += w
            a["n_first"] += 1
        if status in ("complete", "empty"):
            a["depth"] += w
            a["n_depth"] += 1
    out = []
    for (day, city), a in sorted(agg.items()):
        first, depth = a["first"] / a["w"], a["depth"] / a["w"]
        out.append(_result("page1_coverage", "first_screen", day, city,
                           "pass" if first >= PAGE1_PASS else "warn" if first >= PAGE1_WARN else "fail",
                           f"{a['n_first']} of {a['n']} searches have positions 1-8 ({first:.0%} of search volume)",
                           first, 1.0))
        out.append(_result("depth_coverage", "depth", day, city,
                           "pass" if depth >= DEPTH_PASS else "warn" if depth >= DEPTH_WARN else "fail",
                           f"{a['n_depth']} of {a['n']} searches measured to the last page ({depth:.0%} of search volume)",
                           depth, 1.0))
    return out


def integrity_checks(db):
    """Rules every stored listing should satisfy. Hard breaks fail; the sponsored pattern warns."""
    queries = [
        ("duplicate_product", "fail", "a product appears twice in one search",
         "SELECT day, city, COUNT(*) FROM (SELECT day, city, store_id, keyword, product_id FROM v_serp_items "
         "GROUP BY 1,2,3,4,5 HAVING COUNT(*) > 1) GROUP BY 1, 2"),
        ("position_gap", "fail", "positions are not consecutive from 1",
         "SELECT day, city, COUNT(*) FROM v_serp_coverage WHERE items_measured != measured_through GROUP BY 1, 2"),
        ("bad_price", "fail", "price is zero, negative or above MRP",
         "SELECT day, city, COUNT(*) FROM v_serp_items WHERE price <= 0 OR price > mrp GROUP BY 1, 2"),
        ("sponsored_pattern", "warn", "a sponsored flag outside positions 1 and 5, or an organic result in one",
         "SELECT day, city, COUNT(*) FROM v_serp_items WHERE (sponsored = 1 AND position NOT IN (1, 5)) "
         "OR (sponsored = 0 AND position IN (1, 5)) GROUP BY 1, 2"),
    ]
    out = []
    for name, severity, text, sql in queries:
        for day, city, count in db.execute(sql):
            out.append(_result(name, "first_screen", day, city, severity, f"{count} cases where {text}", count, 0))
            if name != "sponsored_pattern":
                out.append(_result(name, "depth", day, city, severity, f"{count} cases where {text}", count, 0))
    return out


def stock_rate_checks(db):
    """A day whose out-of-stock rate is far from the city's usual is suspicious, not proof."""
    rates = defaultdict(dict)
    for day, city, rate in db.execute("SELECT day, city, 1.0 - AVG(in_stock) FROM v_serp_items GROUP BY 1, 2"):
        rates[city][day] = rate
    out = []
    for city, by_day in rates.items():
        values = list(by_day.values())
        if len(values) < 5:
            continue
        median = statistics.median(values)
        mad = max(statistics.median(abs(v - median) for v in values) * 1.4826, 0.004)
        for day, rate in sorted(by_day.items()):
            z = (rate - median) / mad
            if abs(z) > STOCK_Z and abs(rate - median) > STOCK_MIN_GAP:
                out.append(_result("stock_rate_band", "first_screen", day, city, "warn",
                                   f"out-of-stock rate {rate:.1%} against a usual {median:.1%}", rate, median))
    return out


def stale_day_checks(db):
    """If most first screens equal the previous day's, the crawl may have re-read old data."""
    screens = defaultdict(dict)
    for store, keyword, day, city, product, price, stock, sponsored in db.execute(
            "SELECT store_id, keyword, day, city, product_id, price, in_stock, sponsored FROM v_serp_items "
            "WHERE position <= ? ORDER BY store_id, keyword, day, position", (FIRST_SCREEN,)):
        screens[(store, keyword, day)].setdefault("rows", []).append((product, price, stock, sponsored))
        screens[(store, keyword, day)]["city"] = city
    same, total = defaultdict(int), defaultdict(int)
    for (store, keyword, day), v in screens.items():
        previous = screens.get((store, keyword, (date.fromisoformat(day) - timedelta(days=1)).isoformat()))
        if previous:
            total[(day, v["city"])] += 1
            same[(day, v["city"])] += previous["rows"] == v["rows"]
    return [_result("stale_day", "first_screen", day, city, "fail",
                    f"{same[(day, city)]} of {total[(day, city)]} first screens identical to the previous day",
                    same[(day, city)] / total[(day, city)], 0)
            for (day, city) in sorted(total) if same[(day, city)] / total[(day, city)] > STALE_SHARE]


def build_warning_checks(db):
    """Warnings the build step raised (for example a declared duplicate store that no longer matches)."""
    row = db.execute("SELECT value FROM build_info WHERE key='warnings'").fetchone()
    return [_result("build_warning", family, None, None, "warn", text)
            for text in (json.loads(row[0]) if row else []) for family in FAMILIES]


def verdicts(db, results):
    """Worst status wins: any fail -> not_trusted, any warn -> caveat."""
    volume = weights(db)
    share = defaultdict(lambda: {"w": 0.0, "first": 0.0, "depth": 0.0})
    for keyword, day, city, status in db.execute("SELECT keyword, day, city, status FROM v_serp_coverage"):
        a = share[(day, city)]
        a["w"] += volume[keyword]
        a["first"] += volume[keyword] * (status != "not_measured")
        a["depth"] += volume[keyword] * (status in ("complete", "empty"))
    rows = []
    for (day, city), a in sorted(share.items()):
        for family in FAMILIES:
            relevant = [r for r in results if r[1] == family and r[4] in ("warn", "fail")
                        and r[2] in (None, day) and r[3] in (None, city)]
            verdict = ("not_trusted" if any(r[4] == "fail" for r in relevant)
                       else "caveat" if relevant else "trusted")
            rows.append((day, city, family, verdict, a[("first" if family == "first_screen" else "depth")] / a["w"],
                         json.dumps([r[7] for r in relevant])))
    return rows


def notes(db):
    """Plain-English statements for the page and the ask-box."""
    names = dict(db.execute("SELECT store_id, name FROM v_stores"))
    out = []
    partial = defaultdict(list)
    for day, city, store, through in db.execute(
            "SELECT day, city, store_id, MIN(measured_through) FROM v_serp_coverage WHERE status='partial' GROUP BY 1,2,3"):
        partial[(day, city)].append((store, through))
    totals = dict(((city), n) for city, n in db.execute("SELECT city, COUNT(*) FROM v_stores GROUP BY 1"))
    for (day, city), items in sorted(partial.items()):
        through = max(t for _, t in items)
        who = ", ".join(sorted(names[s] for s, _ in items))
        rest = totals[city] - len(items)
        others = "no store has them" if rest == 0 else f"only {rest} {'store has' if rest == 1 else 'stores have'} them"
        out.append((day, city, "not_measured",
                    f"{city}, {day}: positions {through + 1}-24 are missing for {len(items)} of {totals[city]} stores "
                    f"({who}), so {others}. Measured: positions 1-{through}. Positions {through + 1}-24 are "
                    f"not measured there, not absent."))
    for day, city, store, keyword in db.execute(
            "SELECT day, city, store_id, keyword FROM v_serp_coverage WHERE status='not_measured' ORDER BY 1,2,3,4"):
        out.append((day, city, "not_measured", f"{names[store]}, {keyword}, {day}: not measured at all."))
    for keyword, city, count in db.execute(
            "SELECT keyword, city, COUNT(*) FROM v_serp_coverage WHERE status='empty' GROUP BY 1, 2"):
        out.append((None, city, "legit_zero",
                    f"'{keyword}' has no results in {city} stores ({count} store-days). The platform reported zero, "
                    "so this is a real zero, not a gap."))
    latest = db.execute("SELECT MAX(day) FROM v_serp_items").fetchone()[0]
    fetched = db.execute("SELECT MAX(fetched_at) FROM fetches").fetchone()[0]
    out.append((latest, None, "freshness", f"Latest day in the data is {latest}; the last page was crawled {fetched}."))
    out += [(None, None, "limit", text) for text in LIMITS]
    slots = [p for (p,) in db.execute("SELECT DISTINCT position FROM v_serp_items WHERE sponsored=1 ORDER BY 1")]
    if slots:
        out.append((None, None, "limit",
                    f"Sponsored results only appeared at positions {', '.join(map(str, slots))}, so at most "
                    f"{len(slots)} of the 8 first-screen slots ({len(slots) / FIRST_SCREEN:.0%}) are ever sponsored."))
    out_next = db.execute(
        "SELECT COUNT(*), SUM(b.in_stock) FROM v_serp_items a JOIN v_serp_items b ON a.store_id=b.store_id "
        "AND a.keyword=b.keyword AND a.product_id=b.product_id AND b.day=date(a.day, '+1 day') WHERE a.in_stock=0").fetchone()
    if out_next[0]:
        out.append((None, None, "limit",
                    f"One day's out-of-stock flag is weak evidence: {out_next[1]} of {out_next[0]} out-of-stock listings "
                    f"({out_next[1] / out_next[0]:.0%}) were back in stock the next day."))
    return out


def run_checks(db_path):
    db = sqlite3.connect(str(db_path))
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='v_serp_coverage'").fetchone():
            raise RuntimeError("no v_serp_coverage view; run build.py first")
        results = (coverage_checks(db) + integrity_checks(db) + stock_rate_checks(db)
                   + stale_day_checks(db) + build_warning_checks(db))
        trust = verdicts(db, results)
        db.executescript("BEGIN;" + SCHEMA)
        db.executemany("INSERT INTO check_results VALUES (?,?,?,?,?,?,?,?)", results)
        db.executemany("INSERT INTO trust VALUES (?,?,?,?,?,?)", trust)
        db.executemany("INSERT INTO measurement_notes VALUES (?,?,?,?)", notes(db))
        db.execute("COMMIT")
        counts = {k: v for k, v in db.execute("SELECT verdict, COUNT(*) FROM trust GROUP BY 1")}
        return {"verdicts": counts,
                "not_trusted": [f"{d} {c} {f}" for d, c, f, v, *_ in trust if v == "not_trusted"],
                "caveats": [f"{d} {c} {f}" for d, c, f, v, *_ in trust if v == "caveat"],
                "checks_failed": sorted({r[0] for r in results if r[4] == "fail"}),
                "checks_warned": sorted({r[0] for r in results if r[4] == "warn"})}
    finally:
        db.close()
