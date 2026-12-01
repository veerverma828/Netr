"""Polite, retrying HTTP calls to QuickShelf.

Behaviours come from EXPLORATION.md: about 12 requests/s allowed, `429` with
Retry-After, transient 500s, silent empty 200s, a slow store (about 8 s), and
pages that return 502 every time.
"""
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from .validate import check_search

# How many tries each kind of failure gets before the request is given up on.
CAPS = {"http_500": 5, "network": 4, "not_json": 3, "invalid": 4}
UNAVAILABLE_AFTER = 3        # consecutive-looking 502s: "upstream_unavailable" is persistent
MAX_FAILURES = 8             # all non-429 failures together
MAX_RATE_LIMIT_WAITS = 30
DEFAULT_RETRY_AFTER = 2


@dataclass
class Outcome:
    state: str                       # ok | failed | unavailable
    total: int = None
    body: str = None                 # raw response text, only when ok
    last_outcome: str = ""
    attempts: list = field(default_factory=list)


class Pacer:
    """Shared by all workers: spaces requests out, and pauses everyone after a 429."""

    def __init__(self, rate, clock=time.monotonic, sleep=time.sleep):
        self.interval, self.clock, self.sleep = 1.0 / rate, clock, sleep
        self.lock = threading.Lock()
        self.next_slot = 0.0
        self.pause_until = 0.0

    def wait(self):
        while True:
            with self.lock:
                now = self.clock()
                if now < self.pause_until:
                    delay, paused = self.pause_until - now, True
                else:
                    slot = max(now, self.next_slot)
                    self.next_slot = slot + self.interval
                    delay, paused = slot - now, False
            if delay > 0:
                self.sleep(delay)
            if not paused:
                return

    def pause(self, seconds):
        with self.lock:
            self.pause_until = max(self.pause_until, self.clock() + seconds)


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Fetcher:
    def __init__(self, base_url, rate=8.0, timeout=15.0, transport=None,
                 clock=time.monotonic, sleep=time.sleep):
        self.base = base_url.rstrip("/")
        self.http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False)
        self.pacer = Pacer(rate, clock, sleep)
        self.sleep = sleep

    def get_search(self, store, keyword, day, page):
        params = {"store": store, "keyword": keyword, "day": day, "page": page}
        return self._get("/v1/search", params, lambda body: check_search(body, store, keyword, day, page))

    def get_catalog(self, path):
        def check(body):
            key = path.rsplit("/", 1)[-1]
            return None if isinstance(body, dict) and isinstance(body.get(key), list) and body[key] else f"no {key}"
        return self._get(path, None, check)

    def _get(self, path, params, check):
        """Retry until the response is valid, or give up and say why."""
        log, failures, by_kind, waits = [], 0, Counter(), 0
        while True:
            self.pacer.wait()
            started, status, text, detail = time.monotonic(), None, None, ""
            try:
                resp = self.http.get(self.base + path, params=params)
            except httpx.TransportError as err:
                kind, detail = "network", type(err).__name__
            else:
                status, text = resp.status_code, resp.text
                kind = None
                if status == 200:
                    try:
                        reason = check(resp.json())
                    except ValueError:
                        kind, detail = "not_json", "200 but not JSON"
                    else:
                        if reason:
                            kind, detail = "invalid", reason
                elif status == 429:
                    kind = "rate_limited"
                    retry_after = resp.headers.get("retry-after", "")
                    detail = retry_after
                elif status == 500:
                    kind = "http_500"
                elif status == 502:
                    kind = "http_502"
                else:
                    kind, detail = f"http_{status}", text[:100]
            outcome = kind or "ok"
            log.append({"at": _stamp(), "outcome": outcome, "http": status,
                        "seconds": round(time.monotonic() - started, 3), "detail": detail})

            if kind is None:
                body = resp.json()
                return Outcome("ok", body.get("total"), text, "ok", log)
            if kind == "rate_limited":
                waits += 1
                if waits > MAX_RATE_LIMIT_WAITS:
                    return Outcome("failed", last_outcome="rate_limited too often", attempts=log)
                self.pacer.pause(int(detail) if detail.isdigit() else DEFAULT_RETRY_AFTER)
                continue
            if kind == "http_502":
                by_kind[kind] += 1
                if by_kind[kind] >= UNAVAILABLE_AFTER:
                    return Outcome("unavailable", last_outcome="http_502", attempts=log)
            elif kind.startswith("http_") and kind != "http_500":
                return Outcome("failed", last_outcome=f"{kind} {detail}".strip(), attempts=log)
            else:
                by_kind[kind] += 1
                if by_kind[kind] >= CAPS[kind]:
                    return Outcome("failed", last_outcome=f"{kind}: {detail}".strip(": "), attempts=log)
            failures += 1
            if failures >= MAX_FAILURES:
                return Outcome("failed", last_outcome=f"{kind}: {detail}".strip(": "), attempts=log)
            self.sleep(min(0.5 * 2 ** (failures - 1), 4.0))

    def close(self):
        self.http.close()
