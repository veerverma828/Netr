# Netr take-home: Zepto data and a QuickShelf pipeline

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](part2-pipeline/README.md#how-to-run-it)
[![Server: FastAPI](https://img.shields.io/badge/Server-FastAPI-009688?logo=fastapi&logoColor=white)](part2-pipeline/README.md#the-page-one-screen-four-questions)
[![Storage: SQLite](https://img.shields.io/badge/Storage-SQLite-003B57?logo=sqlite&logoColor=white)](part2-pipeline/README.md#storage-one-sqlite-file-raw-data-kept-apart-from-derived-data)
[![Ask-box: OpenAI-compatible](https://img.shields.io/badge/Ask--box-OpenAI--compatible-412991)](part2-pipeline/README.md#the-ask-box-answers-from-tools-checked-figure-by-figure)
[![Model key: optional](https://img.shields.io/badge/Model%20key-optional-6f42c1)](part2-pipeline/README.md#how-to-run-it)
[![Part 2 tests: 181 passing](https://img.shields.io/badge/Part%202%20tests-181%20passing-2ea44f)](part2-pipeline/README.md#how-to-run-it)

Two pieces of work: real search results collected from Zepto for three Bengaluru addresses, and an end-to-end
pipeline over the practice platform QuickShelf that ends in a one-page morning view with an ask-box.

**Jump to:** [Run Part 2](part2-pipeline/README.md#how-to-run-it) ·
[Part 1 half-page note](part1-zepto/HALF_PAGE.md) ·
[Part 1 data (CSV)](part1-zepto/zepto_amul_bengaluru_2026-12-01.csv) ·
[How answers are checked](part2-pipeline/README.md#the-ask-box-answers-from-tools-checked-figure-by-figure)

## What is where

| Part | Folder | Start here |
|---|---|---|
| **1. Get the data** | [`part1-zepto/`](part1-zepto) | [README](part1-zepto/README.md) · [half-page note](part1-zepto/HALF_PAGE.md) · [CSV](part1-zepto/zepto_amul_bengaluru_2026-12-01.csv) · [raw response samples](part1-zepto/samples) |
| **2. Build the pipeline** | [`part2-pipeline/`](part2-pipeline) | [README](part2-pipeline/README.md) · [what the mock does](part2-pipeline/EXPLORATION.md) · [evaluation reports](part2-pipeline/evals) |

## Part 2 write-ups

- [How to run it](part2-pipeline/README.md#how-to-run-it)
- [Main choices and why](part2-pipeline/README.md#main-choices-and-why)
- [What I left out](part2-pipeline/README.md#what-i-left-out)
- [Running this every night for 40 stores × 150 keywords × 4 times a day](part2-pipeline/README.md#running-this-every-night-for-40-stores--150-keywords--4-times-a-day)
- [Where I disagreed with the AI's code](part2-pipeline/README.md#where-i-disagreed-with-the-ais-code)

## Architecture of Part 2

Each piece feeds the next.

```mermaid
flowchart LR
    mock["QuickShelf<br/>mock"] -->|crawl.py| raw[("Raw<br/>responses")]
    raw -->|build.py| views[("Tables<br/>and views")]
    views -->|check.py| trust[("Trust<br/>verdicts")]
    views --> metrics["metrics.py"]
    trust --> metrics
    metrics --> page["Morning page"]
```

The ask-box reads the same numbers as the page, and only through six typed tools.

```mermaid
flowchart LR
    question["Question"] --> model["Language model,<br/>or local rules"]
    model <--> tools["Six typed tools"]
    tools <--> metrics["metrics.py"]
    model --> verify["Figure check"]
    verify --> answer["Answer"]
```

| Piece | Where it lives (inside `part2-pipeline/`) |
|---|---|
| Crawler | `crawl.py`, `pipeline/crawler.py`, `pipeline/fetcher.py`, `pipeline/ledger.py`, `pipeline/validate.py` |
| Storage (one SQLite file) | `build.py`, `pipeline/build.py`, `config/store_aliases.json` |
| Checks | `check.py`, `pipeline/checks.py` |
| Page | `server.py`, `pipeline/metrics.py`, `web/index.html` |
| Ask-box | `pipeline/ask.py`, `pipeline/ask_tools.py`, `pipeline/grounding.py`, `pipeline/local_model.py` |
| Evidence | `eval.py`, `evals/`, `tests/` |
