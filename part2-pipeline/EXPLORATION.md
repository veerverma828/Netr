# Step 2: what the mock actually does

Measured against `quickshelf_mock.py` on 2 December 2026 with throwaway probe scripts.
Page 1 of every store × keyword × day (2,016 searches, 2,081 attempts), then pages 2–3
(3,696 searches, 4,129 attempts). Every attempt was logged, not only the final result.

**Disclosure:** I read the mock's source before starting. I did not decode its encoded
settings block, and every finding below is something I saw in the responses.

## Findings

| # | What was observed | Evidence | What the pipeline must do |
|---|---|---|---|
| 1 | **Rate limit.** About 12 requests/s, burst of 12. Above that: `429` with `Retry-After` of 1–3 s. | 64 requests at once: 12 OK, 52 × `429`. Sustained 12/s: 48/48 OK. Sustained 16/s: 5 × `429` in 64. | Pace below the limit (about 8/s) and honour `Retry-After`. |
| 2 | **Transient `500`s**, spread over all stores and days. | 3.1% of page-1 attempts, 2.5% of page 2–3 attempts. Every one succeeded on retry. | Retry with backoff. |
| 3 | **Silent failures.** `200` with `results: []` and **no `total` field**. | 72 of 2,016 page-1 searches (3.6%) and 142 more on pages 2–3. Re-asking returned real data in most cases. | A response without `total` is **invalid, not "no results"**. Retry it. |
| 4 | **Legitimate empty searches carry `total: 0`.** | `matcha powder` in Pune: all 65 valid responses had `total: 0`. | Store these as measured zeros. |
| 5 | **Persistent `502`s: pages 2–3 are unavailable** for stores S01, S02, S04, S05 and S06 on **2026-11-09**. | 110 of 110 requests failed on all 4 attempts, for all 11 keywords tested. Page 1 on that day works. | Retrying cannot fix it. Record the data as **not measured** (positions 9+ only), never as absent. |
| 6 | **One slow store.** S10 takes about 8 s on roughly 30% of requests. | 51 of 168 page-1 requests, 94 of 3,696 later ones. Other stores answer in about 0.02 s. | Timeout above 10 s, or retry. Run requests concurrently so S10 doesn't stall the crawl. |
| 7 | **S07 is a duplicate of S03.** `S03` is "Indiranagar" and `S07` is "Indiranagar 100ft Rd". | 159 of 159 comparable searches had identical results (products, prices, stock, ad slots). Names alone would not have shown this. | **Decision: merge S07 into S03 for all analytics and metrics. Keep both in the raw database, with S07 flagged as duplicate data.** See "Decision: S07" below. |
| 8 | Page 1 is internally consistent. | Result counts, `has_next`, positions, price ≤ MRP and boolean flags had no problems in 1,944 valid responses. | Keep these as automatic checks anyway. |
| 9 | **Sponsored slots are fixed:** positions 1 and 5, two per search with results. | 1,879 of 1,879 non-empty page-1 responses. | Sponsored share of the first screen is therefore structurally capped. Organic share is the more informative number. |
| 10 | **Background out-of-stock rate is about 8%** across all listings. | 8.1% overall. | A single out-of-stock day is mostly noise. Look for persistent runs. |
| 11 | **Responses are deterministic.** | 54 of 54 re-asked successes were identical (6 hit transient errors). | Re-crawling is safe, and a diff between two crawls means a real change or a failure. |
| 12 | The response never named a different store, day, keyword or page from the one requested. | 0 mismatches in about 6,000 successes. | Still verify this on every response. |

Totals seen: 0, 6, 20 and 24, giving 1, 1 (empty), 3 pages per search.

## Decision: S07

- **Raw data:** both stores are crawled and stored exactly as returned. `S07` is flagged
  as a duplicate of `S03`. Nothing is deleted, so the decision can be reversed or audited.
- **Analytics and metrics:** `S07` is excluded everywhere (page, checks, ask-box). Indiranagar
  counts once, as `S03`.
- **Why:** identical results from two store IDs would double-count Indiranagar in every
  Bengaluru total and make Bengaluru look larger than it is.
- **Basis:** the duplicate is inferred from identical results (159 of 159), not from any
  documentation. It could change if the platform later gives the stores different results,
  so the check is repeated on every crawl. If `S07` ever differs from `S03`, the pipeline
  warns and does **not** merge silently.
- **Unverified:** I don't know which ID is the "real" one. `S03` was kept because it is the
  lower ID and has the cleaner name. That is a naming choice, not a finding.
- **Cost:** `S07` costs about 1/12 of the crawl requests for no new information. A production
  crawler could skip it once the duplicate is confirmed. Here it is kept to verify the check.

## Signals, rechecked on the full crawl
The first probe saw these on incomplete result lists, because it treated silent failures as
successes. They were recounted after the crawler and checks, with `S07` merged, comparing
1–10 November with 11–14 November. Figures are plain averages per search with results, so
they are not weighted by search volume like the shares on the page.

- **Bengaluru:** Peakfuel's organic first-screen slots fell from 2.17 to 1.88 per search,
  mostly on `protein bar` (2.45 to 1.46) and `energy bar` (3.10 to 1.58).
- **Brawn's sponsored slots** in Bengaluru rose from 0.36 to 0.65 per search, and from 0.4 to
  2.0 on both of those keywords, which is both sponsored slots.
- **Pune:** little change, 2.34 to 2.39 organic slots per search.
- **Stock:** every listing of Peakfuel product `P001` seen at `S04` (Whitefield) and `S05`
  (Jayanagar) was out of stock on each day from 11 to 14 November.

These show what changed together; they do not prove the cause.

## Consequences for the design
1. Crawl **page 1 for everything first**, since pages 2–3 can fail persistently.
2. Each request is recorded as *ok*, *ok-empty*, *failed* or *not-measured*, with its attempts.
3. "Not measured" is carried into the page and ask-box rather than shown as zero.
4. About 6,000 requests need about 12–15 minutes at a safe pace.
5. Store merging happens in one place (a store mapping applied by the analytics layer), so no
   metric can forget to apply it.
