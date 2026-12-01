"""Turn Zepto responses into rows, and refuse to guess."""
import re

# Result grid, plus the block of out-of-stock matches the app lists after it.
RESULT_WIDGETS = ("SEARCHED_PRODUCTS", "ORGANIC_OOS_SEARCH_WIDGET")
# Everything the app lists after this heading is a suggestion, not a search result.
RELATED_MARKERS = ("RELATED_PRODUCT_WIDGET", "SPACER_More to Explore")
RELATED_NOTE = "related products after 'More to Explore'"
PRIVATE_KEY = re.compile(r"session|device|user_?id|customer|token|query_?id|request_?id", re.I)


class BadResponse(Exception):
    """A response that arrived but cannot be trusted."""


def scrub(node):
    """Remove session and tracking identifiers before a response is saved."""
    if isinstance(node, dict):
        return {k: "<removed>" if PRIVATE_KEY.search(k) and v not in (None, "") else scrub(v)
                for k, v in node.items()}
    if isinstance(node, list):
        return [scrub(v) for v in node]
    return node


def _cards(node):
    if isinstance(node, dict):
        if isinstance(node.get("productResponse"), dict):
            yield node
            return
        for value in node.values():
            yield from _cards(value)
    elif isinstance(node, list):
        for value in node:
            yield from _cards(value)


def search_page(body, page):
    """Return (grid cards in screen order, names of other widgets holding products)."""
    if not isinstance(body, dict) or not isinstance(body.get("layout"), list):
        raise BadResponse("no layout in response")
    if body.get("currentPage") != page:
        raise BadResponse(f"asked for page {page}, got {body.get('currentPage')}")
    cards, others = [], []
    related, in_related = 0, False
    for widget in body["layout"]:
        name = str(widget.get("widgetName", ""))
        in_related = in_related or name.startswith(RELATED_MARKERS)
        found = list(_cards(widget))
        if in_related:
            related += len(found)
        elif not found:
            continue
        elif name.startswith(RESULT_WIDGETS):
            cards += found
        else:
            others.append(f"{widget.get('widgetName')} ({len(found)})")
    if in_related:
        others.append(f"{RELATED_NOTE} ({related})")
    if not cards and not related:
        # Seen in testing: HTTP 200 with a valid layout and no products.
        raise BadResponse(f"no products in the result grid (totalProductCount={body.get('totalProductCount')})")
    for card in cards:
        product = card["productResponse"]
        if not (product.get("product") or {}).get("name") or not product.get("storeId"):
            raise BadResponse("a product is missing its name or store id")
    return cards, others


def listing_id(card):
    """Identifies one listing (a product in one pack size)."""
    p = card["productResponse"]
    return (p.get("productVariant") or {}).get("id") or p.get("id") or p.get("objectId")


def _yes_no(flag, yes_when=True):
    if not isinstance(flag, bool):
        return "unknown"
    return "yes" if flag is yes_when else "no"


def _sponsored(product):
    # "no" means Zepto set no ad flag. No flagged ad has been seen yet, so it
    # does not prove the position was unpaid. A missing flag stays "unknown".
    return _yes_no((product.get("meta") or {}).get("is_fly_wheel_ad"))


def row(card, position, locality, keyword, crawled_at):
    p = card["productResponse"]
    info = p["product"]
    pack = (p.get("productVariant") or {}).get("formattedPacksize")
    name = info["name"].strip()
    paise = p.get("discountedSellingPrice")
    units = p.get("availableQuantity")
    return {
        "locality": locality,
        "keyword": keyword,
        "position": position,
        "product": f"{name} - {pack}" if pack else name,
        "brand": info.get("brand") or "",
        "sponsored": _sponsored(p),
        "price": f"{paise / 100:.2f}" if isinstance(paise, int) else "",
        "in_stock": _yes_no(p.get("outOfStock"), yes_when=False),
        "units_available": units if isinstance(units, int) else "",
        "store_id": p["storeId"],
        "crawled_at": crawled_at,
    }


def pick_suggestion(body, must_contain):
    """The first suggestion naming the locality in Bengaluru."""
    for item in body.get("predictions") or []:
        text = item.get("description", "").lower()
        if all(word in text for word in must_contain) and ("bengaluru" in text or "bangalore" in text):
            return item
    raise BadResponse(f"no Bengaluru suggestion containing {must_contain}")


def place_details(body):
    result = body.get("result") or {}
    location = (result.get("geometry") or {}).get("location") or {}
    if "lat" not in location or "lng" not in location:
        raise BadResponse("place details have no coordinates")
    if not (12.7 <= location["lat"] <= 13.3 and 77.3 <= location["lng"] <= 77.9):
        raise BadResponse(f"coordinates are outside Bengaluru: {location}")
    pincode = next((c.get("long_name") for c in result.get("address_components") or []
                    if "postal_code" in c.get("types", [])), None)
    return location["lat"], location["lng"], pincode, result.get("formatted_address", "")


def serving_store(body):
    info = body.get("storeServiceableResponse") or {}
    if info.get("serviceable") is not True or not info.get("storeId"):
        raise BadResponse("location is not serviceable or has no store id")
    secondary = [s for s in info.get("secondaryStoreIds") or [] if isinstance(s, str)]
    return info["storeId"], secondary
