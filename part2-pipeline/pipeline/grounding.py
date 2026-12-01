"""Check that every figure in an answer came from a tool result.

The model is told to copy numbers, never calculate them. This is the check that does not
rely on it obeying: any figure in the answer that is not in the tool results is reported.

What counts as "a figure" (the rule is deliberately simple and is not perfect):
  checked    a number with a % sign or the words pts / points / slots, any number with a
             decimal point, and any whole number of 100 or more (search volumes)
  ignored    dates, store and product ids (S04, P001), years, and small whole numbers with no
             unit ("7 days", "top 8", "positions 1-8"), because ordinary prose is full of them
A figure matches if it equals a tool-result number rounded to the same number of decimals.

Direction is checked separately, because comparing absolute values would let "up 4.5 points" pass
when the data says -4.5. For phrases like "down 4.5 points" or "rose 2 pts", if the tool results
hold a signed change of that size, at least one must have the sign the words claim.
"""
import re
from decimal import ROUND_HALF_UP, Decimal

MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
IGNORED = [
    r"\b\d{4}-\d{2}-\d{2}\b",                                              # 2026-11-14
    rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{MONTHS})[a-z]*\b(?:\s+\d{{4}})?",  # 14 Nov (2026)
    rf"\b(?:{MONTHS})[a-z]*\s+\d{{1,2}}(?:st|nd|rd|th)?\b",                  # Nov 14
    r"\bS\d{2}\b", r"\bP\d{3}\b",                                           # store and product ids
    r"\b20\d\d\b",                                                          # years
]
UP_WORDS = r"up|rose|risen|rise|rising|gained?|gaining|increased?|increasing|grew|grown|climbed|improved"
DOWN_WORDS = r"down|fell|fallen|fall|falling|dropped?|dropping|declined?|declining|lost|losing|decreased?|decreasing|slipped|worse"
DIRECTION = re.compile(rf"\b({UP_WORDS}|{DOWN_WORDS})\s+(?:by\s+)?([\d.]+)\s*(?:%|pts?\b|points?\b|pp\b|percentage points?)", re.I)
NUMBER = re.compile(r"(?<![\w.])([-+−]?\d[\d,]*(?:\.\d+)?)(\s?%|\s?(?:pts?|points?|pp|slots?)\b)?", re.I)


def _strip(text):
    for pattern in IGNORED:
        text = re.sub(pattern, " ", text, flags=re.I)
    return text


def numbers_in(text):
    """[(raw text, value, decimals, checked)] for the figures in a piece of prose."""
    found = []
    for match in NUMBER.finditer(_strip(text)):
        raw, unit = match.group(1), match.group(2)
        clean = raw.replace(",", "").replace("−", "-")
        try:
            value = float(clean)
        except ValueError:
            continue
        decimals = len(clean.split(".")[1]) if "." in clean else 0
        checked = bool(unit) or decimals > 0 or abs(value) >= 100
        found.append(((raw + (unit or "")).strip(), abs(value), decimals, checked))
    return found


def collect(result, into=None):
    """Every number in a tool result, including those inside its text (for example evidence strings)."""
    into = set() if into is None else into
    if isinstance(result, bool) or result is None:
        return into
    if isinstance(result, (int, float)):
        into.add(abs(float(result)))
    elif isinstance(result, str):
        for _, value, _, _ in numbers_in(result):
            into.add(value)
    elif isinstance(result, dict):
        for value in result.values():
            collect(value, into)
    elif isinstance(result, (list, tuple)):
        for value in result:
            collect(value, into)
    return into


def collect_changes(result, into=None):
    """Signed values from keys that mean "a change" (change_points, delta, *_points), for the direction check."""
    into = [] if into is None else into
    if isinstance(result, dict):
        for key, value in result.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool) and re.search(r"change|delta|points$", key):
                into.append(float(value))
            else:
                collect_changes(value, into)
    elif isinstance(result, (list, tuple)):
        for value in result:
            collect_changes(value, into)
    return into


def _half_up(value, places):
    return float(Decimal(repr(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def check(answer, tool_results):
    """{'checked': n, 'unverified': [raw figures not found in any tool result]}."""
    allowed = set()
    for result in tool_results:
        collect(result, allowed)
    checked, unverified = 0, []
    for raw, value, decimals, must_check in numbers_in(answer):
        if not must_check:
            continue
        checked += 1
        if not any(_half_up(a, decimals) == value or round(a, decimals) == value for a in allowed):
            unverified.append(raw)
    changes = []
    for result in tool_results:
        collect_changes(result, changes)
    for match in DIRECTION.finditer(_strip(answer)):
        word, number = match.group(1).lower(), match.group(2).rstrip(".")
        try:
            value = float(number)
        except ValueError:
            continue
        decimals = len(number.split(".")[1]) if "." in number else 0
        signed = [c for c in changes if _half_up(abs(c), decimals) == value or round(abs(c), decimals) == value]
        claims_up = re.fullmatch(UP_WORDS, word, re.I) is not None
        if signed and not any((c > 0) == claims_up for c in signed if c != 0):
            unverified.append(f"{match.group(0).strip()} (the data shows the opposite direction)")
    return {"checked": checked, "unverified": unverified}
