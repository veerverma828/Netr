"""Serve the morning page.

    python server.py                  # http://127.0.0.1:8000
    python server.py --port 9000

Needs data/quickshelf.db with the build and check steps already run.
"""
import argparse
import os
import sys
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse

from pipeline.metrics import Metrics

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("QUICKSHELF_DB", ROOT / "data" / "quickshelf.db"))

app = FastAPI(title="Peakfuel morning page")
_cache = {"stamp": None, "metrics": None}


def metrics():
    """Reload only when the database file changes."""
    stamp = DB.stat().st_mtime_ns if DB.exists() else None
    if stamp is None:
        raise RuntimeError(f"{DB} not found. Run crawl.py, build.py and check.py first.")
    if _cache["stamp"] != stamp:
        _cache.update(stamp=stamp, metrics=Metrics(DB))
    return _cache["metrics"]


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/api/page")
def page():
    try:
        return metrics().page()
    except RuntimeError as err:
        return JSONResponse({"error": str(err)}, status_code=503)


@app.get("/api/health")
def health():
    try:
        return {"ok": True, "latest_day": metrics().latest_day}
    except RuntimeError as err:
        return JSONResponse({"ok": False, "error": str(err)}, status_code=503)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
