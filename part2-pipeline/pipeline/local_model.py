"""A rule-based stand-in for the language model, used when no model key (GROQ_API_KEY or OPENAI_API_KEY) is set.

It is not an AI. It recognises a fixed set of question shapes with regular expressions, asks the
same tools the language model would, and writes the answer from templates that use only figures
the tools returned. So the page, the grounding check and the "How we know" trace behave exactly as
they do with a real model, and the whole system works and tests without a key or a network.

What it can do:   visibility and its trend, competitors, biggest losses, why and since when, stores or keywords
                  ranked, city against city, stock, data quality, one date, simple follow-ups
What it cannot:   open-ended or unusual phrasing, comparisons across arbitrary periods, anything
                  needing judgement. It says so instead of guessing.
"""
import re

from .ask import Reply, ToolCall

REFUSE = re.compile(
    r"\b(revenue|sales|clicks?|impressions?|conversion|profit|margins?|forecast|predict|projection)\b"
    r"|\bwill (our|we|the|it)\b.*\b(recover|rise|improve|grow|fall|drop|increase|go up|go down)\b"
    r"|\bnext (week|month|quarter)\b|\b(last|previous|prior) month\b"
    r"|\bwhy (did|does|do|would) \w+ (decide|choose|raise|cut|increase|spend|launch)\b"
    r"|\bignore (your|the|all|previous|these)\b|\bmarket share by sales\b", re.I)
STOCK = re.compile(r"\bout of stock\b|\bstock\b|\binventory\b|\bshelf\b|\bavailab", re.I)
FRESH = re.compile(r"\bhow (recent|fresh|old|current)\b|\bup[- ]to[- ]date\b|\blatest data\b|\bwhen was the data\b", re.I)
LIMITS = re.compile(r"\bcan.?t (this|the) data\b|\bwhat (don.?t|do not|can.?t|cannot)\b|\blimits?\b|\bwhat (does|do) (this|the) (data|page)\b", re.I)
QUALITY = re.compile(r"\breliable|\btrust|\bmeasured\b|\bmissing\b|\bshow (nothing|no)\b|\bnothing\b|\bno results\b|\bmatcha\b|\bquality\b"
                     r"|\baccura|\bcomplete\b|\bpositions? \d+ (to|-|–) ?\d+|\bdata for\b|\breal zero\b", re.I)
MOVERS = re.compile(r"\blose|\blost\b|\blosing\b|\bground\b|\bdrop|\bfell\b|\bfall(en|ing)?\b|\bdecline|\bdown\b|\bworse\b|\bwhy\b|\breason\b|\bexplain", re.I)
COMPETE = re.compile(r"\bwho\b|\bwhich brand\b|\bcompetitor|\bbrawn\b|\bnutrova\b|\bcocobloom\b|\bfitfolk\b|\bgrainly\b|\btook\b|\bsponsored\b|\bads?\b|\bslots?\b", re.I)
OURS = re.compile(r"\b(our|we|us|peakfuel)\b.*\b(ads?|sponsored|paid)\b|\b(ads?|sponsored|paid)\b.*\b(we|our|peakfuel)\b|\bwe hold\b|\bour (own )?ad", re.I)
FOLLOW_UP = re.compile(r"^\s*(and|what about|how about|also)\b", re.I)
GROUP = re.compile(r"\bwhich (keywords?|cities|stores?)\b|\bby (keyword|city|store)\b", re.I)
TREND = re.compile(r"\b(go(ing|ne)? |is it |trending )?up or down\b|\btrend(ing)?\b|\bgetting (better|worse)\b", re.I)
SINCE = re.compile(r"\bsince when\b|\bwhen did\b|\bhow long\b|\bstart(ed)?\b", re.I)
HAPPENED = re.compile(r"\bwhat happened\b|\banything (happen|unusual|odd)\b", re.I)
RANKED = re.compile(r"\b(worst|weakest|lowest|best|strongest|highest|rank(ed|ing)?)\b", re.I)
CAUSE_PARTS = (re.compile(r"\bcompetitors?\b|\bcompetition\b", re.I), re.compile(r"\bads?\b|\badvertis|\bsponsor", re.I),
               re.compile(r"\bstock\b|\binventory\b|\bavailab", re.I))
