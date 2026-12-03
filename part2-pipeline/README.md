# Part 2: QuickShelf pipeline for Peakfuel

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](#how-to-run-it)
[![Server: FastAPI](https://img.shields.io/badge/Server-FastAPI-009688?logo=fastapi&logoColor=white)](#the-page-one-screen-four-questions)
[![Storage: SQLite](https://img.shields.io/badge/Storage-SQLite-003B57?logo=sqlite&logoColor=white)](#storage-one-sqlite-file-raw-data-kept-apart-from-derived-data)
[![Ask-box: OpenAI-compatible](https://img.shields.io/badge/Ask--box-OpenAI--compatible-412991)](#the-ask-box-answers-from-tools-checked-figure-by-figure)
[![Works without a key](https://img.shields.io/badge/Model%20key-optional-6f42c1)](#optional-a-language-model-for-the-ask-box)
[![Tests: 181 passing](https://img.shields.io/badge/Tests-181%20passing-2ea44f)](#checks-you-can-run)

A pipeline that crawls QuickShelf (a practice quick-commerce platform), stores what it finds, checks whether the
data can be trusted, and shows Peakfuel's brand manager one morning page with an ask-box. The mock's behaviour is
measured in [EXPLORATION.md](EXPLORATION.md). The code has 181 automated tests. The ask-box has been spot-checked against Groq with
`openai/gpt-oss-120b`; the full question set has not been run against a live model (see ["How I know it is right"](#how-i-know-it-is-right)).

**Jump to:** [Run it](#how-to-run-it) · [How answers are checked](#how-i-know-it-is-right) · [What I left out](#what-i-left-out) · [Scaling plan](#running-this-every-night-for-40-stores--150-keywords--4-times-a-day) · [Disagreements with the AI](#where-i-disagreed-with-the-ais-code)

## Contents
- [Architecture at a glance](#architecture-at-a-glance)
- [How to run it](#how-to-run-it)
  - [Optional: a language model for the ask-box](#optional-a-language-model-for-the-ask-box)
  - [Checks you can run](#checks-you-can-run)
- [Main choices and why](#main-choices-and-why)
  - [Stack](#stack)
  - [Storage](#storage-one-sqlite-file-raw-data-kept-apart-from-derived-data)
  - [Checks](#checks-trust-is-decided-before-anything-is-shown)
  - [The page](#the-page-one-screen-four-questions)
  - [The ask-box](#the-ask-box-answers-from-tools-checked-figure-by-figure)
  - [How I know it is right](#how-i-know-it-is-right)
  - [Store `S07` is merged into `S03`](#store-s07-is-merged-into-s03)
  - [Data the mock does not reliably give](#data-the-mock-does-not-reliably-give)
- [What I left out](#what-i-left-out)
- [Running this every night for 40 stores × 150 keywords × 4 times a day](#running-this-every-night-for-40-stores--150-keywords--4-times-a-day)
- [Where I disagreed with the AI's code](#where-i-disagreed-with-the-ais-code)
- [Note on the mock's source](#note-on-the-mocks-source)

---

## Architecture at a glance

Each piece feeds the next, and the page and the ask-box read the same numbers.

```mermaid
flowchart TB
    mock["quickshelf_mock.py<br/>practice platform"] -->|HTTP| crawl["crawl.py<br/>resumable crawler"]
    subgraph db["data/quickshelf.db (SQLite)"]
        raw[("Raw responses<br/>and every attempt")]
        derived[("Derived tables<br/>and v_* views")]
        trust[("Trust verdicts<br/>and measurement notes")]
    end
    crawl --> raw
    raw -->|build.py| derived
    derived -->|check.py| trust
    derived --> metrics["pipeline/metrics.py<br/>every number, defined once"]
    trust --> metrics
    metrics --> page["server.py + web/index.html<br/>the morning page"]
    metrics --> tools["Six typed tools"]
    page -->|question| model["Language model,<br/>or local rules without a key"]
    model <--> tools
    model --> verify["Figure check"]
    verify -->|answer| page
```

| Piece | Where it lives |
|---|---|
| Crawler | `crawl.py`, `pipeline/crawler.py`, `pipeline/fetcher.py`, `pipeline/ledger.py`, `pipeline/validate.py` |
| Storage | `build.py`, `pipeline/build.py`, `config/store_aliases.json` |
| Checks | `check.py`, `pipeline/checks.py` |
| Page | `server.py`, `pipeline/metrics.py`, `web/index.html` |
| Ask-box | `pipeline/ask.py`, `pipeline/ask_tools.py`, `pipeline/grounding.py`, `pipeline/local_model.py` |
| Evidence | `eval.py`, `evals/`, `tests/`, [EXPLORATION.md](EXPLORATION.md) |

---

## How to run it
Python 3.10+ (built and tested on 3.14). Run everything from this folder, in PowerShell.

**1. Install**

```powershell
pip install -r requirements.txt
```

**2. Start the fake platform** and leave it running in its own terminal (`http://127.0.0.1:8765`)

```powershell
python quickshelf_mock.py
```

**3. In a second terminal, build the data.** The database is not in the repository, so do this first.

```powershell
python crawl.py     # about 13 minutes; safe to stop with Ctrl+C and run again, it resumes
python build.py     # turns the crawl into tables and views (a second)
python check.py     # decides what can be trusted and lists what was not measured
```

**4. Open the page**

```powershell
python server.py    # http://127.0.0.1:8000
```

The ask-box works straight away with its built-in fallback. To use a language model, add a key first (below).

### Optional: a language model for the ask-box
Copy the example file, open `.env` and fill in the key yourself:

```powershell
copy .env.example .env
```

| Variable | Meaning |
|---|---|
| `OPENAI_API_KEY` | The key. Any OpenAI-compatible service works. `GROQ_API_KEY` is accepted as the same thing. A Groq key (starts with `gsk_`) selects Groq's address by itself |
| `OPENAI_BASE_URL` | Optional. Only for services other than OpenAI or Groq |
| `OPENAI_MODEL` | Optional. Defaults to `openai/gpt-oss-120b` for Groq and `gpt-4o-mini` otherwise (`GROQ_MODEL` accepted). Pick a model that supports tool calls |

> [!IMPORTANT]
> `.env` is ignored by git, so a key is never committed. A variable set in the terminal overrides the file. Restart the
> server after changing either. Never paste a key into a chat or a committed file.

### Checks you can run

```powershell
python -m unittest discover -s tests -t .   # all 181 tests, no key and no network needed
python eval.py tools                        # do the tools return every figure a correct answer needs (no key)
python eval.py local                        # golden questions through the no-key fallback
python eval.py live                         # the same through your model; asks before using your quota
```

> [!TIP]
> Useful options: `crawl.py --days 2026-11-14` for one day, `--retry-unavailable` to retry pages that failed with
> 502 earlier. Both `crawl.py` and `build.py` write `data/quickshelf.db`.

---

## Main choices and why

### Stack
Python for everything, with SQLite for storage and one plain HTML page. One language and
no database server to set up, and short enough to explain and change live. The ask-box uses the
official `openai` SDK, which Groq and many other services accept through their OpenAI-compatible
endpoints, so one client class covers Groq (`GROQ_API_KEY`, default `openai/gpt-oss-120b`, which Groq
recommends in place of `llama-3.3-70b-versatile`, shut down on 16 August 2026) and OpenAI or any compatible service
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

> [!IMPORTANT]
> Anything that shows numbers must read `trust` first and refuse or label what is not trusted.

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
When the latest days are missing, for example after a crawl stopped partway, the losses and stock sections
say **Not measured** and name the cities and days, and the ask-box does the same. An empty list is never
shown as an all-clear for something that could not be looked at.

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
- **Since when:** a change's start is the first day of the unbroken run, ending on the latest day, in which
  the daily value is past halfway from the 7-day "before" average to the 3-day "after" average. It is only
  given for changes that pass the noise rule. A day that was not measured does not end the run, and if one
  sits just before it the date is shown as "or earlier". One noisy day can make the date look later than it was.
- **Empty searches** (zero results) are left out of the average rather than counted as 0%.
- **Stock:** a product counts as out of stock only if every listing of it was, because
  about 9 in 10 single out-of-stock days clear by the next day.

On the current crawl the page's main finding is that Peakfuel's organic share in Bengaluru fell,
driven by `protein bar` (-11.0 pts) and `energy bar` (-18.9 pts), both lower since 11 November, when Brawn took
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

> [!WARNING]
> **What the figure check does not prove.** It shows a number is real, not that it answers the question
> asked, and it does not judge wording ("caused by"). Its rule is deliberately simple: it checks figures
> with a %, "points" or "slots", any decimal, and whole numbers of 100 or more, and ignores dates, ids
> and small plain numbers like "7 days". The evaluation below found the gap in practice.

### How I know it is right
`python eval.py ...`; expected figures come from `evals/truth.py`, plain SQL
that shares no code with the app; 33 golden questions across visibility, competitors, losses, stock,
data quality, things that must be declined, and an ambiguous one:

| Check | Result |
|---|---|
| Tools return every figure a correct answer needs, for all 26 question plans | 26 of 26 |
| Checker accepts the true figure / flags a corrupted one | 32 of 32 / 32 of 32 |
| Checker flags a flipped direction on a real change | yes |
| No-key fallback on the golden questions it was built alongside | 33 of 33 |
| No-key fallback on 15 reworded questions it was **not** built for | **9 of 15** |
| Live language model on the golden questions | **not run**; spot-checked on Groq (below). `python eval.py live` runs the set |

#### Live spot check
I asked `openai/gpt-oss-120b` on Groq eight questions of the kind above and compared
each answer with the tool results by reading it. On that pass six were right and two were wrong: it counted
three out-of-stock products as four, and it presented the all-stores trend as Pune against Bengaluru. Both
pass the figure check, which tests numbers, not what they are attached to, and does not read numbers written
as words. Earlier tries also misread a note about 9 November, and some questions failed outright because the
model sent `null` for unused tool parameters and the service rejected the call. The tools now return the
counts, name the combined trend for what it is, accept `null`, and the note is reworded. The failed or wrong
questions were asked again once and answered correctly. This is a small hand check, not a measured accuracy.
Each question used about 4,000 to 4,700 tokens, so on Groq's free tier (8,000 tokens a minute for this model)
several questions in quick succession can hit the limit.

#### Reviewer-style questions
I also asked the fallback ten questions of the kind in the brief and its
background page. It first answered several badly: "is it going up or down" listed losses, "a competitor, our
ads, or stock" answered only stock, two cities came back as one, and "which stores are worst", "since when"
and "what happened on 9 November" had no real answer. These are fixed and covered by `tests/test_since.py`.
Because I fixed the rules against those questions, they show the cases work, not how the fallback copes with
new wording.

> [!NOTE]
> The 33 of 33 only shows the fallback is consistent with its own rules. The reworded set is the
> honest number. Its first run (`evals/report_local_heldout_first_run.md`) was 9 of 15 and exposed a real
> flaw: two questions it should have declined ("How many rupees did protein bar earn us?") got another
> question's real protein bar numbers. The figure check could not catch that. I fixed the rule and
> re-ran: still 9 of 15, but none are answered with another question's numbers, and **no answer in any
> run stated an unverified figure**. After that fix the reworded set is no longer a clean test. I also
> widened the grader's list of refusal phrases after seeing two correct refusals fail it. The
> remaining failures are omissions (no tool called, or a generic "here is what I can answer"), not
> wrong answers. The language model is expected to do better on wording; that is unmeasured until
> the live run, which asks before using your model quota.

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

---

## What I left out
Some of this was the deadline, and some was a choice. I would do all of it with more time.

- **A plain HTML page instead of React.** I normally build front ends in React. For this deadline I used one
  HTML file with inline SVG charts, which needs no build step and is easy to read and change. With more time I
  would move it to React with real components and a proper chart library.
- **No automatic scheduling or alerts.** Every run is started by hand, and nothing sends a message when
  coverage drops. The checks exist (`check.py`); nothing runs them on its own yet. See the next section.
- **Fewer automated test cases than I would like.** The 181 tests cover the logic: the crawler, the build, the
  checks, the metrics, the tools and the figure check. They do not cover a full unattended run from start to
  finish, the page in a real browser, or a live model. I kept this limited for now and plan to add more.
- **The ask-box has not been properly evaluated against a live model.** I only spot-checked it. The fallback scored
  only 9 of 15 on reworded questions. A full live run and a larger reworded set would show how well a real model does.
- **Thresholds are my judgement, not measured.** Trust thresholds, the 3-day and 7-day windows and the
  "twice the standard error" noise rule were set by me, and the windows were tuned on the data I had. Stores
  count equally because the data has no traffic numbers.
- **One brand at a time, and a hand-written duplicate-store file.** The brand is fixed to Peakfuel, and `S07 = S03`
  comes from a small config file that the build checks against the data. A new duplicate would be missed
  until someone adds it.
- **No login on the page, and a per-server rate limit.** The page and ask-box are open to anyone who can reach
  the server, and the question limit lives in memory. That is fine on a laptop, not on the internet.
- **Only the practice platform.** The real platform's limits, errors and data may differ from what I measured.

---

## Running this every night for 40 stores × 150 keywords × 4 times a day
**The size of it.** 40 stores × 150 keywords × 4 runs a day is 24,000 searches a day. Each search can need up to
three pages, so that is up to about 72,000 page requests a day, or about 18,000 per run. The crawler today paces itself
at 8 requests a second (the practice platform allows about 12). At that pace, 72,000 requests is about
2.5 hours of waiting every day, and one run of 18,000 is about 40 minutes, before any retries. If the real platform
is stricter than the mock, it is longer.

**What breaks first.** The current setup is one script on one machine writing to one SQLite file. Two things
fail as it grows:

- **It is too slow.** One script, even with several threads, cannot finish four runs a day on time once the
  platform is slower or limits us harder.
- **SQLite allows only one writer at a time.** The crawler saves after every request. With more workers
  writing at once they queue up behind each other and hit "database is locked" errors.

**What I would do to run it reliably**
1. **Schedule the 4 daily runs automatically** with cron, or with Airflow if we want retries, history and alerts
   in one place. Nobody should have to start a crawl.
2. **Split the work by store across parallel workers**, each with its own rate limit, and proxies if the
   platform limits by address. A store that is slow or blocked then only delays its own worker.
3. **Fetch page 1 for all stores first**, then pages 2 and 3. The top of the screen decides visibility, so it
   is captured fastest, and a late or failed run still gives the most important numbers. The crawler already
   does page 1 first within a store; this extends the idea across all stores.
4. **Replace SQLite with PostgreSQL**, so many workers can write safely at the same time. The raw, derived and
   view layers carry over as they are; the queries are plain SQL.
5. **Run `check.py` automatically after every batch**, and send a Slack or email alert when data coverage
   drops. The checks already weight coverage by search volume and say which day and city cannot be trusted.

> [!NOTE]
> **Already built that helps.** The crawler resumes after a stop, keeps every attempt, and records what was not
> measured instead of writing zero, so a failed worker leaves a clear gap rather than wrong numbers. None of the
> scaling above has been built or tested; it is a plan.

---

## Where I disagreed with the AI's code
I used an AI assistant for this project. These are the places where I did not agree with what it produced or
proposed, and what I asked for instead.

1. **Which model the ask-box uses.** The plan was a Claude model with a key in an environment variable. I
   asked for the Groq SDK instead, with a no-key fallback so everything runs and tests without a key.
2. **One client, not one per provider.** The AI wrote a Groq-only client and pointed out that reviewers with a
   different provider's key would silently get the weak fallback. I disagreed with the answer it proposed (a
   separate class for each provider): Groq already speaks the OpenAI protocol, so I asked for one
   OpenAI-compatible client that detects the provider from the key. I also asked for a `.env` file, where the AI
   had only described setting terminal variables.
3. **The first page design.** I sent several rounds of corrections. The first version was a narrow column with
   large empty sides. The next had too much empty space at the top, with charts cut off. Then the hero figure
   looked misaligned, wrapped badly and had some low-contrast text. I judged each version on my own screen and
   asked for the layout, spacing and hierarchy to be fixed.
4. **Sponsored products in Part 1.** The AI treated sponsored detection as unverified. I looked on the site myself,
   found no sponsored product, and told it to mark `sponsored` as `no`.
5. **Extra rows in the Part 1 CSV.** The AI's parser counted six products from a "More to Explore" block as
   search results for `paneer`. I asked for them to be removed.
6. **Fresh browser captures for every crawl.** I questioned why Part 1 needs a newly saved capture each time. The
   reason is that the crawler replays a browser session it cannot create itself. Zepto challenged it three times
   (once 8–9 minutes after a capture, cause unknown), and the crawler stops rather than try to get around that
   bot protection. I accepted the reason, but it is still a limit: Part 1 cannot run unattended.

**Where I agreed.** The AI recommended merging store `S07` into `S03` because their results were identical. I
agreed, and set the rule: merge for all analytics and keep both in the raw data, flagged as a duplicate.

---

## Note on the mock's source
I read `quickshelf_mock.py` before exploring it. I did not decode its encoded settings, and
the findings come from observed responses.
