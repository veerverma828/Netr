"""Decide whether one /v1/search response can be believed.

A response that fails here is retried, never stored as "no results".
The API notes say `total` is always present on a valid response, and the mock
sometimes answers 200 with an empty list and no `total`.
"""
PAGE_SIZE = 8


def check_search(body, store, keyword, day, page):
    """Return None if the response is valid, else a short reason."""
    if not isinstance(body, dict):
        return "body is not an object"
    total = body.get("total")
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        return "missing or invalid total"
    for field, expected in (("store_id", store), ("keyword", keyword), ("day", day), ("page", page)):
        if body.get(field) != expected:
            return f"{field} is {body.get(field)!r}, asked for {expected!r}"
    results = body.get("results")
    if not isinstance(results, list):
        return "results is not a list"
    first = PAGE_SIZE * (page - 1)
    expected_count = max(0, min(PAGE_SIZE, total - first))
    if len(results) != expected_count:
        return f"{len(results)} results, expected {expected_count} for total {total}"
    if [r.get("position") for r in results] != list(range(first + 1, first + expected_count + 1)):
        return "positions are not consecutive from the expected start"
    if body.get("has_next") != (page * PAGE_SIZE < total):
        return "has_next disagrees with total"
    for r in results:
        if not isinstance(r.get("product_id"), str) or not isinstance(r.get("brand"), str):
            return "result without product_id or brand"
        price, mrp = r.get("price"), r.get("mrp")
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (price, mrp)):
            return "non-numeric price"
        if price <= 0 or price > mrp:
            return "price outside 0 < price <= mrp"
        if not isinstance(r.get("in_stock"), bool) or not isinstance(r.get("sponsored"), bool):
            return "in_stock or sponsored is not a boolean"
    return None


def pages_needed(total, max_pages=3):
    """Pages to fetch for a search, given page 1's total."""
    return min(max_pages, max(1, -(-total // PAGE_SIZE)))
