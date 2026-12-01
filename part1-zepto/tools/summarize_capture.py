"""Describe DevTools captures without printing secrets.

    python tools/summarize_capture.py captures

*.curl.txt       -> requests copied with "Copy as cURL (bash)"
*.response.json  -> bodies copied with "Copy response"

Redaction is allow-list based: a value is printed only if its name is known to
be harmless. Anything else shows as <hidden N chars>. Response bodies are shown
as key names and types only. Standard library only.
"""
import json
import re
import shlex
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

SAFE_HEADERS = {
    "accept", "accept-language", "content-type", "origin", "user-agent",
    "platform", "app_version", "appversion", "app_sub_platform", "tenant",
    "storeid", "store_id", "store_ids",
}
SAFE_FIELDS = {
    "query", "page", "pagenumber", "page_number", "page_size", "limit",
    "offset", "mode", "lat", "lng", "lon", "latitude", "longitude",
    "store_id", "storeid",
}
DATA_FLAGS = {"-d", "--data", "--data-raw", "--data-binary"}
# Flags we ignore that are followed by a value, so the value is not read as a URL.
SKIP_WITH_VALUE = {"-o", "--output", "-x", "--proxy", "-u", "--user", "-e", "--referer", "-A", "--user-agent"}
MAX_DEPTH = 8


def hidden(value):
    return f"<hidden {len(str(value))} chars>"


def decode_ansi_quotes(text):
    """Rewrite bash $'...' strings, which shlex cannot read, as plain quotes."""
    simple = {"n": "\n", "r": "\r", "t": "\t"}

    def unescape(match):
        esc = match.group(1)
        if esc[0] in "ux" and len(esc) > 1:
            return chr(int(esc[1:], 16))
        return simple.get(esc, esc)

    def requote(match):
        body = re.sub(r"\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)", unescape, match.group(1))
        return shlex.quote(body)

    return re.sub(r"\$'((?:\\.|[^'\\])*)'", requote, text, flags=re.S)


def parse_curl(text):
    """Return the requests found in one or more 'Copy as cURL (bash)' commands."""
    tokens = shlex.split(decode_ansi_quotes(text.replace("\\\r\n", " ").replace("\\\n", " ")))
    requests, current, i = [], None, 0
    while i < len(tokens):
        tok = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok == "curl":
            current = {"method": None, "url": "", "headers": {}, "cookies": "", "body": None}
            requests.append(current)
        elif current is None or tok == ";":
            pass
        elif tok in ("-H", "--header"):
            name, _, value = nxt.partition(":")
            if name.strip().lower() == "cookie":
                current["cookies"] = value.strip()
            else:
                current["headers"][name.strip().lower()] = value.strip()
            i += 1
        elif tok in ("-b", "--cookie"):
            current["cookies"] = nxt
            i += 1
        elif tok in ("-X", "--request"):
            current["method"] = nxt
            i += 1
        elif tok in DATA_FLAGS:
            current["body"] = nxt
            i += 1
        elif tok in SKIP_WITH_VALUE:
            i += 1
        elif tok.startswith("http"):
            current["url"] = tok
        i += 1
    for req in requests:
        req["method"] = req["method"] or ("POST" if req["body"] is not None else "GET")
    return requests


def redact_fields(node, key=""):
    if isinstance(node, dict):
        return {k: redact_fields(v, k) for k, v in node.items()}
    if isinstance(node, list):
        return [redact_fields(v, key) for v in node]
    return node if key.lower() in SAFE_FIELDS else hidden(node)


def mask_path(path):
    """Hide path segments that look like user, session or order ids."""
    return "/".join("<id>" if re.fullmatch(r"\d{5,}|[0-9a-fA-F-]{16,}", s) else s for s in path.split("/"))


def describe_request(req):
    url = urlsplit(req["url"])
    lines = [f"{req['method']} {url.scheme}://{url.hostname}{mask_path(url.path)}"]
    for k, v in parse_qsl(url.query, keep_blank_values=True):
        lines.append(f"  query   {k} = {v if k.lower() in SAFE_FIELDS else hidden(v)}")
    for k, v in req["headers"].items():
        lines.append(f"  header  {k}: {v if k in SAFE_HEADERS else hidden(v)}")
    names = [c.split("=", 1)[0].strip() for c in req["cookies"].split(";") if "=" in c]
    if names:
        lines.append(f"  cookies (names only): {', '.join(names)}")
    if req["body"] is not None:
        try:
            lines.append(f"  body    {json.dumps(redact_fields(json.loads(req['body'])))}")
        except ValueError:
            lines.append(f"  body    {hidden(req['body'])} (not JSON)")
    return "\n".join(lines)


def shape(node, depth=0):
    """Key names and types of a JSON value. No values."""
    pad = "  " * depth
    if isinstance(node, dict):
        if depth >= MAX_DEPTH:
            return [pad + "..."]
        lines = []
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                kind = "object" if isinstance(v, dict) else f"list[{len(v)}]"
                lines.append(f"{pad}{k}: {kind}")
                lines += shape(v, depth + 1)
            else:
                lines.append(f"{pad}{k}: {type(v).__name__}")
        return lines
    if isinstance(node, list):
        # Items in one list can differ (products, ad banners), so merge their keys.
        dicts = [x for x in node if isinstance(x, dict)]
        if dicts:
            merged = {}
            for item in dicts:
                for k, v in item.items():
                    if merged.get(k) in (None, "", [], {}):
                        merged[k] = v
            return shape(merged, depth)
        return shape(node[0], depth) if node else []
    return [pad + type(node).__name__]


def main(folder):
    files = sorted(Path(folder).glob("*"))
    if not files:
        print(f"No files in {folder}")
    for path in files:
        if path.name.endswith(".curl.txt"):
            print(f"== {path.name}")
            for req in parse_curl(path.read_text(encoding="utf-8-sig")):
                print(describe_request(req))
        elif path.name.endswith(".response.json"):
            print(f"== {path.name}")
            try:
                print("\n".join(shape(json.loads(path.read_text(encoding="utf-8-sig")))))
            except ValueError as err:
                print(f"  not valid JSON (line {getattr(err, 'lineno', '?')})")
        else:
            print(f"== {path.name}: skipped (expected .curl.txt or .response.json)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "captures")
