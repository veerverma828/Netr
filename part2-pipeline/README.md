# Part 2: QuickShelf pipeline for Peakfuel

**Status: in progress.** Built so far: the mock's behaviour has been measured
([EXPLORATION.md](EXPLORATION.md)), the crawler (resumable), the storage layer, the checks, the page and the ask-box.
The ask-box has never been run against a live model service (no key was available while
building); everything else it depends on is tested. Sections marked *to write* are required by the brief and are filled in as each
piece is finished.

## How to run it
Python 3.10+. Built and tested on 3.14.

```powershell
pip install -r requirements.txt
python quickshelf_mock.py            # terminal 1: the fake platform on http://127.0.0.1:8765
python crawl.py                      # terminal 2: about 13 minutes; safe to stop (Ctrl+C) and run again
python build.py                      # turns the crawl into tables and views (a second)
python check.py                      # judges whether the data can be trusted, lists what was not measured
python server.py                     # the morning page and ask-box at http://127.0.0.1:8000
python eval.py tools                 # how we know the ask-box is right (no key needed)
python eval.py local                 # golden questions through the no-key fallback
python -m unittest discover -s tests -t .
```

`crawl.py` and `build.py` both write `data/quickshelf.db`. Useful options: `crawl.py --days 2026-11-14`
for one day, `--retry-unavailable` to retry pages that failed with 502 earlier. The ask-box uses a
language model if a key is set in `.env` or your terminal (never in chat or a committed file) and a built-in rule-based
fallback otherwise. Any OpenAI-compatible service works:

| Variable | Meaning |
|---|---|
| `OPENAI_API_KEY` | The key. Required for a language model. `GROQ_API_KEY` is accepted as the same thing |
| `OPENAI_BASE_URL` | Optional. The service's address; leave unset for OpenAI. If the key starts with `gsk_` (a Groq key) Groq's address is used automatically |
| `OPENAI_MODEL` | Optional. Defaults to `llama-3.3-70b-versatile` for Groq and `gpt-4o-mini` otherwise (`GROQ_MODEL` accepted) |

Put them in a `.env` file next to `server.py` (copy `.env.example`; `.env` is ignored by git, so a key never
gets committed), or set them in your terminal. A variable set in the terminal overrides the file. Restart the
server after changing either.

```powershell
copy .env.example .env     # then open .env and fill in OPENAI_API_KEY
```

There is one client, so nothing to choose between. `python eval.py live` runs the golden questions through
it (it asks first). Only the Groq path has been written against its documentation; none has been run live.

## Main choices and why

### Stack
Python for everything, with SQLite for storage and one plain HTML page. One language and
no database server to set up, and short enough to explain and change live. The ask-box uses the
official `openai` SDK, which Groq and many other services accept through their OpenAI-compatible
endpoints, so one client class covers Groq (`GROQ_API_KEY`, default `llama-3.3-70b-versatile`, which Groq's
tool-use docs list as supporting tool and parallel tool calls) and OpenAI or any compatible service
(`OPENAI_API_KEY`, `OPENAI_BASE_URL`; a `gsk_` key selects Groq on its own). It works without a key.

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

### The page: one screen, four questions
`python server.py` serves one page (plain HTML, inline SVG charts, no external libraries, works
offline) from `pipeline/metrics.py`, which holds every number so the ask-box can reuse it. It
answers the brief's four morning questions in the order a brand manager asks them:

1. **How visible were we, and is it going up or down?** Peakfuel's share of first-screen slots
   (positions 1-8), with **organic (owned) and paid (rented) kept apart**, for all stores and for
   each city, with a 14-day line.
2. **Where did we lose ground?** Keyword x city moves ranked by what they cost the overall share,
   with a bar per store. Big searches count more: shares are weighted by monthly searches.
3. **Is it a competitor, our ads or stock?** Each loss lists what changed alongside it:
   competitor sponsored slots, competitor organic gains, our own ad changes, and our stock
   problems (including a statement when stock does *not* explain the loss).
4. **Is anything out of stock that shouldn't be?** Our products out of stock on every listing for
   2+ days in a row up to the latest day. 2 days is "Watch", 3+ is "Act now".

Days the checks do not trust are shown as **gaps, never as zeros**, and a banner says so.

How the numbers are defined, and the choices I made (all are judgement, none are measured):
- **Equal weight per store.** The data has no store traffic, so every store counts the same.
- **Comparison windows:** the last 3 days against the 7 days before, **leaving out the one day
  between**. I added that gap after seeing that Brawn's push began on 11 November, which blurred
  the baseline and understated the change. This was tuned on the data I had; a change that starts
  earlier inside the baseline would still be understated.
