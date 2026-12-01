# Part 2: QuickShelf pipeline for Peakfuel

**Status: in progress.** Built so far: the mock's behaviour has been measured
([EXPLORATION.md](EXPLORATION.md)), the crawler (resumable), the storage layer and the checks. The page
and ask-box are not built yet. Sections marked *to write* are required by the brief and are filled in as each
piece is finished.

## How to run it
Python 3.10+. Built and tested on 3.14.

```powershell
pip install -r requirements.txt
python quickshelf_mock.py            # terminal 1: the fake platform on http://127.0.0.1:8765
python crawl.py                      # terminal 2: about 13 minutes; safe to stop (Ctrl+C) and run again
python build.py                      # turns the crawl into tables and views (a second)
python check.py                      # judges whether the data can be trusted, lists what was not measured
python -m unittest discover -s tests -t .
```

`crawl.py` and `build.py` both write `data/quickshelf.db`. Useful options: `crawl.py --days 2026-11-14`
for one day, `--retry-unavailable` to retry pages that failed with 502 earlier. The page and ask-box
are *to write*.

## Main choices and why

### Stack
Python for everything, with SQLite for storage and one plain HTML page. One language and
no database server to set up, and short enough to explain and change live.
*The ask-box model choice and key handling are to write.*

### Storage: one SQLite file, raw data kept apart from derived data
`data/quickshelf.db` holds three layers, so every number can be traced back to a response:

| Layer | Tables | Rule |
|---|---|---|
| Raw | `fetches` (each response exactly as returned), `attempts` (every try, including failures), `runs`, `catalog` | Written only by the crawler, never edited |
| Derived | `stores`, `keywords`, `products`, `serp_items`, `serp_coverage`, `build_info` | Rebuilt from the raw layer by `build.py`, in one transaction, safe to repeat |
| Views | `v_stores`, `v_serp_items`, `v_serp_coverage` | **The only thing analytics may read.** They hold the S07 merge |

`serp_coverage` has a row for every store × keyword × day with a status: `complete`, `partial`
(some pages missing; `measured_through` says how many top positions were read), `empty` (the
platform said zero results) or `not_measured` (page 1 never read; `total` is NULL, not 0).
In the current crawl: 1,891 complete, 70 empty (`matcha powder` in Pune) and 55 partial
(5 stores on 9 November, positions 1-8 only).

### Checks: trust is decided before anything is shown
`python check.py` reads only the `v_*` views and writes `check_results`, `trust` and
`measurement_notes`. Each (day, city) gets a verdict for two metric families, because they
depend on different pages:

| Family | Uses | Needs |
|---|---|---|
| `first_screen` | positions 1-8 | page 1 of each search |
| `depth` | positions 9-24 | pages 2 and 3 as well |

Verdicts are `trusted`, `caveat` (a warning) or `not_trusted` (a failure). The checks:
- **Coverage**, weighted by keyword search volume, so losing "protein bar" (92,000 searches a
  month) counts far more than losing "matcha powder" (2,400). Page 1 passes at 99% of volume,
  fails below 90%; full depth passes at 99%, fails below 80%.
- **Integrity**: no repeated product in a search, consecutive positions, price above zero and
  not above MRP (failures); sponsored flags only at the positions seen in exploration (warning).
- **Plausibility**: a day whose out-of-stock rate is far from the city's usual (warning), and a
  day whose first screens mostly equal the previous day's (failure: possibly stale).
- **Build warnings**, for example a declared duplicate store that the data no longer supports.

The thresholds are my judgement, set in `pipeline/checks.py`, not measured. On the current
crawl 55 of 56 verdicts are `trusted`; the exception is Bengaluru **depth** on 9 November.
Bengaluru's first-screen numbers that day are trusted, but any metric using positions 9-24
would show a false drop. `measurement_notes` says this in plain words for the page and ask-box.

Anything that shows numbers must read `trust` first and refuse or label what is not trusted.

### Store `S07` is merged into `S03`
`S03` ("Indiranagar") and `S07` ("Indiranagar 100ft Rd") returned identical results on every
page both were crawled (159 of 159 page-1 searches in exploration, 476 of 476 pages in the full
crawl): same products, prices, stock and ad slots. Counting both would
double-count Indiranagar in every Bengaluru number.

- **Raw database:** both stores are kept exactly as crawled, with `S07` flagged as duplicate
  data. Nothing is deleted, so the decision is auditable and reversible.
- **Analytics and metrics:** `S07` is merged into `S03` everywhere (page, checks, ask-box).
  Indiranagar counts once. The merge is applied in one place so no metric can skip it.
- **Basis and limits:** the duplicate is inferred from identical results, not documented by
  the platform. The check is repeated on every crawl. If `S07` ever differs from `S03`, the
  pipeline warns instead of merging silently. Which of the two IDs is the "real" store is
  unknown; `S03` was kept as the lower ID.

Evidence and the other findings are in [EXPLORATION.md](EXPLORATION.md).

### Data the mock does not reliably give
These findings shape the crawler and checks (details and numbers in EXPLORATION.md):
- Rate limit of about 12 requests/s; transient `500`s; silent `200` responses with no `total`
  (treated as invalid, never as "no results").
- Pages 2–3 are permanently unavailable for five stores on 9 November. Those positions are
  recorded as **not measured**, never as zero.
- One slow store (`S10`).

## What I left out
*To write.*

## Running this every night for 40 stores × 150 keywords × 4 times a day
*To write.*

## Where I disagreed with the AI's code
*To write as it happens.*

## Note on the mock's source
I read `quickshelf_mock.py` before exploring it. I did not decode its encoded settings, and
the findings come from observed responses.
