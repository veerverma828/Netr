# Part 2: QuickShelf pipeline for Peakfuel

**Status: in progress.** Built so far: the mock is set up and its behaviour has been measured
([EXPLORATION.md](EXPLORATION.md)). The crawler, storage, checks, page and ask-box are not
built yet. Sections marked *to write* are required by the brief and are filled in as each
piece is finished.

## How to run it
*To write once the pieces exist.* Today, only the mock runs:

```powershell
python quickshelf_mock.py
```

It serves `http://127.0.0.1:8765` (Python 3.10+, standard library only).

## Main choices and why

### Stack
Python for everything, with SQLite for storage and one plain HTML page. One language and
no database server to set up, and short enough to explain and change live.
*The ask-box model choice and key handling are to write.*

### Store `S07` is merged into `S03`
`S03` ("Indiranagar") and `S07` ("Indiranagar 100ft Rd") returned identical results in all
159 comparable searches: same products, prices, stock and ad slots. Counting both would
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
