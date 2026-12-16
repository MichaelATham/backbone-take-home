# Benchmarks (measured)

Machine: Linux-6.8.0-149-generic-aarch64-with-glibc2.35, Python 3.10.12, 4 CPUs. Extractor `rules:rules-1.3` (deterministic, no model calls → $0, 0 tokens).

## Supplied corpus (31 documents, 1 patient)

| Run | Files | Extracted | Cache hits | Patients reconciled | Scan s | Extract s | Reconcile s | Total s |
|---|---|---|---|---|---|---|---|---|
| Cold (empty store) | 31 | 31 | 0 | 1 (skipped 0) | 0.0017 | 0.0391 | 0.004 | 0.0461 |
| Warm re-run (no changes) | 31 | 0 | 31 | 0 (skipped 1) | 0.0004 | 0.0003 | 0.0001 | 0.0008 |
| +4 duplicate copies (byte/CRLF/whitespace/subfolder) | 35 | 0 | 31 | 0 (skipped 1) | 0.0006 | 0.0017 | 0.0001 | 0.0023 |
| +1 new document (new patient) | 36 | 1 | 31 | 1 (skipped 1) | 0.0005 | 0.0022 | 0.002 | 0.0048 |

- Duplicate copies: 31 unique documents from 35 files; **clinical results unchanged: True**.
- New document: only the affected patient was reconciled; existing patient's results unchanged: **True**.
- Saved abstraction: SQLite store 300 KiB (includes document text and extraction cache); patient abstraction JSON 97 KiB.

## Question latency (answers computed from the saved abstraction)

| Question | Median ms | p95 ms |
|---|---|---|
| DEV-01 — For January 5–30, 2026, how many therapy sessions did Rowan attend, by service t… | 0.39 | 0.45 |
| DEV-02 — How many therapy minutes and hours did Rowan actually receive during the review … | 0.42 | 0.48 |
| DEV-03 — For each week, did the delivered therapy meet the goal documented in Rowan’s tre… | 0.48 | 0.54 |
| DEV-04 — Reconstruct the care on January 19 and January 21. How many therapy contacts and… | 0.34 | 0.39 |
| DEV-05 — Summarize the documented symptom course during the episode and the reason for th… | 0.57 | 0.65 |
| COLL — Which patients had two consecutive weeks below their treatment-plan goal?… | 0.03 | 0.04 |

Fresh process (`python -m chartabs ask …`, includes interpreter start-up): 29.2 ms.

## Synthetic scale-out (measured)

The supplied record set cloned into N synthetic patients with new identifiers; each clone randomly omits 0–3 documents, so outcomes vary between patients.

| Patients | Documents | Cold total s | Docs/s | Extract s | Reconcile s | Warm re-scan s | Store MiB | Collection Q ms | Patient Q ms | Consecutive-below verdicts |
|---|---|---|---|---|---|---|---|---|---|---|
| 100 | 2946 | 4.2274 | 696.9 | 3.9296 | 0.1647 | 0.0702 | 24.4 | 1.88 | 0.62 | {'yes': 93, 'depends_on_unresolved': 3, 'no': 4} |
| 500 | 14759 | 26.2846 | 561.5 | 24.6663 | 0.7849 | 0.4021 | 121.8 | 12.91 | 6.28 | {'yes': 443, 'depends_on_unresolved': 23, 'no': 34} |

## Extrapolation to 500K documents (ESTIMATE — linear from the largest measured run)

- Rule-based cold build: ~15 min single-process; store ~4.0 GiB (dominated by stored document text; drop it and keep only hashes + spans to shrink ~5×).
- Warm re-scan stats every file: ~14 s at 500K.
- Collection question: grows with patients (reads the materialised `weeks` table + per-patient JSON for drill-down): ~0.4 s at ~16K patients if linear.
- Optional LLM extractor: ~1302 input + 450 output tokens per document (estimate) → 500K docs ≈ 651M in / 225M out tokens; at gpt-4.1-mini list prices ($0.4/$1.6 per Mtok, assumed) ≈ $620 one-time; daily new documents only.
