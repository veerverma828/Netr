"""Show where store fields sit in a saved response.

    python tools/find_in_response.py captures/<name>.response.json

Prints JSON paths only for keys that mention "store" or "serviceab".
Values are printed only for store ids and true/false/number flags.
"""
import json
import re
import sys
from collections import OrderedDict


def walk(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield f"{path}.{k}", k, v
            yield from walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for item in node:
            yield from walk(item, f"{path}[]")


def main(filename):
    with open(filename, encoding="utf-8-sig") as fh:
        data = json.load(fh)
    print("top-level keys:", list(data) if isinstance(data, dict) else type(data).__name__)
    found = OrderedDict()
    for path, key, value in walk(data):
        if not re.search(r"store.?id|serviceab", key, re.I):
            continue
        if isinstance(value, (dict, list)):
            shown = type(value).__name__
        elif isinstance(value, (bool, int, float)) or re.search(r"store.?id", key, re.I):
            shown = str(value)
        else:
            shown = type(value).__name__
        entry = found.setdefault((path, shown), [0])
        entry[0] += 1
    for (path, shown), (count,) in list(found.items())[:80]:
        print(f"{path} = {shown}  (x{count})")


if __name__ == "__main__":
    main(sys.argv[1])
