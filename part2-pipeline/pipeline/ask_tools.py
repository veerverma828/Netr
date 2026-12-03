"""The only things the ask-box model can do: call these typed functions.

Each one reads the same `Metrics` the page uses, so the page and the chat cannot disagree.
There is no free-form SQL and no arithmetic left to the model: changes, shares and
comparisons come back already computed, in percent and percentage points, rounded once.

A tool never invents a number. A day the checks do not trust comes back as a gap, not a zero.
"""
from datetime import date, timedelta

from .metrics import FIRST_SCREEN, Metrics

PERIODS = {
    "yesterday": "the latest day in the data",
    "last_3_days": "the latest 3 days",
    "this_week": "the latest 7 days",
    "last_week": "the 7 days before this_week",
    "all_data": "every day in the data",
}


class ToolError(Exception):
    """A request the tool cannot answer. The message goes back to the model so it can recover."""


def _pct(value, places=1):
    return None if value is None else round(value * 100, places)


def _points(after, before):
    return None if after is None or before is None else round((after - before) * 100, 1)


def _since(found):
    """The start date of a change, in the words a tool result should carry."""
    if not found:
        return {"since": None}
    out = {"since": found["day"], "since_direction": found["direction"]}
    if not found["exact"]:
        out["since_note"] = "days just before were not measured, so it may have started earlier"
    return out


