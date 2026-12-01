"""Can a captured search request be reused from Python?

    python tools/replay_check.py captures/search.curl.txt

Sends at most two requests:
  1. the captured first-page search, unchanged;
  2. the same headers and cookies with a different search term.
It stops after the first one if Zepto refuses it. It never creates or alters
signatures or tokens. Response bodies go to captures/ (git-ignored).
"""
import json
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from summarize_capture import parse_curl

SEARCH_PATH = "/search-federator-service/api/v1/search"
NEW_TERM = "paneer"
PAUSE_SECONDS = 5


def first_page_search(requests):
    for req in requests:
        url = urlsplit(req["url"])
        query = dict(parse_qsl(url.query))
        # mode=TYPED only returns type-ahead suggestions; AUTOSUGGEST returns products.
        if url.path == SEARCH_PATH and query.get("pageNumber") == "0" and query.get("mode") == "AUTOSUGGEST":
            return req
    sys.exit("No first-page search request in this capture.")


def send(client, label, req, params, out):
    headers = {k: v for k, v in req["headers"].items() if k != "accept-encoding"}
    headers["cookie"] = req["cookies"]
    url = req["url"].split("?")[0]
    resp = client.get(url, params=params, headers=headers)
    print(f"\n{label}")
    print(f"  status {resp.status_code} | {resp.headers.get('content-type')} | {len(resp.content)} bytes")
    if "x-amzn-waf-action" in resp.headers:
        print(f"  AWS WAF action: {resp.headers['x-amzn-waf-action']}")
    out.write_bytes(resp.content)
    try:
        body = resp.json()
    except ValueError:
        print("  body is not JSON")
        return False
    if isinstance(body, dict):
        print(f"  top-level keys: {list(body)[:12]}")
        if resp.status_code != 200:
            print(f"  error body: {json.dumps(body)[:300]}")
    return resp.status_code == 200


def main(capture):
    req = first_page_search(parse_curl(Path(capture).read_text(encoding="utf-8-sig")))
    params = dict(parse_qsl(urlsplit(req["url"]).query))
    folder = Path(capture).parent
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        if not send(client, f"1. exact replay: {params['query']!r}", req, params,
                    folder / "replay-same.response.json"):
            print("\nRefused. Stopping here.")
            return
        time.sleep(PAUSE_SECONDS)
        send(client, f"2. same headers, new term: {NEW_TERM!r}", req, {**params, "query": NEW_TERM},
             folder / "replay-newterm.response.json")


if __name__ == "__main__":
    main(sys.argv[1])
