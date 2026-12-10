"""
app.py - the web server (Flask).

Run:   python -m backend.app        then open http://localhost:8000

API (all JSON):
  POST   /api/upload                 upload a file -> session + data summary
  POST   /api/ask                    ask a question -> answer
  POST   /api/ask_stream             same, but streams progress (Server-Sent Events)
  POST   /api/sheet                  switch the active Excel sheet
  POST   /api/date_order             answer "dd/mm or mm/dd?"
  POST   /api/normalize              merge inconsistent spellings in a column
  POST   /api/context                remove a filter chip / clear conversation context
  POST   /api/feedback               thumbs up / down
  GET    /api/download/<sid>/<mid>   result as CSV or XLSX (?format=xlsx)
  DELETE /api/session/<sid>          delete my data now
  GET    /api/health                 health check
"""
from __future__ import annotations

import json
import logging
import os
import queue
import tempfile
import threading
import time
from collections import defaultdict, deque

from flask import Flask, Response, jsonify, request, send_from_directory

from . import config
from .exporting import to_csv_bytes, to_xlsx_bytes
from .llm.adapter import LLMAdapter
from .pipeline.ingest import IngestError
from .pipeline.orchestrator import answer_question, table_payload
from .session import apply_normalization, reclean_with_date_order, session_from_file, store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("cwyd")

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = config.MAX_UPLOAD_MB * 1024 * 1024
llm = LLMAdapter.from_config()

# ---------------------------------------------------------------------------
# simple in-memory rate limiter (per IP address)
# ---------------------------------------------------------------------------
_hits: dict = defaultdict(deque)


def rate_limited() -> bool:
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0]
    now = time.time()
    q = _hits[ip]
    while q and q[0] < now - 60:
        q.popleft()
    q.append(now)
    return len(q) > config.RATE_LIMIT_PER_MINUTE


@app.before_request
def check_rate_limit():
    if request.path.startswith("/api/") and request.path != "/api/health" and rate_limited():
        return jsonify(error="Too many requests. Please wait a minute and try again."), 429


@app.errorhandler(413)
def too_large(_):
    return jsonify(error=f"The file is too big. The limit is {config.MAX_UPLOAD_MB} MB."), 413


@app.errorhandler(Exception)
def unexpected(e):
    log.exception("unexpected error: %s", type(e).__name__)  # stack trace in the server log only
    return jsonify(error="Something went wrong on our side. Please try again."), 500


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def get_session_or_error(sid: str):
    s = store.get(sid or "")
    if s is None:
        return None, (jsonify(error="Your session has expired. Please upload the file again."), 404)
    return s, None


def starter_questions(profile: dict) -> list:
    rel = profile["relationships"]
    from .pipeline.understand import pick_default_measure
    m = pick_default_measure(profile) or (rel["measures"][0] if rel["measures"] else None)
    dims = [c["name"] for c in sorted(profile["columns"], key=lambda c: c["unique"])
            if c["semantic_type"] == "categorical" and 2 <= c["unique"] <= 50]   # fewest categories first
    qs = []
    if m:
        qs.append(f"Total {m}")
    if m and dims:
        qs.append(f"{m} by {dims[0]}")
    if m and len(dims) > 1:
        qs.append(f"Top 5 {dims[1]} by {m}")
    if m and rel["default_time_axis"]:
        qs.append(f"Monthly trend of {m}")
    qs.append("Describe my data")
    return qs[:5]


def sheet_summary(session) -> dict:
    sheet = session.active
    prof = sheet.profile
    flagged = sheet.ingested.flagged_rows
    return {
        "session_id": session.id,
        "filename": session.filename,
        "sheets": list(session.sheets),
        "active_sheet": sheet.name,
        "rows": prof["row_count"],
        "columns": [{"name": c["name"], "original": c["original_name"], "type": c["semantic_type"],
                     "missing_pct": c["missing_pct"], "unique": c["unique"]} for c in prof["columns"]],
        "preview": table_payload(sheet.df, limit=20),
        "prep_log": sheet.ingested.log + sheet.cleaned.log,
        "flagged_rows": int(len(flagged)) if flagged is not None else 0,
        "date_order_question": bool(sheet.cleaned.date_order_ambiguous) and session.date_order is None,
        "spelling_suggestions": {col: {k: v for k, v in groups.items()}
                                 for col, groups in sheet.cleaned.spelling_suggestions.items()},
        "warnings": list(sheet.cleaned.mixed_units.values()),
        "starter_questions": starter_questions(prof),
        "llm_mode": llm.provider,
        "context": context_payload(session),
    }


def context_payload(session) -> dict:
    plan = session.context.get("last_plan") or {}
    return {"filters": [f.get("label") for f in plan.get("filters", [])],
            "resolved_terms": session.context.get("resolved_terms", {})}


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.get("/static/<path:name>")
def static_files(name):
    return send_from_directory(FRONTEND_DIR, name)