- **Noise rule:** a move is reported only if it is more than twice its own standard error,
  estimated from the day-to-day spread inside the two windows. On the current data this keeps the two
  Bengaluru losses and drops moves such as Pune protein bar at -2.3 pts. With only 3 recent days the
  estimate is itself rough.
- **Drivers are evidence, not proof.** A competitor must add at least 0.4 sponsored slots per
  store per day (or 0.3 organic slots and at least 40% of what we lost). Stock counts as the
  driver only if the affected stores fell 3+ points more than the rest. A first version of the
  organic rule was too eager (it fired on one refilled slot) and I tightened it after a test showed it.
- **Empty searches** (zero results) are left out of the average rather than counted as 0%.
- **Stock:** a product counts as out of stock only if every listing of it was, because
  about 9 in 10 single out-of-stock days clear by the next day.

On the current crawl the page's main finding is that Peakfuel's organic share in Bengaluru fell,
driven by `protein bar` (-11.0 pts) and `energy bar` (-18.9 pts) from 11 November, when Brawn took
both sponsored slots. Our own ads did not change, and `P001` (Chocolate Protein Bar Small) has been
out of stock for 4 days in Jayanagar and Whitefield but those stores did not fall more than the rest.
I recomputed the headline shares, the windows' change, one loss and the stock runs with plain SQL
instead of the metrics module, and they matched.

### The ask-box: answers from tools, checked figure by figure
A brand manager types a question; the answer comes with a "How we know" panel listing every data
lookup and its result, and a verdict on the figures. Design in order of importance:

1. **The model cannot query the data.** It may only call six typed functions (`pipeline/ask_tools.py`)
   over the same `Metrics` the page uses, so the page and the chat cannot disagree. No SQL, and no
   arithmetic left to the model: changes and shares come back already worked out, rounded once.
   Named periods (`yesterday`, `this_week`, ...) are resolved by code, because "this week" is the
   classic place a model picks the wrong dates. Store, city and keyword arguments are enums taken from the data.
2. **Every figure is checked** (`pipeline/grounding.py`). Each number in an answer must equal a
   tool-result number rounded the same way. If not, the model is sent back once to fix it; if it still
   fails, the answer is shown **with a warning naming the figures**, never silently. A second check
   catches "up 4.5 points" when the data says down 4.5.
3. **Trust carries through.** A day the checks do not trust comes back as "not trusted", never zero;
   the system prompt requires the answer to say so. Questions about sales, clicks, forecasts or other
   companies' reasons are declined.
4. **No silent downgrade.** With no model key a rule-based fallback answers (and says so on the
   page). A key that is set but refused or failing is reported as an error, not quietly replaced.

**What the figure check does not prove.** It shows a number is real, not that it answers the question
asked, and it does not judge wording ("caused by"). Its rule is deliberately simple: it checks figures
with a %, "points" or "slots", any decimal, and whole numbers of 100 or more, and ignores dates, ids
and small plain numbers like "7 days". The evaluation below found the gap in practice.

**How I know it is right** (`python eval.py ...`; expected figures come from `evals/truth.py`, plain SQL
that shares no code with the app; 33 golden questions across visibility, competitors, losses, stock,
data quality, things that must be declined, and an ambiguous one):

| Check | Result |
|---|---|
| Tools return every figure a correct answer needs, for all 26 question plans | 26 of 26 |
| Checker accepts the true figure / flags a corrupted one | 32 of 32 / 32 of 32 |
| Checker flags a flipped direction on a real change | yes |
| No-key fallback on the golden questions it was built alongside | 33 of 33 |
| No-key fallback on 15 reworded questions it was **not** built for | **9 of 15** |
| Live language model on the golden questions | **not run yet**; `python eval.py live` |

The 33 of 33 only shows the fallback is consistent with its own rules. The reworded set is the
honest number. Its first run (`evals/report_local_heldout_first_run.md`) was 9 of 15 and exposed a real
flaw: two questions it should have declined ("How many rupees did protein bar earn us?") got another
question's real protein bar numbers. The figure check could not catch that. I fixed the rule and
re-ran: still 9 of 15, but none are answered with another question's numbers, and **no answer in any
run stated an unverified figure**. After that fix the reworded set is no longer a clean test. I also
widened the grader's list of refusal phrases after seeing two correct refusals fail it. The
remaining failures are omissions (no tool called, or a generic "here is what I can answer"), not
wrong answers. The language model is expected to do better on wording; that is unmeasured until
the live run, which asks before using your model quota.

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