class Tools:
    def __init__(self, metrics: Metrics):
        self.m = metrics
        self.keywords = list(metrics.volume)
        self.cities = list(metrics.cities)
        self.store_ids = list(metrics.stores)

    # ------------------------------------------------------------- periods
    def resolve(self, period=None, start_day=None, end_day=None):
        """Turn a named period or explicit dates into a list of data days, or raise ToolError."""
        days = self.m.days
        if period and (start_day or end_day):
            raise ToolError("give either `period` or `start_day` and `end_day`, not both")
        if period:
            if period not in PERIODS:
                raise ToolError(f"unknown period {period!r}; use one of {sorted(PERIODS)}")
            if period == "all_data":
                chosen = list(days)
            else:
                n = {"yesterday": 1, "last_3_days": 3, "this_week": 7, "last_week": 7}[period]
                end = len(days) - (7 if period == "last_week" else 0)
                chosen = days[max(0, end - n):end]
        elif start_day and end_day:
            if start_day > end_day:
                raise ToolError("start_day is after end_day")
            if start_day < days[0] or end_day > days[-1]:
                raise ToolError(f"the data covers {days[0]} to {days[-1]}; {start_day}..{end_day} is outside it")
            chosen = self.m.days_between(start_day, end_day)
        else:
            raise ToolError("give a `period` or both `start_day` and `end_day`")
        if not chosen:
            raise ToolError("that period has no days in the data")
        return chosen

    def previous(self, chosen):
        """The equally long stretch of days right before `chosen`, or None if the data does not reach back."""
        index = self.m.days.index(chosen[0])
        before = self.m.days[max(0, index - len(chosen)):index]
        return before if len(before) == len(chosen) else None

    def _scope(self, city=None, keyword=None, store=None):
        if city is not None and city not in self.cities:
            raise ToolError(f"unknown city {city!r}; use one of {self.cities}")
        if keyword is not None and keyword not in self.keywords:
            raise ToolError(f"unknown keyword {keyword!r}; use one of {self.keywords}")
        if store is not None and store not in self.store_ids:
            raise ToolError(f"unknown store {store!r}; use one of {self.store_ids} (S07 is merged into S03)")
        if store and city and self.m.stores[store][1] != city:
            raise ToolError(f"store {store} is in {self.m.stores[store][1]}, not {city}")
        return {"city": city, "keyword": keyword, "store": store}

    @staticmethod
    def _span(days):
        return {"start": days[0], "end": days[-1], "days": len(days)}

    # ---------------------------------------------------------------- tools
    def list_options(self):
        m = self.m
        return {"brand": m.brand, "first_day": m.days[0], "latest_day": m.latest_day,
                "periods": PERIODS, "cities": self.cities,
                "stores": [{"store_id": s, "name": n, "city": c} for s, (n, c) in m.stores.items()],
                "keywords": [{"keyword": k, "monthly_searches": v} for k, v in sorted(m.volume.items(), key=lambda kv: -kv[1])],
                "brands": m.brands(),
                "definitions": {"first_screen": f"positions 1-{FIRST_SCREEN}", "share": "our slots divided by first-screen slots, averaged over stores and weighted by each keyword's monthly searches",
                                "organic": "earned slots (not sponsored)", "paid": "sponsored slots"}}

    def get_visibility(self, period=None, start_day=None, end_day=None, city=None, keyword=None, store=None, group_by=None):
        scope = self._scope(city, keyword, store)
        days = self.resolve(period, start_day, end_day)
        before = self.previous(days)
        if group_by not in (None, "city", "keyword", "store"):
            raise ToolError("group_by must be one of city, keyword, store")

        def block(**override):
            kw = {**scope, **override}
            out = {}
            for kind in ("organic", "paid"):
                now = self.m.period(kind, days, **kw)
                then = self.m.period(kind, before, **kw) if before else None
                out[kind] = {"share_pct": _pct(now["value"]),
                             "previous_share_pct": _pct(then["value"]) if then else None,
                             "change_points": _points(now["value"], then["value"]) if then else None,
                             "days_used": now["days_used"], "days_not_trusted": now["days_not_trusted"]}
            return out

        result = {"brand": self.m.brand, "scope": scope, "period": self._span(days),
                  "previous_period": self._span(before) if before else None, **block()}
        if days[-1] == self.m.latest_day:
            # With groups, the key says whose trend this is, so it is not read as one group's.
            result["trend_all_groups_combined" if group_by else "trend"] = self._trend(scope)
        if group_by:
            options = {"city": self.cities, "keyword": self.keywords, "store": self.store_ids}[group_by]
            if scope[group_by]:
                raise ToolError(f"cannot group by {group_by} when {group_by} is already fixed")
            groups = []
            for value in options:
                try:
                    self._scope(**{**scope, group_by: value})
                except ToolError:
                    continue
                g = block(**{group_by: value})
                label = self.m.stores[value][0] if group_by == "store" else value
                groups.append({group_by: label, "organic": g["organic"], "paid": g["paid"]})
            groups.sort(key=lambda g: (g["organic"]["change_points"] is None, g["organic"]["change_points"] or 0))
            result["groups"] = groups
        return result

    def _trend(self, scope):
        """The same up-or-down comparison the page makes (last 3 days against the 7 before), for this scope."""
        recent, baseline = self.m.window_days()
        out = {"recent": self._span(recent), "baseline": self._span(baseline)} if recent and baseline else None
        if out is None:
            return None
        for kind in ("organic", "paid"):
            series = self.m.series(kind, scope["city"], keyword=scope["keyword"], store=scope.get("store"))
            after, before, delta = self.m.change(series)
            out[kind] = {"recent_pct": _pct(after), "baseline_pct": _pct(before), "change_points": _pct(delta),
                         **_since(self.m.since(series))}
        return out

    def get_competitors(self, period=None, start_day=None, end_day=None, city=None, keyword=None):
        scope = self._scope(city, keyword)
        days = self.resolve(period, start_day, end_day)
        before = self.previous(days)
        rows = []
        for brand in self.m.brands():
            row = {"brand": brand}
            for kind in ("organic", "paid"):
                now = self.m.period(kind, days, brand=brand, city=scope["city"], keyword=scope["keyword"])["value"]
                then = (self.m.period(kind, before, brand=brand, city=scope["city"], keyword=scope["keyword"])["value"]
                        if before else None)
                row[kind] = {"share_pct": _pct(now), "previous_share_pct": _pct(then), "change_points": _points(now, then)}
                if days[-1] == self.m.latest_day:
                    series = self.m.series(kind, scope["city"], keyword=scope["keyword"], brand=brand)
                    row[kind].update(_since(self.m.since(series)))
            rows.append(row)
        rows.sort(key=lambda r: -(r["organic"]["share_pct"] or 0) - (r["paid"]["share_pct"] or 0))
        return {"scope": scope, "period": self._span(days), "previous_period": self._span(before) if before else None,
                "brands": rows,
                "note": "share_pct is each brand's share of first-screen slots; sponsored slots exist only at fixed positions"}

    def get_top_movers(self):
        page = self.m.page()
        recent, baseline = page["recent_days"], page["baseline_days"]

        def row(r):
            return {"keyword": r["keyword"], "city": r["city"], "monthly_searches": r["volume"],
                    "organic_before_pct": _pct(r["before"]), "organic_after_pct": _pct(r["after"]),
                    "change_points": _pct(r["delta"]), "cost_to_overall_share_points": _pct(r["contribution"], 2),
                    **_since(r["since"])}
        losers = []
        for r in page["losers"]:
            entry = row(r)
            entry["primary_driver"] = r["primary"]
            entry["drivers"] = [{"kind": c["kind"], "evidence": c["evidence"], "material": c.get("material", True),
                                 **(_since(c["since"]) if "since" in c else {})} for c in r["causes"]]
            entry["stores"] = [{"store": s["store"], "change_points": _pct(s["delta"])} for s in r["stores"]]
            losers.append(entry)
        gap = self.m.comparison_gap()
        return {**({"not_compared": gap} if gap else {}),
                "windows": {"recent": recent, "baseline": baseline,
                            "rule": "recent days against the 7 days before them, leaving out the day between; a move is listed only if it exceeds twice its normal day-to-day noise"},
                "losses": losers, "gains": [row(g) for g in page["gainers"]],
                "note": "drivers show what changed alongside a loss; they are evidence, not proof of cause"}

    def get_stock_alerts(self):
        alerts = self.m.stock_alerts()
        gap = self.m.stock_gap()
        return {**({"not_checked": gap} if gap else {}), "as_of": self.m.latest_day,
                "products_affected": len({a["product_id"] for a in alerts}),
                "product_store_cases": len(alerts), "alerts": [
            {"product_id": a["product_id"], "product": a["product"], "store": a["store"], "city": a["city"],
             "days_out_of_stock": a["days"], "since": a["since"], "severity": a["severity"],
             "best_position_on_latest_day": a["best_position"], "keywords": a["keywords"]} for a in alerts],
            "rule": "each alert is one product in one store; out of stock means every listing of that product in that store was; 2 days is watch, 3 or more is act"}

    def get_data_quality(self, period=None, start_day=None, end_day=None, city=None):
        self._scope(city)
        days = self.resolve(period, start_day, end_day) if (period or start_day) else self.m.days
        wanted = set(days)
        problems = []
        for (day, c), verdict in sorted(self.m.verdict.items()):
            if day in wanted and city in (None, c) and verdict != "trusted":
                problems.append({"day": day, "city": c, "family": "first_screen", "verdict": verdict, "reasons": self.m.reasons.get((day, c), [])})
        for (day, c), verdict in sorted(self.m.depth_verdict.items()):
            if day in wanted and city in (None, c) and verdict != "trusted":
                problems.append({"day": day, "city": c, "family": "depth_positions_9_to_24", "verdict": verdict})
        return {"period": self._span(days),
                "first_screen_trusted_for_all_days": not any(p["family"] == "first_screen" for p in problems),
                "problems": problems,
                "notes": [{"kind": kind, "text": text} for day, c, kind, text in self.m.notes
                          if (day is None or day in wanted) and (city is None or c in (None, city))]}

    # ------------------------------------------------------------- plumbing
    def run(self, name, arguments):
        fn = {"list_options": self.list_options, "get_visibility": self.get_visibility,
              "get_competitors": self.get_competitors, "get_top_movers": self.get_top_movers,
              "get_stock_alerts": self.get_stock_alerts, "get_data_quality": self.get_data_quality}.get(name)
        if fn is None:
            raise ToolError(f"unknown tool {name!r}")
        try:
            return fn(**(arguments or {}))
        except TypeError as err:
            raise ToolError(f"bad arguments for {name}: {err}") from err

    def specs(self):
        """Tool definitions for the model. Enums come from the data, so the model cannot name a store or keyword that does not exist."""
        period = {"type": "string", "enum": sorted(PERIODS), "description": "named period, resolved by the tool: " + "; ".join(f"{k} = {v}" for k, v in PERIODS.items())}
        dates = {"start_day": {"type": "string", "description": "YYYY-MM-DD, use with end_day instead of period"},
                 "end_day": {"type": "string", "description": "YYYY-MM-DD"}}
        city = {"type": "string", "enum": self.cities}
        keyword = {"type": "string", "enum": self.keywords}

        def optional(spec):
            # Every parameter is optional, and some models send null for "not used"; the service rejects the
            # whole call unless the schema allows it. The tools treat null as left out.
            out = {**spec, "type": [spec["type"], "null"]}
            if "enum" in spec:
                out["enum"] = [*spec["enum"], None]
            return out

        def tool(name, description, properties=None):
            return {"name": name, "description": description,
                    "input_schema": {"type": "object", "properties": {k: optional(v) for k, v in (properties or {}).items()},
                                     "additionalProperties": False}}
        return [
            tool("list_options", "Dates covered, cities, stores, keywords with monthly searches, brands, and metric definitions. Call this to check names or dates."),
            tool("get_visibility", "Our share of first-screen slots (positions 1-8), organic and paid separately, for a period, with the previous equal-length period and the change in points. "
                 "Optionally narrow to a city, keyword or store, or break down with group_by. When the period ends on the latest day, `trend` gives the page's own up-or-down comparison and, for a real change, the `since` date. "
                 "With group_by it is named `trend_all_groups_combined` and describes the whole selection, never one group; for one group's trend, call again narrowed to it.",
                 {"period": period, **dates, "city": city, "keyword": keyword,
                  "store": {"type": "string", "enum": self.store_ids}, "group_by": {"type": "string", "enum": ["city", "keyword", "store"]}}),
            tool("get_competitors", "Every brand's organic and paid first-screen share for a period, with the previous period and change in points. `since` is the day a real, still-continuing change began, or null.",
                 {"period": period, **dates, "city": city, "keyword": keyword}),
            tool("get_top_movers", "The keyword and city combinations where our organic share moved most beyond normal variation, with what changed alongside (competitor ads, competitor organic gains, our ads, our stock) and per-store changes."),
            tool("get_stock_alerts", "Our products that have been out of stock on every listing for consecutive days up to the latest day."),
            tool("get_data_quality", "Which days or cities are not fully trusted or not measured, and plain-English notes on what the data cannot show.",
                 {"period": period, **dates, "city": city}),
        ]
