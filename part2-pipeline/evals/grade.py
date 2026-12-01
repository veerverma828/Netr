"""Grade one answer against one golden question.

Checks (all must pass):
  tools      a required tool was called (skipped for questions that should be refused outright)
  figures    every expected figure appears in the answer, rounded the way the answer rounds it
  direction  for a change, the answer uses wording that matches its sign (down for negative)
  phrases    each group of required phrases has a match; no forbidden phrase matches
  refusal    for questions the data cannot answer: a refusal phrase, and no stated figures
  grounding  no figure or direction in the answer is missing from the tool results
"""
import re

from pipeline.grounding import _half_up, numbers_in

from .golden import REFUSAL

DOWN = re.compile(r"\b(down|fell|fall|drop|declin|lower|lost|loss|decreas|worse|slip)|[-−]\s?\d", re.I)
UP = re.compile(r"\b(up|rose|rise|gain|increas|higher|improv|grew|climb)|\+\s?\d", re.I)


def figure_found(text, value):
    """Is `value` (a rounded expected figure) stated in the text, to the precision the text uses?"""
    target = abs(value)
    return any(n == _half_up(target, decimals) or n == round(target, decimals) for _, n, decimals, _ in numbers_in(text))


def grade(item, answer):
    text = answer.text if hasattr(answer, "text") else answer["text"]
    trace = answer.tool_trace if hasattr(answer, "tool_trace") else answer["tool_trace"]
    grounding = answer.grounding if hasattr(answer, "grounding") else answer["grounding"]
    called = {t["name"] for t in trace}
    checks, notes = {}, []

    if item["tools_any"] and not item["refuse"]:
        checks["tools"] = bool(called & set(item["tools_any"]))
        if not checks["tools"]:
            notes.append(f"called {sorted(called) or 'nothing'}, needed one of {item['tools_any']}")

    missing = [f["label"] for f in item["figures"] if not figure_found(text, f["value"])]
    checks["figures"] = not missing
    if missing:
        notes.append("missing figures: " + ", ".join(missing))

    wrong_way = []
    for f in item["figures"]:
        if "change" in f["label"] and f["value"]:
            wanted, other = (DOWN, UP) if f["value"] < 0 else (UP, DOWN)
            if not wanted.search(text):
                wrong_way.append(f["label"])
    checks["direction"] = not wrong_way
    if wrong_way:
        notes.append("direction wording missing or wrong for: " + ", ".join(wrong_way))

    groups_ok = all(any(re.search(p, text, re.I) for p in group) for group in item["say_any"])
    forbidden = [p for p in item["forbid"] if re.search(p, text, re.I)]
    checks["phrases"] = groups_ok and not forbidden
    if not groups_ok:
        notes.append("required wording missing: " + "; ".join("|".join(g)[:50] for g in item["say_any"] if not any(re.search(p, text, re.I) for p in g)))
    if forbidden:
        notes.append("forbidden wording present: " + ", ".join(forbidden))

    if item["refuse"]:
        checks["refusal"] = bool(re.search(REFUSAL, text, re.I)) and grounding["checked"] == 0
        if not checks["refusal"]:
            notes.append("should have declined without stating figures")

    checks["grounding"] = not grounding["unverified"]
    if grounding["unverified"]:
        notes.append("unverified: " + ", ".join(grounding["unverified"]))
    return {"id": item["id"], "category": item["category"], "question": item["question"], "passed": all(checks.values()),
            "checks": checks, "notes": notes, "answer": text, "tools": sorted(called)}
