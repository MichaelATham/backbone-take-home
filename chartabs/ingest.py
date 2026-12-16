"""Incremental processing: scan -> hash -> extract (cached) -> reconcile changed patients.

Work reuse
  * a file whose (mtime, size) is unchanged is not re-read;
  * content is hashed (whitespace-insensitive), so a duplicate copy maps to an existing
    document and contributes nothing new;
  * extraction is cached per (content hash, extractor version) — the expensive step runs
    once per unique document, ever;
  * a patient is re-reconciled only if the set of its document hashes (or the reconciler
    version / policy) changed.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Dict, List, Optional

from . import config as C
from .analytics import weekly_rows
from .reconcile import PatientReconciler, digest
from .store import Store
from .textutil import canonical_text, content_hash


def get_extractor(name: str):
    if name == "rules":
        from .extract_rules import RuleExtractor
        return RuleExtractor()
    if name == "llm":
        from .extract_llm import LLMExtractor
        return LLMExtractor()
    raise ValueError(f"unknown extractor {name!r}")


def process(docs_dir: Path, store: Store, extractor_name: str = "rules", policy: str = "authority",
            out_dir: Optional[Path] = None, log=print) -> Dict:
    t0 = time.perf_counter()
    extractor = get_extractor(extractor_name)
    ext_key = f"{extractor.name}:{extractor.version}"
    stats = {"files": 0, "files_rehashed": 0, "unique_documents": 0, "duplicate_files": 0,
             "extracted": 0, "extraction_cache_hits": 0, "patients_total": 0,
             "patients_reconciled": 0, "patients_skipped_unchanged": 0,
             "extractor": ext_key, "policy": policy, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}

    # ---- 1. scan + hash
    t = time.perf_counter()
    paths = sorted(p for p in docs_dir.rglob("*") if p.is_file() and not p.name.startswith("."))
    live = []
    for p in paths:
        st = p.stat()
        rel = str(p.relative_to(docs_dir))
        live.append(rel)
        row = store.file_row(rel)
        if row and row["mtime"] == st.st_mtime and row["size"] == st.st_size and store.has_document(row["sha"]):
            continue
        text = canonical_text(p.read_bytes())
        sha = content_hash(text)
        stats["files_rehashed"] += 1
        store.upsert_file(rel, sha, st.st_mtime, st.st_size)
        if not store.has_document(sha):
            store.add_document(sha, rel, text)
    removed = store.drop_files_except(live)
    stats["files"] = len(live)
    stats["files_removed"] = len(removed)
    shas = store.live_shas()
    stats["unique_documents"] = len(shas)
    stats["duplicate_files"] = len(live) - len(shas)
    stats["t_scan_s"] = round(time.perf_counter() - t, 4)

    # ---- 2. extract (cached by content hash; saved per document so an interrupted run resumes)
    t = time.perf_counter()
    pending = []
    for sha in shas:
        if store.get_extraction(sha, ext_key) is not None:
            stats["extraction_cache_hits"] += 1
        else:
            pending.append(sha)
    workers = max(1, getattr(extractor, "parallel", 1))
    if pending and extractor.name != "rules":
        log(f"extracting {len(pending)} new document(s) with {ext_key} "
            f"({workers} in parallel; {stats['extraction_cache_hits']} already cached)…")
    jobs = [(sha, store.doc_text(sha), store.paths_for(sha)[0]) for sha in pending]

    def run(job):
        sha, text, path = job
        te = time.perf_counter()
        try:
            return sha, path, extractor.extract(sha[:12], text, path), (time.perf_counter() - te) * 1000, None
        except Exception as e:  # one failed document must not lose the others
            return sha, path, None, (time.perf_counter() - te) * 1000, e

    if workers > 1 and len(jobs) > 1:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        pool = ThreadPoolExecutor(max_workers=workers)
        results = (f.result() for f in as_completed([pool.submit(run, j) for j in jobs]))
    else:
        pool, results = None, (run(j) for j in jobs)
    failed = []
    try:
        for n, (sha, path, payload, ms, err) in enumerate(results, 1):
            if err is not None:
                failed.append(path)
                log(f"  [{n}/{len(jobs)}] FAILED {path}: {err}")
                continue
            usage = payload.pop("_usage", {})
            store.put_extraction(sha, ext_key, payload, ms, usage.get("tokens_in", 0),
                                 usage.get("tokens_out", 0), usage.get("cost_usd", 0.0))
            doc = payload["doc"]
            store.set_doc_meta(sha, doc["doc_id"], (doc.get("patient") or {}).get("mrn"), doc["role"])
            store.commit()
            stats["extracted"] += 1
            for k in ("tokens_in", "tokens_out", "cost_usd"):
                stats[k] += usage.get(k, 0)
            if extractor.name != "rules":
                log(f"  [{n}/{len(jobs)}] {doc['doc_id']:<10} {ms/1000:5.1f}s  in={usage.get('tokens_in', 0)} "
                    f"out={usage.get('tokens_out', 0)} (reasoning {usage.get('reasoning_tokens', 0)})  "
                    f"${usage.get('cost_usd', 0):.4f}  running ${stats['cost_usd']:.3f}"
                    + (f"  ⚠ {len(payload['warnings'])} warning(s)" if payload.get("warnings") else ""))
            else:
                for w in payload.get("warnings", []):
                    log(f"  warn {doc['doc_id']}: {w}")
    finally:
        if pool:
            pool.shutdown(wait=False, cancel_futures=True)
    if failed:
        stats["extraction_failed"] = failed
        raise SystemExit(f"{len(failed)} document(s) failed to extract; re-run to retry only those "
                         f"(the {stats['extracted']} that succeeded are saved).")
    stats["cost_usd"] = round(stats["cost_usd"], 4)
    stats["t_extract_s"] = round(time.perf_counter() - t, 4)

    # ---- 3. reconcile patients whose inputs changed
    t = time.perf_counter()
    by_mrn = store.shas_by_mrn()
    stats["patients_total"] = len([m for m in by_mrn if m != "UNASSIGNED"])
    if "UNASSIGNED" in by_mrn:
        stats["unassigned_documents"] = len(by_mrn["UNASSIGNED"])
    for mrn, mshas in by_mrn.items():
        if mrn == "UNASSIGNED":
            continue
        dg = digest(mrn, mshas, ext_key, policy)
        if store.patient_digest(mrn) == dg and (out_dir is None or (out_dir / "abstraction" / f"{mrn}.json").exists()):
            stats["patients_skipped_unchanged"] += 1
            continue
        docs = [{"sha": s, "paths": store.paths_for(s), "extraction": store.get_extraction(s, ext_key)} for s in mshas]
        ab = PatientReconciler(mrn, docs, policy).run()
        ab["generated"] = {"extractor": ext_key, "policy": policy, "digest": dg[:16],
                           "documents": len(mshas)}
        store.put_patient(mrn, ab["patient"].get("name", ""), dg, ab)
        store.put_weeks(mrn, weekly_rows(ab))
        if out_dir is not None:
            from .render import render_abstraction_md
            (out_dir / "abstraction").mkdir(parents=True, exist_ok=True)
            (out_dir / "abstraction" / f"{mrn}.json").write_text(json.dumps(ab, indent=2))
            (out_dir / "abstraction" / f"{mrn}.md").write_text(render_abstraction_md(ab))
        stats["patients_reconciled"] += 1
    store.drop_patients_except(by_mrn.keys())
    store.commit()
    stats["t_reconcile_s"] = round(time.perf_counter() - t, 4)
    stats["t_total_s"] = round(time.perf_counter() - t0, 4)
    stats["store_bytes"] = store.size_bytes()
    store.log_run("process", stats)
    return stats