@app.get("/api/health")
def health():
    return jsonify(status="ok", llm=llm.provider)


@app.post("/api/upload")
def upload():
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify(error="Please choose a file to upload."), 400
    suffix = os.path.splitext(file.filename)[1].lower()
    fd, tmp_path = tempfile.mkstemp(suffix=suffix, dir=config.DATA_DIR)
    os.close(fd)
    try:
        file.save(tmp_path)
        session = session_from_file(tmp_path, os.path.basename(file.filename))
    except IngestError as e:
        return jsonify(error=str(e)), 400
    finally:
        os.remove(tmp_path)  # the raw upload is not kept; only the in-session copy
    return jsonify(sheet_summary(session))


@app.post("/api/sheet")
def switch_sheet():
    body = request.get_json(force=True)
    session, err = get_session_or_error(body.get("session_id"))
    if err:
        return err
    if body.get("sheet") not in session.sheets:
        return jsonify(error="That sheet does not exist."), 400
    session.active_sheet = body["sheet"]
    session.context = {"last_plan": None, "resolved_terms": {}, "history": []}
    return jsonify(sheet_summary(session))


@app.post("/api/date_order")
def date_order():
    body = request.get_json(force=True)
    session, err = get_session_or_error(body.get("session_id"))
    if err:
        return err
    if body.get("order") not in ("dayfirst", "monthfirst"):
        return jsonify(error="order must be 'dayfirst' or 'monthfirst'"), 400
    reclean_with_date_order(session, body["order"])
    return jsonify(sheet_summary(session))


@app.post("/api/normalize")
def normalize():
    body = request.get_json(force=True)
    session, err = get_session_or_error(body.get("session_id"))
    if err:
        return err
    changed = apply_normalization(session, body.get("column", ""))
    summary = sheet_summary(session)
    summary["changed"] = changed
    return jsonify(summary)


@app.post("/api/context")
def edit_context():
    body = request.get_json(force=True)
    session, err = get_session_or_error(body.get("session_id"))
    if err:
        return err
    if body.get("action") == "clear":
        session.context = {"last_plan": None, "resolved_terms": {}, "history": []}
    elif body.get("action") == "remove_filter":
        plan = session.context.get("last_plan") or {}
        plan["filters"] = [f for f in plan.get("filters", []) if f.get("label") != body.get("label")]
    return jsonify(context_payload(session))


@app.post("/api/ask")
def ask():
    body = request.get_json(force=True)
    session, err = get_session_or_error(body.get("session_id"))
    if err:
        return err
    resp = answer_question(session, body.get("question", ""), llm, body.get("clarification"))
    resp["context"] = context_payload(session)
    return Response(json.dumps(resp, default=str), mimetype="application/json")


@app.post("/api/ask_stream")
def ask_stream():
    """Server-Sent Events: progress messages first, then the final answer."""
    body = request.get_json(force=True)
    session, err = get_session_or_error(body.get("session_id"))
    if err:
        return err
    events: queue.Queue = queue.Queue()

    def work():
        try:
            resp = answer_question(session, body.get("question", ""), llm, body.get("clarification"),
                                   progress=lambda text: events.put(("progress", {"text": text})))
            resp["context"] = context_payload(session)
            events.put(("answer", resp))
        except Exception:
            log.exception("ask_stream failed")
            events.put(("answer", {"type": "error", "explanation": "Something went wrong. Please try again."}))
        events.put(None)

    threading.Thread(target=work, daemon=True).start()

    def stream():
        while True:
            item = events.get()
            if item is None:
                break
            kind, data = item
            yield f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"

    return Response(stream(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/api/feedback")
def feedback():
    body = request.get_json(force=True)
    if config.STORE_FEEDBACK:
        record = {"time": time.time(), "message_id": body.get("message_id"), "rating": body.get("rating"),
                  "question": (body.get("question") or "")[:300]}   # no data values are stored
        with open(os.path.join(config.DATA_DIR, "feedback.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    return jsonify(ok=True)


@app.get("/api/download/<sid>/<mid>")
def download(sid, mid):
    session, err = get_session_or_error(sid)
    if err:
        return err
    df = session.results.get(mid)
    if df is None:
        return jsonify(error="That result is no longer available."), 404
    if request.args.get("format") == "xlsx":
        return Response(to_xlsx_bytes(df), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename=result_{mid}.xlsx"})
    return Response(to_csv_bytes(df), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=result_{mid}.csv"})


@app.delete("/api/session/<sid>")
def delete_session(sid):
    store.delete(sid)
    return jsonify(ok=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    log.info("Chat with Your Data running on http://localhost:%s (LLM mode: %s)", port, llm.provider)
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=port, debug=False, threaded=True)
