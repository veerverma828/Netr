"""Every number the page (and later the ask-box) shows, in one place.

Reads only the v_* views and the `trust` table, so the S07 merge and the trust
verdicts are always applied. A day whose first-screen data is not trusted gives
None, never 0.

Definitions
  first screen      positions 1-8
  share             Peakfuel slots / first-screen slots, averaged over store x keyword
                    pairs and weighted by the keyword's monthly searches
  organic / paid    split by the sponsored flag, never combined
  recent / baseline the last 3 days, and 7 days before them, leaving out the one day between
                    so a change that starts there does not blur the baseline
  going up or down  recent average minus baseline average, in points of share
  since             the first day of the unbroken run, ending on the latest day, in which the daily value
                    is past halfway from the baseline average to the recent average. Days that were not
                    measured do not end the run; if they sit just before it, the date is marked not exact
"""
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import date, timedelta

BRAND = "Peakfuel"
FIRST_SCREEN = 8
RECENT_DAYS, BASELINE_DAYS, BUFFER_DAYS = 3, 7, 1
MIN_RECENT, MIN_BASELINE = 2, 4          # trusted days needed in each window
AD_SLOT_GAIN = 0.4                        # extra sponsored slots per store-day that counts as an ad push
ORGANIC_SLOT_GAIN = 0.3                   # a competitor's extra organic slots per store-day ...
ORGANIC_SHARE_OF_LOSS = 0.4               # ... and at least this fraction of the slots we lost, to count as a driver
STORE_GAP_POINTS = 3.0                    # stores with stock trouble falling this much more than the rest
STOCK_WATCH_DAYS, STOCK_ACT_DAYS = 2, 3


def _day(text):
    return date.fromisoformat(text)


def _mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


