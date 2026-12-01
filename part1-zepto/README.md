# Part 1: Zepto search results

| File | What it is |
|---|---|
| `zepto_amul_bengaluru_2026-12-01.csv` | The data (all brands; brand of interest: Amul) |
| `HALF_PAGE.md` | How the data was collected and checked, and its limits |
| `samples/` | Saved search responses with session and tracking IDs removed, plus how each address resolved to a store |
| `crawl.py`, `zepto/` | The crawler |
| `tools/` | Helpers used while exploring: summarise a capture without printing secrets, find store fields, test replay |
| `tests/` | Offline tests against a fake Zepto |

## Run it
Needs Python (developed on 3.14).

```powershell
pip install -r requirements.txt
```

The tests need no network and no Zepto session:

```powershell
python -m unittest discover -s tests -t .
```

A live crawl needs your own Zepto session. None is included, because it holds live
cookies and tokens. Follow [CAPTURE.md](CAPTURE.md) to save
`captures/session.curl.txt`, then run:

```powershell
python crawl.py
```

| Option | Effect |
|---|---|
| `--localities koramangala` | Crawl only some localities |
| `--run NAME` | Name the run. The default is today's date (IST). Reuse a name to resume it. |
| `--export-only` | Rebuild the CSV from saved pages without any requests (use with `--run`) |
| `--pause 3` | Seconds between requests |

Results go to `output/<run>/`: `results.csv`, `coverage.json` (what was and wasn't
collected), `raw/` and `locations/`.

Exit codes: `0` complete, `1` some searches failed, `2` stopped (for example, Zepto
challenged the session or a request is missing from the capture). After a stop,
capture again if needed and run the same `--run` name. Saved pages are not refetched.
If a run crosses midnight, pass `--run` with the original date.

## Column notes
- `position`: order across both pages after removing repeats; starts at 1.
- `sponsored`: `yes`/`no` follows Zepto's ad flag; `unknown` if the flag is missing. See the limits in `HALF_PAGE.md`.
- `price`: selling price in rupees.
- `units_available`: Zepto's `availableQuantity`.
- `store_id`: the store Zepto listed that product from.
- `crawled_at`: IST time the page was saved.
