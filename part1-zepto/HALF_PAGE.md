# Part 1: Amul on Zepto, 1 December 2026

30/30 searches (first 2 result pages), 1,453 rows, all brands. Amul: 78 rows, best position 1 on "dark chocolate" and 2 on "ice cream" in all localities.

**How.** From Chrome DevTools (logged out): address suggestions → coordinates → serving store (`get_page`) → search API. Python (`httpx`, no Playwright/Selenium) replays these with captured headers and cookies, changing search, location and store values only. It creates no signatures or firewall tokens of its own and solves no challenges, which is why a person must capture a session in the browser, and again when Zepto challenges it. It pauses 3 s, saves each page, resumes, and retries 429s and 5xx errors (tested offline; none seen live).

**What I ran into**
- **AWS WAF challenges, three times.** The crawler stopped; I did not bypass them and recaptured by hand. Two hit old address captures (once through my code's silent fallback, now fixed); one came 8–9 minutes after capture, cause unknown. **This cannot yet run unattended**; daily use needs an approved feed or Zepto's permission.
- Some responses are HTTP 200 with no products; these are never saved.
- Out-of-stock items sit in a separate block (first missed). I removed 57 repeats across pages and 6 "More to Explore" suggestions.
- Koramangala's store changed within an hour, so each row records `store_id`.

**Checks.** Each page needs the right page number, products, names and a serving store. Row counts reconcile with saved pages; positions have no gaps; 11 offline tests pass. An early replay matched a screenshot's first 18 products and prices (an earlier store). Later, in desktop Chrome (Koramangala), the first 53 "ice cream" names matched. But "chips" and "cold coffee" differed from position 7, "energy drink" from 2, and "protein bar" from 1. **Unexplained:** the check was later, its store unconfirmed, and my crawl identified as a mobile browser.

**Couldn't get or prove**
- **`sponsored = no`: I saw no sponsored or ad label on Zepto's website, and Zepto's ad flag was false on every row.** With no sponsored result to test against, I could not confirm that my code would detect one.
- `units_available` (`availableQuantity`) may not equal shelf stock. `price` is the selling price, not MRP or Pass price.
- Nothing below page 2.
- No pincode was returned for Koramangala or Yelahanka. Whitefield (560066) uses one point, its Convention Centre on ITPL Main Road.
- Data spans 22:53–23:13 IST.
