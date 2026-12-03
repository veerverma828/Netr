# Part 1: Amul on Zepto, 1 December 2026

30/30 searches (first 2 result pages), 1,453 rows, all brands. Amul: 78 rows, best at 1 on "dark chocolate" and 2 on "ice cream" in all localities.

**How.** Chrome DevTools (logged out): address → coordinates → store → search API. Python (`httpx`, no browser automation) replays captured headers and cookies, changing only search, location and store. It creates no signatures or firewall tokens and solves no challenges, so a person must capture each session. It pauses 3 s, saves pages, resumes, and retries 429s and 5xx (tested offline; none seen live).

**What I ran into**
- **Three AWS WAF challenges.** The crawler stopped; I bypassed nothing and recaptured by hand. Two hit old address captures (one via my code's silent fallback, now fixed); one came 8–9 minutes after capture, cause unknown. **It cannot yet run unattended**: that needs Zepto's permission or an approved feed.
- Some HTTP 200 responses have no products; never saved.
- Out-of-stock items sit in a separate block (first missed). I removed 57 cross-page repeats and 6 "More to Explore" suggestions.
- Koramangala's store changed within an hour, so rows record `store_id`.

**Checks.** Each page needs the right page number, products, names and store. Row counts reconcile, positions have no gaps, 11 offline tests pass. An early replay matched a screenshot's first 18 products and prices (earlier store). Later, in desktop Chrome (Koramangala), the first 53 "ice cream" names matched; "chips" and "cold coffee" differed from position 7, "energy drink" from 2, "protein bar" from 1. **Unexplained:** that check was later, its store unconfirmed, and my crawl identified as mobile.

**Couldn't get or prove**
- **`sponsored = no`:** no ad label on the website and the ad flag false on every row, so detection is untested on a real ad.
- `units_available` may not be shelf stock; `price` is selling price, not MRP or Pass price.
- Nothing below page 2.
- No pincode for Koramangala or Yelahanka; Whitefield (560066) uses one point, the Convention Centre on ITPL Main Road.
- Data spans 22:53–23:13 IST.
