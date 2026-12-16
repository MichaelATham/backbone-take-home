"""Benchmarks and the policy ablation. Everything reported here is *measured* on this
machine unless explicitly labelled as an estimate."""
from __future__ import annotations

import json
import os
import platform
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List

from . import analytics as A
from . import config as C
from .answer import answer
from .ingest import process
from .store import Store

QUIET = lambda *a, **k: None  # noqa: E731


def _fingerprint(store: Store) -> str:
    """Clinical results only (encounters, minutes, weekly status, measures) — used to prove
    that duplicates / re-runs do not change answers."""
    out = {}
    for r in store.patients():
        ab = store.get_patient(r["mrn"])
        out[r["mrn"]] = {
            "enc": [(e["key"], e["date"], e["service"], e["status"], e["minutes"]["low"], e["minutes"]["high"])
                    for e in ab["encounters"]],
            "weeks": [(w["week_start"], w["status"], w["minutes_low"], w["minutes_high"]) for w in A.weeks(ab)],
            "measures": [(m["instrument"], m["score"], m["completed"]) for m in ab["measures"]],
        }
    return json.dumps(out, sort_keys=True)


def _timed_questions(store: Store, questions: List[Dict], reps: int = 25) -> List[Dict]:
    res = []
    for q in questions:
        ts = []
        for _ in range(reps):
            t = time.perf_counter()
            answer(q["question"], store, q.get("id"))
            ts.append((time.perf_counter() - t) * 1000)
        res.append({"id": q.get("id"), "question": q["question"][:80], "median_ms": round(statistics.median(ts), 2),
                    "p95_ms": round(sorted(ts)[int(0.95 * (len(ts) - 1))], 2)})
    return res


