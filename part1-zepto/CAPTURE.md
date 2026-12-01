# Capture a Zepto session for the crawler

**Files in `captures/` can hold live cookies and tokens.** Never paste them into a chat,
commit them or include them in the submission zip.

The crawler reads one file, `captures/session.curl.txt`. It must contain four requests:
address suggestions, address details, store lookup and product search. If any is
missing, the crawler says which and sends nothing.

1. Open a **new Incognito window** (`Ctrl+Shift+N`), press `F12` and open **Network**.
2. Tick **Preserve log**, select **Fetch/XHR** and leave the **Filter** box empty.
3. Open the Zepto website, wait for it to load, then **clear** the Network list.
4. Open the location selector and **type** `Koramangala 5th Block`. Typing creates the
   suggestion request, so don't use a saved address or "current location". Click a
   search suggestion, confirm it and wait 5 seconds. **Don't clear the list again.**
5. Click the search bar, type `protein bar`, click the suggestion or press Enter, and
   wait for the products.
6. Right-click any request and choose **Copy → Copy all listed as cURL (bash)**.
7. Paste into Notepad and save as `captures\session.curl.txt`, replacing the old one.
   Set **Save as type** to **All files**.

Then run the crawler straight away. It skips pages it has already saved:

```powershell
python crawl.py
```

To resume a run started on an earlier date, add `--run` with that date.

If your own browser shows a CAPTCHA, solve it yourself or wait. The crawler never
solves challenges; it stops when Zepto sends one.
