"""Calls to Zepto's JSON endpoints, reusing requests captured in DevTools.

Headers and cookies are sent as captured. The only headers changed are the
store ones, which say which dark store to search. Nothing is signed or minted
here: if Zepto refuses a request, the run stops.
"""
import json
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import httpx

from tools.summarize_capture import parse_curl

SEARCH_PATH = "/search-federator-service/api/v1/search"
SUGGEST_PATH = "/api/v1/maps/place/autocomplete/"
DETAILS_PATH = "/api/v1/maps/place/details/"
PAGE_PATH = "/lms/api/v2/get_page"

# 202 and 405 are how AWS WAF answers when it wants a browser challenge or CAPTCHA.
REFUSED_STATUSES = {202, 401, 403, 405}
MAX_ATTEMPTS = 4
MAX_RETRY_AFTER = 120


class SessionRefused(Exception):
    """Zepto will not accept this session. Retrying would not help."""


class FetchFailed(Exception):
    """One request failed after retries. Other requests may still work."""


class CaptureMissing(Exception):
    """A request this run needs is not in the capture files."""


@dataclass
class Template:
    url: str
    params: dict
    headers: dict


def load_template(files, path, **required_params):
    """The most recent captured request for `path`, from the first file that has one."""
    for file in files:
        if not Path(file).exists():
            continue
        matches = []
        for req in parse_curl(Path(file).read_text(encoding="utf-8-sig")):
            url = urlsplit(req["url"])
            params = dict(parse_qsl(url.query))
            if url.path == path and all(params.get(k) == v for k, v in required_params.items()):
                headers = {k: v for k, v in req["headers"].items() if k != "accept-encoding"}
                if req["cookies"]:
                    headers["cookie"] = req["cookies"]
                matches.append(Template(req["url"].split("?")[0], params, headers))
        if matches:
            return matches[-1]
    raise CaptureMissing(f"No captured request for {path} in: {', '.join(map(str, files))}")


def with_store(headers, store_id, secondary_ids):
    """Point captured headers at another store."""
    if headers.get("store_id") == store_id:
        return headers
    changed = {k: v for k, v in headers.items() if k != "store_etas"}  # ETAs belong to the old stores
    changed["store_id"] = changed["storeid"] = store_id
    changed["store_ids"] = ",".join([store_id, *secondary_ids])
    return changed


class Client:
    def __init__(self, pause=3.0, transport=None, sleep=time.sleep, log=print):
        self.http = httpx.Client(timeout=30, follow_redirects=False, transport=transport)
        self.pause, self.sleep, self.log = pause, sleep, log
        self.sent = 0
        self.retries = []  # (label, reason), reported at the end of a run

    def get_json(self, template, params, label, headers=None):
        reason = "unknown"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if self.sent:
                self.sleep(self.pause)
            self.sent += 1
            wait = 2 ** attempt
            try:
                resp = self.http.get(template.url, params=params, headers=headers or template.headers)
            except httpx.TransportError as err:
                reason = type(err).__name__
            else:
                if resp.status_code in REFUSED_STATUSES or "x-amzn-waf-action" in resp.headers:
                    raise SessionRefused(f"{label}: HTTP {resp.status_code}"
                                         f" {resp.headers.get('x-amzn-waf-action', '')}".strip())
                if resp.status_code == 200:
                    try:
                        return resp.json()
                    except json.JSONDecodeError:
                        reason = "200 but not JSON"
                elif resp.status_code == 429:
                    reason = "HTTP 429"
                    retry_after = resp.headers.get("retry-after", "")
                    wait = int(retry_after) if retry_after.isdigit() else 30
                    if wait > MAX_RETRY_AFTER:
                        raise SessionRefused(f"{label}: rate limited for {wait}s")
                elif resp.status_code >= 500:
                    reason = f"HTTP {resp.status_code}"
                else:
                    raise FetchFailed(f"{label}: HTTP {resp.status_code}")
            self.retries.append((label, reason))
            if attempt < MAX_ATTEMPTS:
                self.log(f"    {label}: {reason}, retry {attempt} in {wait}s")
                self.sleep(wait)
        raise FetchFailed(f"{label}: {reason} after {MAX_ATTEMPTS} attempts")