class Metrics:
    def __init__(self, db_path, brand=BRAND):
        self.brand = brand
        db = sqlite3.connect(str(db_path))
        try:
            self._load(db)
        finally:
            db.close()

    # ---------------------------------------------------------------- loading
    def _load(self, db):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='trust'").fetchone():
            raise RuntimeError("no verdicts yet: run build.py and check.py first")
        self.volume = dict(db.execute("SELECT keyword, monthly_searches FROM keywords"))
        self.stores = {s: (n, c) for s, n, c in db.execute("SELECT store_id, name, city FROM v_stores")}
        self.cities = sorted({c for _, c in self.stores.values()})
        self.verdict = {(d, c): v for d, c, v in db.execute("SELECT day, city, verdict FROM trust WHERE family='first_screen'")}
        self.depth_verdict = {(d, c): v for d, c, v in db.execute("SELECT day, city, verdict FROM trust WHERE family='depth'")}
        self.days = sorted({d for d, in db.execute("SELECT DISTINCT day FROM v_serp_coverage")})
        self.products = {p: t for p, t in db.execute("SELECT product_id, title FROM products")}
        self.notes = db.execute("SELECT day, city, kind, text FROM measurement_notes").fetchall()
        self.reasons = {(d, c): json.loads(r) for d, c, r in db.execute(
            "SELECT day, city, reasons FROM trust WHERE family='first_screen'")}
        self.built_at = (db.execute("SELECT value FROM build_info WHERE key='built_at'").fetchone() or ["?"])[0].strip('"')
        # every listing of our brand at any position: stock is a product fact, not a first-screen one
        self.brand_listings = defaultdict(lambda: defaultdict(list))
        self.listing_keywords = defaultdict(set)
        for store, keyword, day, product, position, in_stock in db.execute(
                "SELECT store_id, keyword, day, product_id, position, in_stock FROM v_serp_items WHERE brand = ?", (self.brand,)):
            self.brand_listings[(store, product)][day].append((in_stock, position))
            self.listing_keywords[(store, product)].add(keyword)
        # first-screen facts per (store, keyword, day)
        self.stat = {}
        rows = defaultdict(list)
        for store, keyword, day, position, product, brand, sponsored, in_stock in db.execute(
                "SELECT store_id, keyword, day, position, product_id, brand, sponsored, in_stock "
                "FROM v_serp_items WHERE position <= ?", (FIRST_SCREEN,)):
            rows[(store, keyword, day)].append((position, product, brand, sponsored, in_stock))
        for key, items in rows.items():
            organic, paid = Counter(), Counter()
            for _, _, brand, sponsored, _ in items:
                (paid if sponsored else organic)[brand] += 1
            self.stat[key] = {"slots": len(items), "organic": organic, "paid": paid, "items": items}

    # -------------------------------------------------------------- basics
    @property
    def latest_day(self):
        return self.days[-1]

    def stores_in(self, city=None):
        return [s for s, (_, c) in self.stores.items() if city in (None, c)]

    def cities_of(self, city=None):
        return [city] if city else self.cities

    def trusted(self, day, city=None):
        """First-screen data for this day (and city, or every city) can be used."""
        return all(self.verdict.get((day, c)) in ("trusted", "caveat") for c in self.cities_of(city))

    def window_days(self):
        last = _day(self.latest_day)
        recent = [(last - timedelta(days=i)).isoformat() for i in range(RECENT_DAYS - 1, -1, -1)]
        gap = RECENT_DAYS + BUFFER_DAYS
        baseline = [(last - timedelta(days=i)).isoformat() for i in range(gap + BASELINE_DAYS - 1, gap - 1, -1)]
        return [d for d in recent if d in self.days], [d for d in baseline if d in self.days]

    # -------------------------------------------------------------- shares
    def share(self, day, kind, city=None, keyword=None, store=None, brand=None):
        """A brand's share of first-screen slots (ours by default); None when not trusted or nothing was measured."""
        brand = brand or self.brand
        stores = [store] if store else self.stores_in(city)
        if not self.trusted(day, city if not store else self.stores[store][1]):
            return None
        keywords = [keyword] if keyword else list(self.volume)
        num = den = 0.0
        for s in stores:
            for k in keywords:
                st = self.stat.get((s, k, day))
                if st and st["slots"]:
                    num += self.volume[k] * st[kind][brand] / st["slots"]
                    den += self.volume[k]
        return num / den if den else None

    def days_between(self, start, end):
        """Data days from start to end inclusive."""
        return [d for d in self.days if start <= d <= end]

    def period(self, kind, days, city=None, keyword=None, store=None, brand=None):
        """Average of daily shares over some days, plus which days could not be used and why."""
        values, untrusted, empty = [], [], 0
        for day in days:
            where = self.stores[store][1] if store else city
            if not self.trusted(day, where):
                untrusted.append(day)
                continue
            value = self.share(day, kind, city, keyword=keyword, store=store, brand=brand)
            if value is None:
                empty += 1
            else:
                values.append(value)
        return {"value": _mean(values), "days_used": len(values), "days_not_trusted": untrusted,
                "days_without_results": empty}

    def brands(self):
        return sorted({b for st in self.stat.values() for b in list(st["organic"]) + list(st["paid"])})

    def series(self, kind, city=None, **kw):
        return [{"day": d, "value": self.share(d, kind, city, **kw),
                 "trusted": self.trusted(d, city)} for d in self.days]

    def _windows(self, series):
        recent, baseline = self.window_days()
        by_day = {p["day"]: p["value"] for p in series}
        r = [by_day[d] for d in recent if by_day.get(d) is not None]
        b = [by_day[d] for d in baseline if by_day.get(d) is not None]
        return (r, b) if len(r) >= MIN_RECENT and len(b) >= MIN_BASELINE else (None, None)

    def change(self, series):
        """(recent mean, baseline mean, difference) over the comparison windows."""
        r, b = self._windows(series)
        return (None, None, None) if r is None else (_mean(r), _mean(b), _mean(r) - _mean(b))

    def noise(self, series):
        """Standard error of the difference, from the day-to-day spread inside each window."""
        r, b = self._windows(series)
        if r is None:
            return None
        var = lambda v: sum((x - _mean(v)) ** 2 for x in v) / (len(v) - 1)
        return (var(r) / len(r) + var(b) / len(b)) ** 0.5

    def since(self, series):
        """When a real change started: {"day", "exact", "direction"}, or None if there is no change beyond noise
        or the latest measured day is no longer on the new side."""
        after, before, delta = self.change(series)
        se = self.noise(series)
        if delta is None or not delta or se is None or abs(delta) <= 2 * se:
            return None
        halfway, sign = (after + before) / 2, 1 if delta > 0 else -1
        start, unknown_before = None, False
        for point in reversed(series):
            if point["value"] is None:
                unknown_before = start is not None
            elif (point["value"] - halfway) * sign > 0:
                start, unknown_before = point["day"], False
            else:
                break
        else:
            unknown_before = True          # the run reaches the first day of data: it may be older
        return None if start is None else {"day": start, "exact": not unknown_before, "direction": "higher" if sign > 0 else "lower"}

    # ------------------------------------------------------------- movers
    def mover_rows(self):
        """Per (city, keyword): organic share before/after and its cost to the overall share."""
        total_weight = sum(self.volume[k] for _ in self.stores for k in self.volume)
        rows = []
        for city in self.cities:
            for keyword in self.volume:
                s = self.series("organic", city, keyword=keyword)
                after, before, delta = self.change(s)
                if delta is None:
                    continue
                weight = len(self.stores_in(city)) * self.volume[keyword] / total_weight
                se = self.noise(s)
                rows.append({"city": city, "keyword": keyword, "volume": self.volume[keyword],
                             "before": before, "after": after, "delta": delta, "contribution": delta * weight,
                             "noise": se, "significant": se is not None and abs(delta) > 2 * se, "since": self.since(s)})
        return sorted(rows, key=lambda r: r["contribution"])

    def store_deltas(self, city, keyword):
        out = []
        for store in self.stores_in(city):
            after, before, delta = self.change(self.series("organic", keyword=keyword, store=store))
            if delta is not None:
                out.append({"store_id": store, "store": self.stores[store][0], "delta": delta})
        return sorted(out, key=lambda r: r["delta"])

    # ---------------------------------------------------------------- gaps
    # "Nothing moved" and "nothing is out of stock" may only be said where it was possible to look.
    def comparison_gap(self):
        """Cities where "did it move?" cannot be answered, or None when every city could be compared."""
        recent, baseline = self.window_days()
        cities, days = [], set()
        for city in self.cities:
            if (sum(self.trusted(d, city) for d in recent) < MIN_RECENT
                    or sum(self.trusted(d, city) for d in baseline) < MIN_BASELINE):
                cities.append(city)
                days.update(d for d in recent + baseline if not self.trusted(d, city))
        if not cities:
            return None
        why = (f"first-screen data was not trusted on {', '.join(sorted(days))}" if days
               else "the data does not cover enough days")
        return {"cities": cities, "text":
                f"Whether we lost ground in {' and '.join(cities)} cannot be said: {why}. A comparison needs "
                f"{MIN_RECENT} of the last {RECENT_DAYS} days and {MIN_BASELINE} of the {BASELINE_DAYS} days before."}

    def stock_gap(self):
        """Cities where the latest days do not allow a full stock check, or None."""
        last = _day(self.latest_day)
        needed = [(last - timedelta(days=i)).isoformat() for i in range(STOCK_WATCH_DAYS - 1, -1, -1)]
        cities, texts = [], []
        for city in self.cities:
            first = [d for d in needed if not self.trusted(d, city)]
            depth = [d for d in needed if self.depth_verdict.get((d, city)) == "not_trusted"]
            if first:
                texts.append(f"Stock was not fully checked in {city}: data for {', '.join(first)} was not trusted.")
            elif depth:
                texts.append(f"In {city}, positions 9-24 were not measured well enough on {', '.join(depth)}, "
                             "so stock below the first screen was not checked.")
            else:
                continue
            cities.append(city)
        if not cities:
            return None
        return {"cities": cities, "text": " ".join(texts) + " A product may be out of stock without being listed here."}

    # --------------------------------------------------------- brand slots
    def slots_per_store_day(self, city, keyword, kind, days):
        """{brand: average first-screen slots per store-day} over the trusted days given."""
        totals, n = Counter(), 0
        for day in days:
            if not self.trusted(day, city):
                continue
            for store in self.stores_in(city):
                st = self.stat.get((store, keyword, day))
                if st:
                    n += 1
                    totals.update(st[kind])
        return {b: c / n for b, c in totals.items()} if n else {}

    def causes(self, city, keyword):
        """Evidence for competitor ads, competitor organic gains, our ads and our stock.

        This shows what changed alongside the loss; it does not prove what caused it.
        """
        recent, baseline = self.window_days()
        out = []
        started = lambda kind, brand: self.since(self.series(kind, city, keyword=keyword, brand=brand))
        sp_r, sp_b = (self.slots_per_store_day(city, keyword, "paid", w) for w in (recent, baseline))
        org_r, org_b = (self.slots_per_store_day(city, keyword, "organic", w) for w in (recent, baseline))
        gains = {b: sp_r.get(b, 0) - sp_b.get(b, 0) for b in set(sp_r) | set(sp_b) if b != self.brand}
        if gains:
            brand, gain = max(gains.items(), key=lambda kv: kv[1])
            if gain >= AD_SLOT_GAIN:
                out.append({"kind": "competitor_ads", "strength": gain, "brand": brand, "since": started("paid", brand),
                            "evidence": f"{brand} sponsored slots on the first screen rose from "
                                        f"{sp_b.get(brand, 0):.1f} to {sp_r.get(brand, 0):.1f} per store per day"})
        own = sp_r.get(self.brand, 0) - sp_b.get(self.brand, 0)
        if own <= -AD_SLOT_GAIN:
            out.append({"kind": "our_ads", "strength": -own, "since": started("paid", self.brand),
                        "evidence": f"our sponsored slots fell from {sp_b.get(self.brand, 0):.1f} to {sp_r.get(self.brand, 0):.1f}"})
        gains = {b: org_r.get(b, 0) - org_b.get(b, 0) for b in set(org_r) | set(org_b) if b != self.brand}
        if gains:
            brand, gain = max(gains.items(), key=lambda kv: kv[1])
            lost = org_b.get(self.brand, 0) - org_r.get(self.brand, 0)
            if gain >= ORGANIC_SLOT_GAIN and gain >= ORGANIC_SHARE_OF_LOSS * lost:
                out.append({"kind": "competitor_organic", "strength": gain, "brand": brand, "since": started("organic", brand),
                            "evidence": f"{brand} organic first-screen slots rose from {org_b.get(brand, 0):.2f} to "
                                        f"{org_r.get(brand, 0):.2f} per store per day"})
        stock = self.stock_for(city, keyword)
        if stock:
            out.append(stock)
        out.sort(key=lambda c: (c["kind"] != "competitor_ads", c["kind"] != "stock", -c["strength"]))
        return out

    def stock_for(self, city, keyword):
        """Stores where one of our listings for this keyword has been out of stock for days, and whether they fell more."""
        alerts = [a for a in self.stock_alerts() if a["city"] == city and keyword in a["keywords"]]
        if not alerts:
            return None
        hit = {a["store_id"] for a in alerts}
        deltas = {r["store_id"]: r["delta"] for r in self.store_deltas(city, keyword)}
        hit_d = _mean([deltas[s] for s in hit if s in deltas])
        rest_d = _mean([d for s, d in deltas.items() if s not in hit])
        names = ", ".join(sorted({a["store"] for a in alerts}))
        longest = max(a["days"] for a in alerts)
        material, strength, extra = False, 0.0, ""
        if hit_d is not None and rest_d is not None:
            gap = (rest_d - hit_d) * 100          # how much further the affected stores fell, in points
            material = gap >= STORE_GAP_POINTS
            strength = max(gap, 0) / 100 if material else 0.0
            extra = (f"; share fell {abs(hit_d) * 100:.1f} pts there against {abs(rest_d) * 100:.1f} pts in the other stores"
                     + ("" if material else f", so stock does not explain this loss"))
        return {"kind": "stock", "strength": strength, "material": material, "evidence":
                f"{len(alerts)} of our listings have been out of stock for up to {longest} days in {names}{extra}"}

    # ------------------------------------------------------------- stock
    def stock_alerts(self):
        """Our products listed out of stock on consecutive days up to the latest day.

        A product counts as out of stock on a day only if every listing of it was. A day with no
        trusted data, or where the product was not listed, ends the run (we do not guess).
        """
        alerts, last = [], _day(self.latest_day)
        for (store, product), by_day in self.brand_listings.items():
            name, city = self.stores[store]
            days = 0
            while True:
                day = (last - timedelta(days=days)).isoformat()
                flags = by_day.get(day)
                if not flags or any(stock for stock, _ in flags) or self.depth_verdict.get((day, city)) == "not_trusted" \
                        and any(pos > FIRST_SCREEN for _, pos in flags):
                    break
                days += 1
            if days >= STOCK_WATCH_DAYS:
                best = min(pos for _, pos in by_day[self.latest_day])
                alerts.append({"store_id": store, "store": name, "city": city, "product_id": product,
                               "product": self.products.get(product, product), "days": days,
                               "since": (last - timedelta(days=days - 1)).isoformat(), "best_position": best,
                               "severity": "act" if days >= STOCK_ACT_DAYS else "watch",
                               "keywords": sorted(self.listing_keywords[(store, product)])})
        return sorted(alerts, key=lambda a: (-a["days"], a["store"], a["product_id"]))

    # --------------------------------------------------------------- page
    def page(self):
        recent, baseline = self.window_days()
        visibility = {}
        for label, city in (("All stores", None), *[(c, c) for c in self.cities]):
            entry = {}
            for kind in ("organic", "paid"):
                s = self.series(kind, city)
                after, before, delta = self.change(s)
                latest = s[-1]["value"]
                entry[kind] = {"latest": latest, "recent": after, "baseline": before,
                               "delta_points": None if delta is None else delta * 100, "series": s}
            visibility[label] = entry
        movers = self.mover_rows()
        losers = []
        for row in [r for r in movers if r["contribution"] < 0 and r["significant"]][:4]:
            causes = self.causes(row["city"], row["keyword"])
            main = next((c for c in causes if c["kind"] != "stock" or c.get("material")), None)
            losers.append({**row, "causes": causes, "primary": main["kind"] if main else "unclear",
                           "stores": self.store_deltas(row["city"], row["keyword"])})
        gainers = [r for r in movers[::-1] if r["contribution"] > 0 and r["significant"]][:2]
        alerts = self.stock_alerts()
        return {
            "brand": self.brand, "latest_day": self.latest_day, "recent_days": recent, "baseline_days": baseline,
            "built_at": self.built_at, "visibility": visibility, "losers": losers, "gainers": gainers,
            "stock": alerts, "not_compared": self.comparison_gap(), "stock_gap": self.stock_gap(), "trust": self.trust_summary(recent + baseline), "headline": self.headline(visibility, losers),
            "notes": [{"day": d, "city": c, "kind": k, "text": t} for d, c, k, t in self.notes]}

    def trust_summary(self, days):
        statuses = [self.verdict.get((d, c)) for d in days for c in self.cities]
        gaps = [(d, c) for d in self.days for c in self.cities if self.verdict.get((d, c)) == "not_trusted"]
        depth = [(d, c) for d in self.days for c in self.cities if self.depth_verdict.get((d, c)) == "not_trusted"]
        status = ("not_trusted" if "not_trusted" in statuses else "caveat" if "caveat" in statuses else "trusted")
        return {"status": status,
                "first_screen_gaps": [f"{d} {c}" for d, c in gaps],
                "not_used_depth_gaps": [f"{d} {c}" for d, c in depth],
                "text": ("First-screen data (positions 1-8) is complete for every day shown."
                         if not gaps else f"First-screen data is missing for {len(gaps)} day-city pairs; those show as gaps.")
                + (" Positions 9-24 were not measured for some days; nothing on this page uses them." if depth else "")}

    def headline(self, visibility, losers):
        org = visibility["All stores"]["organic"]
        if org["latest"] is None:
            return f"{self.latest_day}: first-screen data for yesterday was not trusted, so no visibility number is shown."
        day = _day(self.latest_day)
        text = f"{self.brand}'s organic first-screen share was {org['latest'] * 100:.1f}% on {day.day} {day:%b}"
        if org["delta_points"] is not None:
            direction = "down" if org["delta_points"] < 0 else "up"
            text += f", {direction} {abs(org['delta_points']):.1f} pts over the last {RECENT_DAYS} days against the {BASELINE_DAYS} before"
        text += "."
        if losers:
            top = losers[0]
            cause = next((c for c in top["causes"] if c["kind"] != "stock" or c.get("material")), None)
            began = ""
            if top["since"]:
                first = _day(top["since"]["day"])
                began = f", lower since {first.day} {first:%b}" + ("" if top["since"]["exact"] else " or earlier")
            text += (f" Biggest loss: {top['keyword']} in {top['city']} ({top['delta'] * 100:+.1f} pts{began})"
                     + (f", where {cause['evidence']}." if cause else ", with no clear driver in the data."))
        return text
