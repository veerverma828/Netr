"""Show how we know the ask-box is right.

    python eval.py tools              no key: do the tools return the figures a correct answer needs,
                                      and does the answer checker catch every figure we corrupt?
    python eval.py local              no key: run every golden question through the local fallback
    python eval.py live [--yes]       needs GROQ_API_KEY or OPENAI_API_KEY: run them through the language model
                                      (about 2-4 requests per question; asks before spending quota)

Expected figures come from evals/truth.py, which computes them with plain SQL and shares no
code with the app. Reports are written to evals/report_<mode>.md.
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

from evals.golden import build, heldout
from evals.grade import figure_found, grade
from evals.truth import Truth
from pipeline import envfile
from pipeline.ask import Asker, OpenAICompatModel, provider_from_environment
from pipeline.ask_tools import ToolError, Tools
from pipeline.grounding import _half_up, check, collect
from pipeline.local_model import LocalModel
from pipeline.metrics import Metrics

DB = Path("data/quickshelf.db")
OUT = Path("evals")


def tool_check(items, tools):
    """For each question's tool plan: does some tool result contain every expected figure?"""
    rows = []
    for item in items:
        if not item["tool_plan"]:
            continue
        results, errors = [], []
        for name, args in item["tool_plan"]:
            try:
                results.append(tools.run(name, args))
            except ToolError as err:
                errors.append(str(err))
        allowed = set()
        for r in results:
            collect(r, allowed)
        missing = [f["label"] for f in item["figures"]
                   if not any(round(a, 1) == abs(f["value"]) or _half_up(a, 1) == abs(f["value"]) for a in allowed)]
        expected_error = item["refuse"] and errors and not item["figures"]
        rows.append({"id": item["id"], "figures": len(item["figures"]), "missing": missing, "error": errors[:1], "ok": not missing and (not errors or expected_error)})
    return rows


def mutation_check(items, tools):
    """Corrupt each expected figure in a reference answer; the checker must flag it, and must accept the true one."""
    accepted = rejected = total_true = total_bad = 0
    escapes = []
    for item in items:
        if not item["figures"] or not item["tool_plan"]:
            continue
        results = [tools.run(n, a) for n, a in item["tool_plan"]]
        allowed = set()
        for r in results:
            collect(r, allowed)
        for f in item["figures"]:
            truth_text = f"{f['label']}: {abs(f['value'])}%"
            total_true += 1
            accepted += not check(truth_text, results)["unverified"]
            wrong = next(abs(f["value"]) + d for d in (0.7, 1.3, 1.9, 2.3, 3.1)
                         if not any(round(a, 1) == round(abs(f["value"]) + d, 1) for a in allowed))
            total_bad += 1
            if check(f"{f['label']}: {round(wrong, 1)}%", results)["unverified"]:
                rejected += 1
            else:
                escapes.append((item["id"], f["label"], round(wrong, 1)))
    return {"true_figures": total_true, "accepted": accepted, "corrupted": total_bad, "flagged": rejected, "escaped": escapes}


def direction_check(tools):
    """Flip the direction of a real change; the checker must flag it."""
    result = tools.run("get_visibility", {"period": "this_week", "keyword": "protein bar"})
    change = result["organic"]["change_points"]
    right, wrong = ("fell", "rose") if change < 0 else ("rose", "fell")
    return {"change_points": change, "correct_wording_flagged": bool(check(f"Organic share {right} {abs(change)} points.", [result])["unverified"]),
            "flipped_wording_flagged": bool(check(f"Organic share {wrong} {abs(change)} points.", [result])["unverified"])}


def run_questions(items, asker):
    results = []
    for item in items:
        try:
            answer = asker.ask(item["question"], [tuple(h) for h in item["history"]])
            results.append(grade(item, answer))
        except Exception as err:     # keep going: a failed question is a result, not a crash
            results.append({"id": item["id"], "category": item["category"], "question": item["question"], "passed": False,
                            "checks": {}, "notes": [f"{type(err).__name__}: {str(err)[:160]}"], "answer": "", "tools": []})
    return results


