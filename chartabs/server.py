"""Review workbench: a dependency-free JSON API over the saved abstraction + a static UI.

    python -m chartabs serve            # http://127.0.0.1:8765

Read endpoints never touch documents' extraction — they read the SQLite store, exactly as
the CLI does. POST /api/process runs the same incremental pipeline as `chartabs process`.

  GET  /api/patients                    patients + weekly status (materialised table)
  GET  /api/patient/<mrn>               abstraction + computed weeks + session summary
  GET  /api/doc/<doc_id>                canonical text, role, files, every cited span, raw claims
  GET  /api/ask?q=...                   routed answer (markdown + structured data + latency)
  GET  /api/questions                   questions.json
  GET  /api/system                      store inventory, cache, run log, benchmarks
  GET  /api/ablate/<mrn>                authority vs latest-wins, recomputed from cached claims
  GET  /api/compare/<mrn>               rules vs LLM extractor abstraction (if store_llm exists)
  POST /api/process                     incremental re-process; returns run stats
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import analytics as A
from . import config as C
from .answer import answer
from .reconcile import PatientReconciler
from .store import Store

WEB = Path(__file__).resolve().parent / "web"
_process_lock = threading.Lock()


class Ctx:
    def __init__(self, store_dir: Path, out_dir: Path, docs_dir: Path):
        self.store_path = store_dir / "chartabs.db"
        self.out_dir = out_dir
        self.docs_dir = docs_dir

    def store(self) -> Store:      # one connection per request: SQLite + threads stay simple
        return Store(self.store_path)


def _enc_view(e):
    return e


def patient_payload(st: Store, mrn: str):
    ab = st.get_patient(mrn)
    if ab is None:
        return None
    s, e, basis = A.period(ab)
    ss = A.session_summary(ab, s, e)
    wk = A.weeks(ab, s, e)
    return {"abstraction": ab, "period": {"start": s.isoformat(), "end": e.isoformat(), "basis": basis},
            "weeks": wk, "consecutive": A.consecutive_below(wk),
            "sessions": {"by_type": ss["by_type"], "by_type_high": ss["by_type_high"],
                         "total": [ss["total_low"], ss["total_high"]],
                         "days": [len(ss["days_low"]), len(ss["days_high"])]},
            "minutes": [sum(w["minutes_low"] for w in wk), sum(w["minutes_high"] for w in wk)]}


def doc_payload(st: Store, doc_id: str):
    row = st.db.execute("SELECT sha, role, mrn, text FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
    if not row:
        return None
    spans = []
    if row["mrn"]:
        ab = st.get_patient(row["mrn"])

        def walk(o, ctx):
            if isinstance(o, dict):
                if {"doc_id", "start", "end", "quote"} <= set(o) and o["doc_id"] == doc_id:
                    spans.append({"start": o["start"], "end": o["end"], "line": o["line"], "used_by": ctx})
                    return
                nxt = o.get("key") if "encounter_id" in o and "status" in o else ctx
                for v in o.values():
                    walk(v, nxt)
            elif isinstance(o, list):
                for v in o:
                    walk(v, ctx)
        if ab:
            walk(ab, None)
    uniq = {}
    for s in spans:
        k = (s["start"], s["end"])
        uniq.setdefault(k, {**s, "used_by": set()})
        if s["used_by"]:
            uniq[k]["used_by"].add(s["used_by"])
    ext = {r["extractor"]: json.loads(r["payload"]) for r in
           st.db.execute("SELECT extractor, payload FROM extractions WHERE sha=?", (row["sha"],))}
    return {"doc_id": doc_id, "role": row["role"], "mrn": row["mrn"], "text": row["text"],
            "files": st.paths_for(row["sha"]),
            "spans": sorted(({**v, "used_by": sorted(v["used_by"])} for v in uniq.values()), key=lambda x: x["start"]),
            "extractions": ext}


def system_payload(ctx: Ctx, st: Store):
    q = lambda sql: st.db.execute(sql).fetchone()[0]  # noqa: E731
    runs = [dict(r) for r in st.db.execute("SELECT id, started_at, command, stats FROM runs ORDER BY id DESC LIMIT 25")]
    for r in runs:
        r["stats"] = json.loads(r["stats"])
    exts = [dict(r) for r in st.db.execute(
        "SELECT extractor, COUNT(*) n, SUM(ms) ms, SUM(tokens_in) tin, SUM(tokens_out) tout, SUM(cost_usd) cost "
        "FROM extractions GROUP BY extractor")]
    bench = ctx.out_dir / "bench" / "results.json"
    llm_db = ctx.store_path.parent.parent / "store_llm" / "chartabs.db"
    llm = None
    if llm_db.exists():
        ls = Store(llm_db)
        llm = [dict(r) for r in ls.db.execute(
            "SELECT extractor, COUNT(*) n, SUM(ms) ms, SUM(tokens_in) tin, SUM(tokens_out) tout, SUM(cost_usd) cost "
            "FROM extractions GROUP BY extractor")]
    return {"inventory": {"files": q("SELECT COUNT(*) FROM files"), "documents": q("SELECT COUNT(*) FROM documents"),
                          "patients": q("SELECT COUNT(*) FROM patients"), "weeks": q("SELECT COUNT(*) FROM weeks"),
                          "store_bytes": st.size_bytes()},
            "extractors": exts, "llm_store": llm, "runs": runs,
            "bench": json.loads(bench.read_text()) if bench.exists() else None,
            "versions": {"extractor": C.EXTRACTOR_VERSION, "reconciler": C.RECONCILER_VERSION}}


def _docs_for(st: Store, mrn: str, ext_prefix: str):
    out = []
    for sha in st.shas_by_mrn().get(mrn, []):
        r = st.db.execute("SELECT extractor, payload FROM extractions WHERE sha=? AND extractor LIKE ? "
                          "ORDER BY created_at DESC", (sha, ext_prefix + "%")).fetchone()
        if r:
            out.append({"sha": sha, "paths": st.paths_for(sha), "extraction": json.loads(r["payload"])})
    return out


def _diff(a, b):
    ea = {e["key"]: e for e in a["encounters"]}
    eb = {e["key"]: e for e in b["encounters"]}
    f = lambda e: e and {"status": e["status"], "low": e["minutes"]["low"], "high": e["minutes"]["high"],  # noqa: E731
                         "service": e["service"], "date": e["date"]}
    rows = []
    for k in sorted(set(ea) | set(eb), key=lambda k: ((ea.get(k) or eb.get(k))["date"] or "", k)):
        x, y = f(ea.get(k)), f(eb.get(k))
        rows.append({"key": k, "a": x, "b": y, "same": x == y})
    wa, wb = A.weeks(a), A.weeks(b)
    return {"encounters": rows, "weeks": [{"week_start": p["week_start"], "a": {k: p[k] for k in ("status", "minutes_low", "minutes_high", "days_low")},
                                           "b": {k: q[k] for k in ("status", "minutes_low", "minutes_high", "days_low")}}
                                          for p, q in zip(wa, wb)],
            "checks_b": b["checks"]}


def ablate_payload(st: Store, mrn: str):
    docs = _docs_for(st, mrn, "rules:")
    t = time.perf_counter()
    a = PatientReconciler(mrn, docs, "authority").run()
    b = PatientReconciler(mrn, docs, "latest").run()
    return {**_diff(a, b), "ms": round((time.perf_counter() - t) * 1000, 2),
            "labels": ["Authority policy (default)", "Latest document wins"]}


def compare_payload(ctx: Ctx, st: Store, mrn: str):
    llm_db = ctx.store_path.parent.parent / "store_llm" / "chartabs.db"
    if not llm_db.exists():
        return {"available": False}
    ls = Store(llm_db)
    a, b = st.get_patient(mrn), ls.get_patient(mrn)
    if not b:
        return {"available": False}
    usage = ls.db.execute("SELECT extractor, COUNT(*), SUM(tokens_in), SUM(tokens_out), SUM(cost_usd), SUM(ms) FROM extractions "
                          "GROUP BY extractor").fetchone()
    return {"available": True, **_diff(a, b), "labels": ["Rule extractor", f"LLM extractor ({usage[0].split(':', 2)[-1]})"],
            "usage": {"extractor": usage[0], "documents": usage[1], "tokens_in": usage[2], "tokens_out": usage[3],
                      "cost_usd": round(usage[4] or 0, 4), "extract_ms": usage[5]}}


class Handler(BaseHTTPRequestHandler):
    ctx: Ctx = None

    def log_message(self, fmt, *args):   # quiet
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        parts = [unquote(p) for p in u.path.strip("/").split("/") if p]
        try:
            if not parts or parts[0] in ("index.html",):
                return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
            if parts[0] != "api":
                f = (WEB / "/".join(parts)).resolve()
                if WEB in f.parents and f.is_file():
                    ctype = {"js": "text/javascript", "css": "text/css", "svg": "image/svg+xml"}.get(f.suffix[1:], "application/octet-stream")
                    return self._send(200, f.read_bytes(), ctype)
                return self._send(404, {"error": "not found"})
            st = self.ctx.store()
            route = parts[1] if len(parts) > 1 else ""
            if route == "patients":
                return self._send(200, [{"mrn": r["mrn"], "name": r["name"],
                                         "weeks": [dict(w) for w in st.weeks(r["mrn"])]} for r in st.patients()])
            if route == "patient" and len(parts) == 3:
                p = patient_payload(st, parts[2])
                return self._send(200 if p else 404, p or {"error": f"no patient {parts[2]}"})
            if route == "doc" and len(parts) == 3:
                d = doc_payload(st, parts[2])
                return self._send(200 if d else 404, d or {"error": f"no document {parts[2]}"})
            if route == "ask":
                qtext = parse_qs(u.query).get("q", [""])[0].strip()
                if not qtext:
                    return self._send(400, {"error": "Type a question first."})
                md, data = answer(qtext, st)
                return self._send(200, {"markdown": md, "data": data})
            if route == "questions":
                p = C.ROOT / "questions.json"
                return self._send(200, json.loads(p.read_text()) if p.exists() else [])
            if route == "system":
                return self._send(200, system_payload(self.ctx, st))
            if route == "ablate" and len(parts) == 3:
                return self._send(200, ablate_payload(st, parts[2]))
            if route == "compare" and len(parts) == 3:
                return self._send(200, compare_payload(self.ctx, st, parts[2]))
            return self._send(404, {"error": "unknown endpoint"})
        except Exception as e:  # surface the reason to the UI
            traceback.print_exc()
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        if urlparse(self.path).path.rstrip("/") != "/api/process":
            return self._send(404, {"error": "unknown endpoint"})
        from .ingest import process
        if not _process_lock.acquire(blocking=False):
            return self._send(409, {"error": "A processing run is already in progress."})
        try:
            stats = process(self.ctx.docs_dir, self.ctx.store(), "rules", "authority", self.ctx.out_dir,
                            log=lambda *a: None)
            return self._send(200, stats)
        except Exception as e:
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})
        finally:
            _process_lock.release()


def serve(store_dir: Path, out_dir: Path, docs_dir: Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    Handler.ctx = Ctx(store_dir, out_dir, docs_dir)
    st = Handler.ctx.store()
    if not st.patients():
        from .ingest import process
        print("Store is empty — processing documents first…", flush=True)
        process(docs_dir, st, out_dir=out_dir, log=lambda *a: None)
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"chartabs workbench → http://{host}:{port}   (Ctrl-C to stop)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