def synth_corpus(src: Path, dst: Path, n_patients: int, seed: int = 7) -> int:
    """Clone the supplied record set into n synthetic patients with new identifiers.
    Each clone randomly omits a few documents so outcomes differ between patients."""
    rnd = random.Random(seed)
    files = sorted(p for p in src.iterdir() if p.is_file())
    texts = {p.name: p.read_text() for p in files}
    m = re.search(r"MRN:?\s*([A-Z]{2}-M\d+)", next(iter(texts.values())))
    mrn = m.group(1)
    name = re.search(r"([A-Z][a-z]+) [A-Z][a-z]+ \| DOB", "\n".join(texts.values())).group(1)
    n = 0
    for k in range(n_patients):
        letters = "".join(chr(97 + (k // 26 ** i) % 26) for i in range(3))
        first = "Pat" + letters
        d = dst / f"p{k:05d}"
        d.mkdir(parents=True, exist_ok=True)
        drop = set(rnd.sample(list(texts), rnd.randint(0, 3)))
        for fn, t in texts.items():
            if fn in drop:
                continue
            t2 = (t.replace(mrn, f"HG-M{k:06d}").replace(name, first)
                   .replace("Document ID: BH-D", f"Document ID: P{k}-D"))
            (d / fn).write_text(t2)
            n += 1
    return n


def run_bench(docs: Path, out: Path, questions_path: Path, scale_sizes=(100, 500)) -> Dict:
    bench_dir = out / "bench"
    bench_dir.mkdir(parents=True, exist_ok=True)
    questions = json.loads(questions_path.read_text())
    R: Dict = {"machine": {"python": sys.version.split()[0], "platform": platform.platform(),
                           "cpu_count": os.cpu_count()}, "extractor": f"rules:{C.EXTRACTOR_VERSION}"}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "docs"
        shutil.copytree(docs, work)
        st = Store(tmp / "s" / "chartabs.db")
        # 1. cold
        R["cold"] = process(work, st, out_dir=tmp / "o", log=QUIET)
        base_fp = _fingerprint(st)
        # 2. warm (nothing changed)
        R["warm"] = process(work, st, out_dir=tmp / "o", log=QUIET)
        # 3. questions (in-process, abstraction already loaded from SQLite per call)
        R["questions"] = _timed_questions(st, questions)
        coll = [{"id": "COLL", "question": "Which patients had two consecutive weeks below their treatment-plan goal?"}]
        R["collection_question"] = _timed_questions(st, coll)
        # 3b. cold-process question latency (new Python process, reads saved store)
        env = dict(os.environ, CHARTABS_STORE=str(tmp / "s"), CHARTABS_OUT=str(tmp / "o"))
        t = time.perf_counter()
        subprocess.run([sys.executable, "-m", "chartabs", "--store", str(tmp / "s"), "--out", str(tmp / "o"),
                        "ask", questions[1]["question"]], capture_output=True, check=True, env=env,
                       cwd=str(C.ROOT))
        R["question_new_process_ms"] = round((time.perf_counter() - t) * 1000, 1)
        # 4. duplicates: byte copy, CRLF copy, trailing-whitespace copy
        files = sorted(work.iterdir())
        shutil.copy(files[0], work / f"COPY_{files[0].name}")
        (work / f"CRLF_{files[5].name}").write_bytes(files[5].read_bytes().replace(b"\n", b"\r\n"))
        (work / f"WS_{files[9].name}").write_text(files[9].read_text() + "\n\n   \n")
        sub = work / "inbox" / "2026-01-26"
        sub.mkdir(parents=True)
        shutil.copy(files[3], sub / files[3].name)
        R["duplicates"] = process(work, st, out_dir=tmp / "o", log=QUIET)
        R["duplicates"]["results_unchanged"] = _fingerprint(st) == base_fp
        # 5. incremental: one new document for a new patient
        t0 = files[7].read_text()
        mrn = re.search(r"MRN:?\s*([A-Z]{2}-M\d+)", t0).group(1)
        (work / "new_patient_doc.txt").write_text(t0.replace(mrn, "HG-M999").replace("Document ID: ", "Document ID: NEW-"))
        R["incremental_new_doc"] = process(work, st, out_dir=tmp / "o", log=QUIET)
        R["incremental_new_doc"]["existing_patient_results_unchanged"] = (
            json.loads(_fingerprint(st))[mrn] == json.loads(base_fp)[mrn])
        R["abstraction_json_bytes"] = sum(p.stat().st_size for p in (tmp / "o" / "abstraction").glob("*.json"))
        R["store_bytes_supplied_corpus"] = R["cold"]["store_bytes"]
        # 6. scale-out
        R["scale"] = []
        for n in scale_sizes:
            sdocs = tmp / f"scale{n}"
            ndocs = synth_corpus(docs, sdocs, n)
            sst = Store(tmp / f"ss{n}" / "chartabs.db")
            cold = process(sdocs, sst, log=QUIET)
            warm = process(sdocs, sst, log=QUIET)
            cq = _timed_questions(sst, coll, reps=5)[0]
            one = _timed_questions(sst, [{"id": "P", "question": f"How many therapy minutes did Patbaa receive each week?"}], reps=10)[0]
            fp = json.loads(_fingerprint(sst))
            statuses = {}
            for p in fp.values():
                cb = A.consecutive_below([{"status": s, "week_start": w} for w, s, _, _ in p["weeks"]])["verdict"]
                statuses[cb] = statuses.get(cb, 0) + 1
            R["scale"].append({"patients": n, "documents": ndocs, "cold_total_s": cold["t_total_s"],
                               "cold_extract_s": cold["t_extract_s"], "cold_reconcile_s": cold["t_reconcile_s"],
                               "cold_scan_s": cold["t_scan_s"], "docs_per_s": round(ndocs / cold["t_total_s"], 1),
                               "warm_rescan_s": warm["t_total_s"], "store_bytes": cold["store_bytes"],
                               "collection_question_ms": cq["median_ms"], "patient_question_ms": one["median_ms"],
                               "consecutive_below_verdicts": statuses})
    # LLM usage estimate for the optional extractor (token count ~ chars/4) — ESTIMATE
    chars = sum(len(p.read_text()) for p in docs.iterdir() if p.is_file())
    sys_prompt_tokens = 900
    tin = chars / 4 + sys_prompt_tokens * len(list(docs.iterdir()))
    tout = 450 * len(list(docs.iterdir()))
    R["llm_estimate"] = {"note": "ESTIMATE, not measured (no API access in the build environment)",
                         "tokens_in": int(tin), "tokens_out": int(tout),
                         "per_doc_tokens": [int(tin / len(list(docs.iterdir()))), 450],
                         "price_assumptions_usd_per_mtok": C.LLM_PRICE}
    (bench_dir / "results.json").write_text(json.dumps(R, indent=2))
    (bench_dir / "BENCHMARKS.md").write_text(render_bench(R))
    print(render_bench(R))
    return R


def render_bench(R: Dict) -> str:
    c, w, d, i = R["cold"], R["warm"], R["duplicates"], R["incremental_new_doc"]
    L = ["# Benchmarks (measured)", "",
         f"Machine: {R['machine']['platform']}, Python {R['machine']['python']}, {R['machine']['cpu_count']} CPUs. "
         f"Extractor `{R['extractor']}` (deterministic, no model calls → $0, 0 tokens).", "",
         "## Supplied corpus (31 documents, 1 patient)", "",
         "| Run | Files | Extracted | Cache hits | Patients reconciled | Scan s | Extract s | Reconcile s | Total s |",
         "|---|---|---|---|---|---|---|---|---|"]
    for name, s in (("Cold (empty store)", c), ("Warm re-run (no changes)", w),
                    ("+4 duplicate copies (byte/CRLF/whitespace/subfolder)", d), ("+1 new document (new patient)", i)):
        L.append(f"| {name} | {s['files']} | {s['extracted']} | {s['extraction_cache_hits']} | {s['patients_reconciled']} "
                 f"(skipped {s['patients_skipped_unchanged']}) | {s['t_scan_s']} | {s['t_extract_s']} | "
                 f"{s['t_reconcile_s']} | {s['t_total_s']} |")
    L += ["", f"- Duplicate copies: {d['unique_documents']} unique documents from {d['files']} files; "
              f"**clinical results unchanged: {d['results_unchanged']}**.",
          f"- New document: only the affected patient was reconciled; existing patient's results unchanged: "
          f"**{i['existing_patient_results_unchanged']}**.",
          f"- Saved abstraction: SQLite store {R['store_bytes_supplied_corpus']/1024:.0f} KiB (includes document text and "
          f"extraction cache); patient abstraction JSON {R['abstraction_json_bytes']/1024:.0f} KiB.", "",
          "## Question latency (answers computed from the saved abstraction)", "",
          "| Question | Median ms | p95 ms |", "|---|---|---|"]
    for q in R["questions"] + R["collection_question"]:
        L.append(f"| {q['id']} — {q['question']}… | {q['median_ms']} | {q['p95_ms']} |")
    L += ["", f"Fresh process (`python -m chartabs ask …`, includes interpreter start-up): "
              f"{R['question_new_process_ms']} ms.", "",
          "## Synthetic scale-out (measured)", "",
          "The supplied record set cloned into N synthetic patients with new identifiers; each clone randomly omits "
          "0–3 documents, so outcomes vary between patients.", "",
          "| Patients | Documents | Cold total s | Docs/s | Extract s | Reconcile s | Warm re-scan s | Store MiB | "
          "Collection Q ms | Patient Q ms | Consecutive-below verdicts |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in R["scale"]:
        L.append(f"| {s['patients']} | {s['documents']} | {s['cold_total_s']} | {s['docs_per_s']} | {s['cold_extract_s']} | "
                 f"{s['cold_reconcile_s']} | {s['warm_rescan_s']} | {s['store_bytes']/2**20:.1f} | "
                 f"{s['collection_question_ms']} | {s['patient_question_ms']} | {s['consecutive_below_verdicts']} |")
    big = R["scale"][-1]
    M = C.LLM_DEFAULT_MODELS["openai"]
    per_doc = big["cold_total_s"] / big["documents"]
    mib_per_doc = big["store_bytes"] / 2 ** 20 / big["documents"]
    L += ["", "## Extrapolation to 500K documents (ESTIMATE — linear from the largest measured run)", "",
          f"- Rule-based cold build: ~{per_doc * 5e5 / 60:.0f} min single-process; store ~{mib_per_doc * 5e5 / 1024:.1f} GiB "
          "(dominated by stored document text; drop it and keep only hashes + spans to shrink ~5×).",
          f"- Warm re-scan stats every file: ~{big['warm_rescan_s'] / big['documents'] * 5e5:.0f} s at 500K.",
          f"- Collection question: grows with patients (reads the materialised `weeks` table + per-patient JSON for "
          f"drill-down): ~{big['collection_question_ms'] / big['patients'] * 16000 / 1000:.1f} s at ~16K patients if linear.",
          f"- Optional LLM extractor: ~{R['llm_estimate']['per_doc_tokens'][0]} input + {R['llm_estimate']['per_doc_tokens'][1]} "
          f"output tokens per document (estimate, excluding hidden reasoning tokens) → 500K docs ≈ "
          f"{R['llm_estimate']['per_doc_tokens'][0]*5e5/1e6:.0f}M in / {R['llm_estimate']['per_doc_tokens'][1]*5e5/1e6:.0f}M out tokens; "
          f"at {M} list prices (${C.LLM_PRICE[M][0]}/${C.LLM_PRICE[M][1]} per Mtok) ≈ "
          f"${R['llm_estimate']['per_doc_tokens'][0]*5e5/1e6*C.LLM_PRICE[M][0] + R['llm_estimate']['per_doc_tokens'][1]*5e5/1e6*C.LLM_PRICE[M][1]:,.0f} "
          "one-time; daily new documents only.", ""]
    return "\n".join(L)


def run_ablation(docs: Path, out: Path) -> str:
    rows = {}
    with tempfile.TemporaryDirectory() as tmp:
        for pol in ("authority", "latest"):
            st = Store(Path(tmp) / pol / "chartabs.db")
            process(docs, st, policy=pol, log=QUIET)
            rows[pol] = {r["mrn"]: st.get_patient(r["mrn"]) for r in st.patients()}
    L = ["# Ablation: authority-based reconciliation vs. latest-document-wins", "",
         "Same extraction; only the conflict-resolution policy differs. `latest` lets the most recently "
         "recorded document win every field and trusts drafts/copies (a common naive default).", ""]
    for mrn, ab in rows["authority"].items():
        lb = rows["latest"][mrn]
        L += [f"## {mrn}", "", "| Encounter | authority: status / min | latest: status / min |", "|---|---|---|"]
        le = {e["key"]: e for e in lb["encounters"]}
        for e in ab["encounters"]:
            o = le[e["key"]]
            a = (e["status"], e["minutes"]["low"], e["minutes"]["high"])
            b = (o["status"], o["minutes"]["low"], o["minutes"]["high"])
            if a != b:
                L.append(f"| {e['key']} ({e['date']}, {e['service']}) | {a[0]} / {a[1]}{'' if a[1]==a[2] else '–'+str(a[2])} | "
                         f"{b[0]} / {b[1]}{'' if b[1]==b[2] else '–'+str(b[2])} |")
        L += ["", "| Week | authority | latest |", "|---|---|---|"]
        for wa, wb in zip(A.weeks(ab), A.weeks(lb)):
            L.append(f"| {wa['week_start']} | {wa['status']} ({wa['minutes_low']}–{wa['minutes_high']} min, {wa['days_low']} d) | "
                     f"{wb['status']} ({wb['minutes_low']}–{wb['minutes_high']} min, {wb['days_low']} d) |")
        L += ["", "Consistency checks under `latest`: " + "; ".join(
            f"[{c['severity']}] {c['detail']}" for c in lb["checks"]), ""]
    md = "\n".join(L)
    (out / "bench").mkdir(parents=True, exist_ok=True)
    (out / "bench" / "ABLATION.md").write_text(md)
    print(md)
    return md