def report(mode, results, extra=""):
    by = defaultdict(lambda: [0, 0])
    for r in results:
        by[r["category"]][1] += 1
        by[r["category"]][0] += r["passed"]
    passed = sum(r["passed"] for r in results)
    lines = [f"# Evaluation: {mode}", "", f"**{passed} of {len(results)} questions passed.**", "", extra, "",
             "| Category | Passed |", "|---|---|"] + [f"| {c} | {p} of {n} |" for c, (p, n) in sorted(by.items())]
    failed = [r for r in results if not r["passed"]]
    lines += ["", f"## Failures ({len(failed)})", ""]
    for r in failed:
        lines += [f"**{r['id']}**: {r['question']}", f"- tools: {r['tools']}", *(f"- {n}" for n in r["notes"]),
                  f"- answer: {r['answer'][:400]!r}", ""]
    (OUT / f"report_{mode}.md").write_text("\n".join(lines), encoding="utf-8")
    (OUT / f"report_{mode}.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    return passed, len(results)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["tools", "local", "live", "groq"])   # groq = old name for live
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--yes", action="store_true", help="do not ask before using the model key")
    ap.add_argument("--limit", type=int, help="only the first N questions")
    ap.add_argument("--heldout", action="store_true", help="use the reworded questions the fallback was not tuned on")
    args = ap.parse_args(argv)
    if args.mode == "groq":
        args.mode = "live"
    metrics, truth = Metrics(args.db), Truth(args.db)
    items = (heldout(truth) if args.heldout else build(truth))[: args.limit]
    mode_name = args.mode + ("_heldout" if args.heldout else "")
    tools = Tools(metrics)

    if args.mode == "tools":
        rows = tool_check(items, tools)
        mutation = mutation_check(items, tools)
        direction = direction_check(tools)
        bad = [r for r in rows if not r["ok"]]
        print(f"Tool check: {len(rows) - len(bad)} of {len(rows)} question plans return every figure a correct answer needs.")
        for r in bad:
            print("  PROBLEM", r["id"], r["missing"], r["error"])
        print(f"Checker accepts true figures: {mutation['accepted']} of {mutation['true_figures']}.")
        print(f"Checker flags corrupted figures: {mutation['flagged']} of {mutation['corrupted']}. Escaped: {mutation['escaped']}")
        print(f"Direction check on a real change ({direction['change_points']} points): correct wording flagged = "
              f"{direction['correct_wording_flagged']}, flipped wording flagged = {direction['flipped_wording_flagged']}")
        extra = (f"- Tool plans returning every expected figure: **{len(rows) - len(bad)} of {len(rows)}**\n"
                 f"- True figures accepted by the checker: **{mutation['accepted']} of {mutation['true_figures']}**\n"
                 f"- Corrupted figures flagged: **{mutation['flagged']} of {mutation['corrupted']}**\n"
                 f"- Flipped direction flagged: **{direction['flipped_wording_flagged']}**")
        (OUT / "report_tools.md").write_text("# Evaluation: tools and checker (no model)\n\n" + extra + "\n", encoding="utf-8")
        return 0 if not bad and mutation["accepted"] == mutation["true_figures"] and not mutation["escaped"] and direction["flipped_wording_flagged"] else 1

    if args.mode == "live":
        provider = provider_from_environment()
        if not provider:
            print("Set GROQ_API_KEY or OPENAI_API_KEY first (in your own terminal; do not paste it into a chat).")
            return 2
        model = OpenAICompatModel(provider)
        if not args.yes and input(f"This sends about {len(items) * 3} requests to {model.engine} model {model.model}. Continue? [y/N] ").lower() != "y":
            return 2
    else:
        model = LocalModel(metrics)
    results = run_questions(items, Asker(metrics, model))
    note = "Reworded questions the rules were not tuned on." if args.heldout else "The questions the local rules were developed alongside, so this shows consistency, not generalisation."
    passed, total = report(mode_name, results, f"Engine: `{model.engine}` ({model.model}). {note}")
    print(f"{mode_name}: {passed} of {total} questions passed. Report: evals/report_{mode_name}.md")
    for r in results:
        if not r["passed"]:
            print(f"  FAIL {r['id']}: {'; '.join(r['notes'])[:200]}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    envfile.load()          # keys from .env, if there is one; only when run, so importing (tests) never picks up a key
    sys.exit(main())
