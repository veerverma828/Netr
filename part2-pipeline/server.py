"""Serve the morning page.

    python server.py                  # http://127.0.0.1:8000
    python server.py --port 9000

Needs data/quickshelf.db with the build and check steps already run.
"""
import argparse
import logging
import os
import sys
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from pipeline import envfile
from pipeline.ask import Asker, ModelFailure, ModelNotConfigured, QuestionError, RateLimiter, default_model
from pipeline.metrics import Metrics

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("QUICKSHELF_DB", ROOT / "data" / "quickshelf.db"))

app = FastAPI(title="Peakfuel morning page")
_cache = {"stamp": None, "metrics": None}
_limiter = RateLimiter(limit=20, window=60.0)
log = logging.getLogger("peakfuel")


def make_model():
    """The model behind the ask-box: a language model if GROQ_API_KEY or OPENAI_API_KEY is set, else the local rule-based fallback.
    Tests replace this with a scripted one."""
    return default_model(metrics())


class AskRequest(BaseModel):
    question: str
    history: list[list[str]] = Field(default_factory=list)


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


@app.get("/api/ask/status")
def ask_status():
    """Which engine will answer, so the page can say so before anyone types."""
    try:
        model = make_model()
    except RuntimeError as err:
        return JSONResponse({"error": str(err)}, status_code=503)
    return {"engine": model.engine, "model": model.model, "key_in_environment": model.engine != "local"}


@app.post("/api/ask")
def ask(request: AskRequest):
    if not _limiter.allow():
        return JSONResponse({"error": "Too many questions in the last minute. Wait a moment and try again."}, status_code=429)
    try:
        asker = Asker(metrics(), make_model())
    except RuntimeError as err:
        return JSONResponse({"error": str(err)}, status_code=503)
    try:
        pairs = [(h[0], h[1]) for h in request.history if len(h) == 2]
        return asker.ask(request.question, pairs).to_dict()
    except QuestionError as err:
        return JSONResponse({"error": str(err)}, status_code=400)
    except ModelNotConfigured as err:
        return JSONResponse({"error": f"The ask-box is not set up: {err}."}, status_code=503)
    except ModelFailure:
        return JSONResponse({"error": "The model could not form a usable answer. Try rephrasing the question."}, status_code=502)
    except Exception as err:    # the model service failing must not take the page down, and must not leak details
        import openai
        if isinstance(err, openai.RateLimitError):
            return JSONResponse({"error": "The model service is rate limiting us. Try again shortly."}, status_code=429)
        if isinstance(err, (openai.APIConnectionError, openai.APIStatusError)):
            log.warning("model call failed: %s", type(err).__name__)
            return JSONResponse({"error": "The model service could not answer right now. Try again."}, status_code=502)
        log.exception("ask failed")
        return JSONResponse({"error": "Something went wrong answering that."}, status_code=500)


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
    envfile.load()          # keys from .env, if there is one; only when run, so importing (tests) never picks up a key
    sys.exit(main())
