"""Crawl order, resume logic and the end-of-run report."""
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

from .fetcher import Fetcher
from .ledger import FAILED, OK, UNAVAILABLE, Ledger
from .validate import pages_needed

ALL_DAYS = ["2026-11-%02d" % d for d in range(1, 15)]


class CatalogError(Exception):
    pass


def load_catalog(fetcher, ledger):
    """Stores and keywords, from the server (and remembered in the ledger)."""
    found = {}
    for name in ("stores", "keywords"):
        outcome = fetcher.get_catalog(f"/v1/{name}")
        if outcome.state != OK:
            saved = ledger.load_catalog(name)
            if saved is None:
                raise CatalogError(f"could not fetch /v1/{name}: {outcome.last_outcome}")
            found[name] = saved[name]
            continue
        ledger.save_catalog(name, outcome.body)
        found[name] = json.loads(outcome.body)[name]
    return found["stores"], found["keywords"]


class Crawl:
    def __init__(self, ledger, fetcher, workers=6, retry_unavailable=False, log=print):
        self.ledger, self.fetcher, self.workers, self.log = ledger, fetcher, workers, log
        self.retry_unavailable = retry_unavailable
        self.interrupted = False

    def settled(self, state):
        return state == OK or (state == UNAVAILABLE and not self.retry_unavailable)

    def run(self, run_id, stores, keywords, days):
        """Page 1 for everything first, then the extra pages page 1 says exist."""
        states = self.ledger.states()
        order = sorted(keywords, key=lambda k: -k["monthly_searches"])
        page_one = [(s["store_id"], k["keyword"], d, 1)
                    for d in sorted(days, reverse=True) for k in order for s in stores]  # newest day first
        self.process(run_id, [j for j in page_one if not self.settled(states.get(j))], "page 1")
        if self.interrupted:
            return
        wanted = {(s["store_id"], k["keyword"], d) for s in stores for k in keywords for d in days}
        states = self.ledger.states()
        extra = []
        for key, total in self.ledger.page_one_totals().items():
            if key in wanted:
                extra += [key + (p,) for p in range(2, pages_needed(total) + 1)]
        extra.sort(key=lambda j: (j[2], j[3]), reverse=True)
        self.process(run_id, [j for j in extra if not self.settled(states.get(j))], "pages 2-3")

    def process(self, run_id, jobs, label):
        if not jobs:
            self.log(f"{label}: nothing to do")
            return
        self.log(f"{label}: {len(jobs)} requests")
        started, done = time.monotonic(), 0
        pool = ThreadPoolExecutor(max_workers=self.workers)
        futures = {pool.submit(self.fetcher.get_search, *job): job for job in jobs}
        try:
            for future in as_completed(futures):
                self.record(run_id, futures[future], future.result())
                done += 1
                if done % 250 == 0:
                    rate = done / (time.monotonic() - started)
                    self.log(f"  {done}/{len(jobs)} ({rate:.1f}/s, about {(len(jobs) - done) / rate / 60:.1f} min left)")
        except KeyboardInterrupt:
            self.interrupted = True
            self.log("Stopping. Waiting for requests already in flight...")
            for future in futures:
                future.cancel()
            pool.shutdown(wait=True)
            for future, job in futures.items():  # keep the ones that finished while we waited
                if future.done() and not future.cancelled() and not self.ledger_has(job):
                    self.record(run_id, job, future.result())
        else:
            pool.shutdown()

    def ledger_has(self, job):
        return job in self.ledger.states()

    def record(self, run_id, job, outcome):
        self.ledger.save_fetch(run_id, job, outcome.state, outcome.total, outcome.body,
                               len(outcome.attempts), outcome.last_outcome, outcome.attempts)


def summarize(ledger, stores, keywords, days):
    """Counts by state, and which requests never produced data."""
    db = ledger.db
    stores_in = [s["store_id"] for s in stores]
    keywords_in = [k["keyword"] for k in keywords]
    rows = db.execute("SELECT store_id, keyword, day, page, state, total, last_outcome FROM fetches").fetchall()
    rows = [r for r in rows if r[0] in stores_in and r[1] in keywords_in and r[2] in days]
    by_state = Counter(r[4] for r in rows)
    totals = {(r[0], r[1], r[2]): r[5] for r in rows if r[3] == 1 and r[4] == OK}
    expected = sum(pages_needed(t) for t in totals.values())
    missing_page1 = len(stores_in) * len(keywords_in) * len(days) - len(totals)
    unavailable = Counter((r[0], r[2]) for r in rows if r[4] == UNAVAILABLE)
    failed = [r for r in rows if r[4] == FAILED]
    attempts = Counter(o for (o,) in db.execute("SELECT outcome FROM attempts"))
    return {
        "requests_settled": dict(by_state),
        "page1_searches_without_data": missing_page1,
        "pages_expected_from_totals": expected,
        "unavailable_by_store_day": {f"{s} {d}": n for (s, d), n in sorted(unavailable.items())},
        "failed": [f"{r[0]} {r[1]} {r[2]} p{r[3]}: {r[6]}" for r in failed][:20],
        "failed_count": len(failed),
        "attempt_outcomes": dict(attempts),
    }