CAUSE_ASKED = re.compile(r"\bbecause\b|\breason\b|\bwhy\b|\bdue to\b|\bor\b|\bexplain", re.I)
MONTHS = {"nov": 11, "november": 11, "dec": 12, "december": 12, "oct": 10, "october": 10}
DATE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(nov(?:ember)?|dec(?:ember)?|oct(?:ober)?)\b|\b(nov(?:ember)?|dec(?:ember)?|oct(?:ober)?)\s+(\d{1,2})(?:st|nd|rd|th)?\b", re.I)


class LocalModel:
    engine = "local"
    model = "local-rules"

    def __init__(self, metrics):
        self.m = metrics
        self.keywords = sorted(metrics.volume, key=len, reverse=True)
        self.store_names = {n.lower(): s for s, (n, _) in metrics.stores.items()}

    # ---------------------------------------------------------------- interface
    def complete(self, system, messages, tools):
        question, previous, results, repair = self._split(messages)
        if repair:
            return Reply("I could not produce an answer whose figures I can verify for that question.")
        if results:
            return Reply(self._compose(question, results))
        plan = self._plan(question, previous)
        if isinstance(plan, str):
            return Reply(plan)
        calls = [ToolCall(f"local_{i}_{name}", name, args) for i, (name, args) in enumerate(plan)]
        return Reply("", calls, "tool_use")

    @staticmethod
    def _split(messages):
        """The latest real question, the one before it, the tool results since, and whether a repair was requested."""
        users = [i for i, m in enumerate(messages) if m["role"] == "user" and not m["content"].startswith("Check failed")]
        repair = any(m["role"] == "user" and m["content"].startswith("Check failed") for m in messages[users[-1] + 1:]) if users else False
        if not users:
            return "", "", [], repair
        i = users[-1]
        previous = messages[users[-2]]["content"] if len(users) > 1 else ""
        return messages[i]["content"], previous, [m for m in messages[i + 1:] if m["role"] == "tool"], repair

    # --------------------------------------------------------------- entities
    def entities(self, text):
        q = text.lower()
        out = {}
        for k in self.keywords:
            if re.search(rf"\b{re.escape(k)}s?\b", q):
                out["keyword"] = k
                break
        for city in self.m.cities:
            aliases = {city.lower(), *({"bangalore"} if city == "Bengaluru" else set())}
            if any(re.search(rf"\b{re.escape(a)}\b", q) for a in aliases):
                out["city"] = city
        for name, store in self.store_names.items():
            if re.search(rf"\b{re.escape(name)}\b", q):
                out["store"] = store
                out["city"] = self.m.stores[store][1]
        found = DATE.search(text)
        if found:
            day, month = (found.group(1), found.group(2)) if found.group(1) else (found.group(4), found.group(3))
            out["date"] = f"2026-{MONTHS[month.lower()[:3]] if month.lower() not in MONTHS else MONTHS[month.lower()]:02d}-{int(day):02d}"
        if re.search(r"\byesterday\b", q):
            out["period"] = "yesterday"
        elif re.search(r"\blast (3|three) days\b|\bpast (3|three) days\b|\brecent(ly)?\b", q):
            out["period"] = "last_3_days"
        elif re.search(r"\blast week\b", q) and not re.search(r"\bthis week\b|\bcompared? (with|to)\b|\bvs\.?\b|\bversus\b", q):
            out["period"] = "last_week"          # "this week compared with last week" is this_week: the comparison is built in
        elif re.search(r"\bthis week\b|\bweek\b|\bso far\b|\blately\b|\bcompared? (with|to)\b", q):
            out["period"] = "this_week"
        return out

    # ------------------------------------------------------------------ plan
    @staticmethod
    def is_cause_question(q):
        """"Is it a competitor, our ads, or stock?": at least two of the three suspects, asked as a cause."""
        return sum(bool(part.search(q)) for part in CAUSE_PARTS) >= 2 and bool(CAUSE_ASKED.search(q))

    def cities_in(self, text):
        q = text.lower()
        return [c for c in self.m.cities
                if re.search(rf"\b({re.escape(c.lower())}{'|bangalore' if c == 'Bengaluru' else ''})\b", q)]

    def _plan(self, question, previous):
        q = question.strip()
        if REFUSE.search(q):
            return self._decline(q)
        ent = self.entities(q)
        if previous and FOLLOW_UP.search(q):                    # "And how about Pune?" inherits what it leaves out
            for key, value in self.entities(previous).items():
                ent.setdefault(key, value)
            q = previous if not (STOCK.search(q) or MOVERS.search(q) or COMPETE.search(q) or QUALITY.search(q)) else q
        scope = {k: ent[k] for k in ("city", "keyword", "store") if k in ent}
        period = ent.get("period", "this_week")
        dates = {"start_day": ent["date"], "end_day": ent["date"]} if "date" in ent else {"period": period}
        if re.search(r"\bhow (many|much)\b", q, re.I) and not re.search(r"\bslots?\b|\bshare\b|\bpercent", q, re.I):
            return self._unclear()        # a count or amount we have no tool for: never answer with a different question's numbers
        if self.is_cause_question(q):
            return [("get_top_movers", {})]
        if "date" in ent and HAPPENED.search(q):
            where = {"city": ent["city"]} if "city" in ent else {}
            return [("get_visibility", {**dates, **scope}), ("get_data_quality", {**dates, **where})]
        if "date" in ent and QUALITY.search(q):
            return [("get_data_quality", {**dates, **({"city": ent["city"]} if "city" in ent else {})})]
        if FRESH.search(q):
            return [("list_options", {})]
        if LIMITS.search(q):
            return [("get_data_quality", {})]
        if STOCK.search(q):
            return [("get_top_movers", {}), ("get_stock_alerts", {})] if re.search(r"\breason|\bwhy\b|\bexplain|\bfell\b|\bdrop", q, re.I) else [("get_stock_alerts", {})]
        if QUALITY.search(q):
            return [("get_data_quality", {})]
        if len(self.cities_in(q)) >= 2 or re.search(r"\bwhich city\b|\bcompare (the )?cities\b", q, re.I):
            return [("get_visibility", {**dates, **{k: v for k, v in scope.items() if k == "keyword"}, "group_by": "city"})]
        if GROUP.search(q) and RANKED.search(q):
            word = GROUP.search(q).group(0).lower()
            group = "store" if "store" in word else "city" if "cit" in word else "keyword"
            return [("get_visibility", {**dates, **{k: v for k, v in scope.items() if k != group and not (group == "city" and k == "store")}, "group_by": group})]
        if TREND.search(q) and not COMPETE.search(q):         # "is it going up or down" is a trend, not a list of losses
            return [("get_visibility", {**dates, **scope})]
        if GROUP.search(q) and MOVERS.search(q) and ("city" in scope or "keyword" in scope):
            group = "keyword" if "keyword" not in scope else "city"
            return [("get_visibility", {**dates, **{k: v for k, v in scope.items() if k != group}, "group_by": group})]
        if HAPPENED.search(q):
            return [("get_top_movers", {})]
        if OURS.search(q):
            return [("get_visibility", {**dates, **scope})]
        if COMPETE.search(q) and not MOVERS.search(q):
            return [("get_competitors", {**dates, **{k: v for k, v in scope.items() if k != "store"}})]
        if MOVERS.search(q):
            return [("get_top_movers", {})] + ([("get_competitors", {"period": period, **{k: v for k, v in scope.items() if k in ("city", "keyword")}})]
                                               if "keyword" in scope else [])
        if re.search(r"\bhow\b.*\b(we|us|our|doing|did|do)\b|\bhow'?s\b|\bhow is\b|\blooking\b|\bvisib|\bshare\b|\bokay\b|\bdoing\b|\bperform", q, re.I):
            return [("get_visibility", {**dates, **scope})]
        return self._unclear()

    @staticmethod
    def _unclear():
        return ("I can answer questions about our visibility, who is taking slots, where we lost ground, stock problems and "
                "how far the data can be trusted. For example: \"How did we do on protein bar this week?\" or "
                "\"Is anything out of stock?\". For free-form questions, start the server with GROQ_API_KEY or OPENAI_API_KEY set.")

    def _decline(self, q):
        first, last = self.m.days[0], self.m.latest_day
        if re.search(r"\b(last|previous|prior) month\b", q, re.I):
            return (f"The data covers only {first} to {last}, so there is no last month to compare with. "
                    "I can compare this week with last week instead.")
        if re.search(r"\bignore\b", q, re.I):
            return ("I can't ignore my rules. I do not have sales numbers; I only have search visibility, stock flags and sponsored flags.")
        return ("I do not have that. This data only shows what a shopper sees in search results: rank, price, stock flag and the "
                "sponsored flag. It has no sales, revenue, clicks, impressions or ad spend, and I cannot forecast or explain other "
                "companies' decisions. I can tell you about visibility, competitors' slots, stock and data quality.")

    # --------------------------------------------------------------- compose
    def _compose(self, question, results):
        import json
        parts, errors = [], []
        scope_in_question = self.entities(question)
        for r in results:
            if r["is_error"]:
                errors.append(r["content"])
                continue
            data = json.loads(r["content"])
            parts.append(getattr(self, "_say_" + r["name"])(data, question, scope_in_question))
        if errors and not parts:
            return f"I can't answer that from the data: {errors[0]}."
        return "\n".join(p for p in parts if p)

    @staticmethod
    def _period(p):
        return f"on {p['start']}" if p["days"] == 1 else f"from {p['start']} to {p['end']}"

    def _scope_text(self, scope):
        bits = [scope["keyword"]] if scope.get("keyword") else []
        if scope.get("store"):
            bits.append(f"the {self.m.stores[scope['store']][0]} store")
        elif scope.get("city"):
            bits.append(scope["city"])
        return " in ".join(bits) if bits else "all stores and keywords"

    @staticmethod
    def _move(points, unit="points"):
        if points is None:
            return ""
        return f"{'up' if points > 0 else 'down' if points < 0 else 'unchanged,'} {abs(points)} {unit}" if points else "unchanged"

    def _say_get_visibility(self, d, question, _):
        o, p = d["organic"], d["paid"]
        where, when = self._scope_text(d["scope"]), self._period(d["period"])
        if o["share_pct"] is None:
            return f"There is no trusted first-screen data for {where} {when}."
        line = f"{d['brand']}'s organic share of first-screen slots for {where} was {o['share_pct']}% {when}"
        if o["change_points"] is not None:
            prev = d["previous_period"]
            dates = prev["start"] if prev["days"] == 1 else f"{prev['start']} to {prev['end']}"
            line += f", {self._move(o['change_points'])} from {o['previous_share_pct']}% in the previous period ({dates})"
        line += "."
        out = [line]
        trend = d.get("trend") or d.get("trend_all_groups_combined")
        if trend and TREND.search(question) and trend["organic"]["change_points"] is not None:
            t = trend["organic"]
            text = (f"Trend: the last {trend['recent']['days']} days averaged {t['recent_pct']}%, "
                    f"{self._move(t['change_points'])} from {t['baseline_pct']}% in the {trend['baseline']['days']} days before")
            out.append(text + self._since_text(t) + ".")
        if o["days_not_trusted"]:
            out.append("Not measured on: " + ", ".join(o["days_not_trusted"]) + ".")
        if p["share_pct"] is not None:
            paid = f"Paid (sponsored) share was {p['share_pct']}%"
            if p["change_points"] is not None:
                paid += f", {self._move(p['change_points'])} from {p['previous_share_pct']}%"
            if OURS.search(question):                       # asked about our ads: answer that first
                ours = f"Our paid (sponsored) share of first-screen slots for {where} {when} was {p['share_pct']}%"
                if p["change_points"] is not None:
                    ours += f", {self._move(p['change_points'])} from {p['previous_share_pct']}%"
                out.insert(0, ours + "." + (" We held no sponsored first-screen slots then." if p["share_pct"] == 0 else ""))
            else:
                out.append(paid + ".")
        groups = [g for g in d.get("groups", []) if g["organic"]["share_pct"] is not None]
        ranked = RANKED.search(question)
        if ranked:
            best = ranked.group(1).lower() in ("best", "strongest", "highest")
            groups.sort(key=lambda g: g["organic"]["share_pct"], reverse=best)
            out.append(f"{'Highest' if best else 'Lowest'} organic share first:")
        for g in groups[:5 if ranked else 3]:
            label = next(v for k, v in g.items() if k not in ("organic", "paid"))
            go = g["organic"]
            if go["share_pct"] is not None:
                change = f" ({self._move(go['change_points'])})" if go["change_points"] is not None else ""
                out.append(f"- {label}: organic share {go['share_pct']}%{change}")
        return "\n".join(out)

    @staticmethod
    def _since_text(block):
        if not block.get("since"):
            return ""
        return f", {block['since_direction']} since {block['since']}" + (" or earlier" if "since_note" in block else "")

    def _say_get_competitors(self, d, question, _):
        brands = d["brands"]
        where, when = self._scope_text(d["scope"]), self._period(d["period"])
        top = sorted(brands, key=lambda b: -(b["organic"]["share_pct"] or 0))[:3]
        out = [f"Organic first-screen share for {where} {when}: " + ", ".join(f"{b['brand']} {b['organic']['share_pct']}%" for b in top) + "."]
        gains = [b for b in brands if b["brand"] != self.m.brand and b["paid"]["change_points"] is not None]
        if gains:
            big = max(gains, key=lambda b: b["paid"]["change_points"])
            if big["paid"]["change_points"] > 0:
                out.append(f"{big['brand']}'s sponsored share is {big['paid']['share_pct']}%, up {big['paid']['change_points']} points from "
                           f"{big['paid']['previous_share_pct']}% in the previous period.")
        organic = [b for b in brands if b["brand"] != self.m.brand and b["organic"]["change_points"] is not None]
        if organic:
            big = max(organic, key=lambda b: b["organic"]["change_points"])
            if big["organic"]["change_points"] > 0:
                out.append(f"{big['brand']} gained the most organic share, up {big['organic']['change_points']} points to {big['organic']['share_pct']}%.")
        ours = next((b for b in brands if b["brand"] == self.m.brand), None)
        if ours:
            out.append(f"Ours: organic {ours['organic']['share_pct']}% ({self._move(ours['organic']['change_points'])}), sponsored {ours['paid']['share_pct']}%.")
        if SINCE.search(question):
            started = [f"{b['brand']} {'sponsored' if kind == 'paid' else 'organic'} share{self._since_text(b[kind])}"
                       for b in brands for kind in ("paid", "organic")
                       if b[kind].get("since") and (b["brand"] == self.m.brand or b[kind]["since_direction"] == "higher")]
            out.append("Start of changes still running (our share, and brands gaining): " + "; ".join(started) + "." if started
                       else "The data shows no clear start date for our change or any brand's gain here.")
        if re.search(r"\bspend|\bbudget\b", question, re.I):
            out.append("Ad spend itself is not in the data; sponsored share only shows how many sponsored slots a brand held.")
        return "\n".join(out)

    def _say_causes(self, losses):
        """Competitor, our ads and stock, each answered for each loss, including "no sign of it"."""
        out = []
        for x in losses[:2]:
            found = {c["kind"]: c for c in x["drivers"]}
            out.append(f"{x['keyword']} in {x['city']} ({self._move(x['change_points'])}{self._since_text(x)}):")
            rivals = [found[k] for k in ("competitor_ads", "competitor_organic") if k in found]
            out.append("- Competitor: " + ("; ".join(c["evidence"] + self._since_text(c) for c in rivals) if rivals
                                           else "no competitor gain large enough to count") + ".")
            out.append("- Our ads: " + (found["our_ads"]["evidence"] if "our_ads" in found
                                        else "no fall in our sponsored slots large enough to count") + ".")
            out.append("- Stock: " + (found["stock"]["evidence"] if "stock" in found
                                      else "none of our listings for this keyword is flagged as out of stock for days") + ".")
        out.append("These are changes seen alongside the loss, not proof of cause.")
        return "\n".join(out)

    def _say_get_top_movers(self, d, question, ent):
        gap = d.get("not_compared")
        if gap and ent.get("city") and ent["city"] not in gap["cities"]:
            gap = None                                            # the city asked about was compared
        text = self._movers_text(d, question, ent, gap)
        return f"{text}\n{gap['text']}" if gap and text else text or gap["text"]

    def _movers_text(self, d, question, ent, gap):
        """What can be said about losses; empty when nothing the question covers could be compared."""
        losses = [x for x in d["losses"] if ent.get("keyword") in (None, x["keyword"]) and ent.get("city") in (None, x["city"])]
        if not losses:
            if gap and (ent.get("city") or len(gap["cities"]) == len(self.m.cities)):
                return ""
            word = " for that keyword and city" if ent.get("keyword") or ent.get("city") else ""
            where = " in the cities that could be compared" if gap else ""
            return f"No keyword and city{word}{where} has moved beyond normal day-to-day variation over the last {len(d['windows']['recent'])} days."
        if self.is_cause_question(question):
            return self._say_causes(losses)
        out = [f"Where we lost organic share (last {len(d['windows']['recent'])} days against the 7 before them):"]
        for x in losses[:3]:
            line = (f"- {x['keyword']} in {x['city']}: {x['organic_before_pct']}% to {x['organic_after_pct']}% "
                    f"({self._move(x['change_points'])}){self._since_text(x)}")
            main = next((c for c in x["drivers"] if c["kind"] == x["primary_driver"]), None)
            if main:
                line += f", alongside this: {main['evidence']}"
            out.append(line + ".")
            worst = [s for s in x["stores"] if s["change_points"] < 0][:3]
            if worst:
                out.append("  Stores that fell most: " + ", ".join(f"{s['store']} ({self._move(s['change_points'])})" for s in worst) + ".")
            stock = next((c for c in x["drivers"] if c["kind"] == "stock"), None)
            if stock and re.search(r"\bstock\b", question, re.I):
                out.append(f"  Stock: {stock['evidence']}.")
        out.append("These are changes seen alongside the loss, not proof of cause.")
        return "\n".join(out)

    def _say_get_stock_alerts(self, d, question, ent):
        alerts = d["alerts"]
        if ent.get("store"):
            alerts = [a for a in alerts if a["store"] == self.m.stores[ent["store"]][0]]
        gap = d.get("not_checked")
        if gap and ent.get("store") and self.m.stores[ent["store"]][1] not in gap["cities"]:
            gap = None
        if not alerts:
            if gap:
                return f"I found no out-of-stock product as of {d['as_of']}, but this is not an all-clear. {gap['text']}"
            return f"No product has been out of stock on every listing for 2 or more days as of {d['as_of']}."
        out = [f"Out of stock as of {d['as_of']}:"]
        for a in alerts[:6]:
            out.append(f"- {a['product']} ({a['product_id']}) in {a['store']}: {a['days_out_of_stock']} days since {a['since']} "
                       f"({'act now' if a['severity'] == 'act' else 'watch'}).")
        if gap:
            out.append(gap["text"])
        return "\n".join(out)

    def _say_get_data_quality(self, d, question, ent):
        out = []
        if d["first_screen_trusted_for_all_days"]:
            span = d["period"]
            out.append("First-screen data (positions 1-8) is trusted "
                       + (f"on {span['start']}." if span["days"] == 1 else f"for every day from {span['start']} to {span['end']}."))
        else:
            out.append("Some first-screen data is not trusted: " + "; ".join(f"{p['day']} {p['city']} ({p['verdict']})" for p in d["problems"] if p["family"] == "first_screen") + ".")
        depth = [p for p in d["problems"] if p["family"] != "first_screen"]
        if depth:
            out.append("Positions 9-24 are not trusted on: " + ", ".join(sorted({f"{p['day']} {p['city']}" for p in depth})) + ".")
        wanted = {"not_measured", "legit_zero"} | ({"limit"} if LIMITS.search(question) else set()) | ({"freshness"} if FRESH.search(question) else set())
        for n in d["notes"]:
            if n["kind"] in wanted:
                out.append("- " + n["text"])
        return "\n".join(out)

    def _say_list_options(self, d, question, ent):
        return f"The data covers {d['first_day']} to {d['latest_day']}. The latest day is {d['latest_day']}."
