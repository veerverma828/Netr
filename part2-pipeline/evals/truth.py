"""Expected figures, computed with plain SQL and nothing from the app.

This file imports no metrics, tools or checks from `pipeline`. It re-implements the definitions
written in the README, straight from the `v_*` views. If the app and this file ever disagree,
one of them is wrong, and the evaluation says which questions are affected.

Definitions (same as the page): first screen = positions 1-8; share = our slots / first-screen
slots, per store x keyword, weighted by the keyword's monthly searches; a period's value is the
average of its daily shares; the previous period is the equally long stretch just before it.
"""
import sqlite3


class Truth:
    def __init__(self, db_path, brand="Peakfuel"):
        self.db = sqlite3.connect(str(db_path))
        self.brand = brand
        self.volume = dict(self.db.execute("SELECT keyword, monthly_searches FROM keywords"))
        self.days = [d for (d,) in self.db.execute("SELECT DISTINCT day FROM v_serp_coverage ORDER BY 1")]
        self.untrusted = {(d, c) for d, c, v in self.db.execute(
            "SELECT day, city, verdict FROM trust WHERE family='first_screen'") if v == "not_trusted"}

    def close(self):
        self.db.close()

    # ------------------------------------------------------------- periods
    def periods(self):
        d = self.days
        return {"yesterday": d[-1:], "last_3_days": d[-3:], "this_week": d[-7:], "last_week": d[-14:-7], "all_data": d}

    def previous(self, days):
        i = self.days.index(days[0])
        return self.days[i - len(days):i] if i >= len(days) else None

    # -------------------------------------------------------------- shares
    def day_share(self, day, kind, city=None, keyword=None, store=None, brand=None):
        """kind: 'organic' or 'paid'. Returns a fraction, or None if nothing was on the first screen."""
        sponsored = {"organic": 0, "paid": 1}[kind]
        sql = ("SELECT keyword, COUNT(*), SUM(brand = ? AND sponsored = ?) FROM v_serp_items "
               "WHERE position <= 8 AND day = ?")
        args = [brand or self.brand, sponsored, day]
        for column, value in (("city", city), ("keyword", keyword), ("store_id", store)):
            if value is not None:
                sql += f" AND {column} = ?"
                args.append(value)
        num = den = 0.0
        for k, slots, ours in self.db.execute(sql + " GROUP BY store_id, keyword", args):
            num += self.volume[k] * ours / slots
            den += self.volume[k]
        return num / den if den else None

    def period_share(self, kind, days, **scope):
        values = [self.day_share(d, kind, **scope) for d in days]
        if any(v is None for v in values):
            raise ValueError(f"a day in {days[0]}..{days[-1]} has no first-screen data for {scope}")
        return sum(values) / len(values) * 100

    def compare(self, kind, days, **scope):
        """(share, previous share, change in points), rounded once like the tools do."""
        now = self.period_share(kind, days, **scope)
        before_days = self.previous(days)
        if before_days is None:
            return round(now, 1), None, None
        then = self.period_share(kind, before_days, **scope)
        return round(now, 1), round(then, 1), round(now - then, 1)

    def brands(self):
        return [b for (b,) in self.db.execute("SELECT DISTINCT brand FROM v_serp_items ORDER BY 1")]

    # --------------------------------------------------------------- stock
    def stock_run(self, store, product):
        """Consecutive days up to the latest day on which every listing of the product was out of stock."""
        run = 0
        for day in reversed(self.days):
            row = self.db.execute("SELECT MIN(in_stock), COUNT(*) FROM v_serp_items WHERE store_id=? AND product_id=? AND day=?",
                                  (store, product, day)).fetchone()
            if not row[1] or row[0] != 0:
                break
            run += 1
        return run

    def store_id(self, name):
        return self.db.execute("SELECT store_id FROM v_stores WHERE name = ?", (name,)).fetchone()[0]

    # --------------------------------------------------------------- facts
    def latest_day(self):
        return self.days[-1]

    def first_day(self):
        return self.days[0]
