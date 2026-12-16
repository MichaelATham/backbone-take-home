# chartabs — an auditable clinical abstraction for behavioural-health record review

`chartabs` turns a pile of overlapping, sometimes contradictory clinical documents into a
**per-patient abstraction**. In it, every encounter, minute and score:
- is computed in code;
- carries the decisions that produced it;
- traces back to quoted source lines.

Questions are answered from the saved abstraction in about 1 ms, without re-reading documents.

Pure Python standard library (3.9+), no dependencies, no network needed.

```bash
python -m chartabs process        # ingest documents/ → store/chartabs.db + outputs/abstraction/
python -m chartabs answer-all     # questions.json → outputs/answers/DEV-0*.md (+ .json)
python -m chartabs ask "Reconstruct the care on January 19 and January 21."
python -m chartabs trace HG-E110  # one reconciled encounter, with every source and decision
python -m chartabs trace BH-D103  # one document's extracted claims (span-cited)
python -m chartabs show HG-M042   # the full human-readable abstraction
python -m chartabs bench          # measured performance → outputs/bench/BENCHMARKS.md
python -m chartabs ablate         # authority vs latest-document-wins → outputs/bench/ABLATION.md
python -m unittest discover -s tests
```

```bash
python -m chartabs serve          # review workbench at http://127.0.0.1:8765 (same store, JSON API + UI)
```

New documents: drop them into `documents/` (any sub-folder) and run `process` again. Only
new content is extracted, and only patients whose inputs changed are reconciled.

---

## Answers at a glance

Full, cited answers are in [`outputs/answers/`](outputs/answers/): one Markdown + JSON file
per question, and a combined `ANSWERS.md`.

| Q | Answer |
|---|---|
| **DEV-01** | **12 therapy sessions attended on 11 distinct days**: 5 individual, 5 group, 2 family. Not counted: 2 no-shows (one has an unsigned "attended" draft and a posted charge), 1 clinic-cancelled group, 1 patient-cancelled visit, 1 partner-only collateral, 1 professional-only coordination call, 2 medication visits. Two notes for one family session count once; two notes for one individual session count once; a 2-segment video visit counts once. |
| **DEV-02** | **585–595 min (9.75–9.92 h)**. Weekly: **140 · 120 · 180 · 145–155**. The 10-minute range comes from HG-E115 (Jan 26): two signed notes of equal authority give 09:00–09:50 (50 min) vs 09:10–09:50 (40 min). The record does not settle this. |
| **DEV-03** | Goal: **≥3 therapy days and ≥150 patient-present minutes per Mon–Sun week**. Wk 1 **not met** (3 d, 140 min). Wk 2 **not met** (2 d, 120 min). Wk 3 **met** (3 d, 180 min). Wk 4 **cannot be determined** (3 d, 145–155 min; depends on HG-E115; partial week). Two consecutive weeks below goal: yes (weeks 1–2). |
| **DEV-04** | **Jan 19: 2 contacts, 90 min.** Group 60 min (10:00–11:15 per signed correction, minus a 15-min break) plus an added individual visit of 30 min (11:15–11:45). The original roster's departure (11:30), and its later *resent* copy, would give 75 min and put the patient in two sessions at once. **Jan 21: 1 contact, 45 min.** One video encounter in two connection segments; the 10-min disconnect is excluded. |
| **DEV-05** | **PHQ-9: 18 → 14 → 10** (Jan 5, 16, 30): 3 distinct administrations. The Jan 26 "measure" is an imported copy of Jan 16, not a new assessment. The Jan 19 added individual contact happened because Rowan became anxious in group and needed grounding. Supported: decreasing self-reported depressive symptoms, documented "partial improvement", concrete functional steps. Not supported: remission, ≥50% response, quantified anxiety change (no anxiety instrument), attribution to therapy (concurrent medication visits), return to work. |

---

## Review workbench

`python -m chartabs serve` starts a small web app over the same saved abstraction. It has no
dependencies: the server uses the Python standard library and the UI is plain HTML/CSS/JS.
It answers the review question "where did this number come from?" in two clicks.

![Episode calendar](docs/workbench-episode.png)

- **Episode.** The calendar has weeks as rows and every documented encounter in its day cell.
  Each row ends with a gauge: minutes against the goal line, with the unresolved range hatched,
  and therapy days as dots.
- **Trace panel.** Select any encounter to see:
  - a timeline of the scheduled slot, each source's patient-present segments, excluded breaks,
    and set-aside values with the minutes they would have added;
  - the numbered decisions that produced the count;
  - every source passage.
  Each passage opens the original document with the exact span highlighted.

![Trace of HG-E110](docs/workbench-trace.png)

- **Week calculation.** "Show the calculation" on any week lists the encounters that were
  summed, the total against the goal, the therapy days, what was in the week but not counted,
  and, for an undetermined week, exactly which encounter it turns on.

![Week calculation and symptom scores](docs/workbench-week.png)

- **Symptom scores.** A chart of the distinct questionnaires. The re-filed copy is drawn as a
  hollow marker so it cannot be mistaken for a later assessment; each point opens its record.
- **Getting around.** Every encounter, week, document and question has its own URL, so the
  browser's Back button and shared links work. "Jump to" (Ctrl/⌘ K, or `/`) searches all of
  them and falls through to asking the typed text as a question. Left and right arrows step
  through encounters in date order; Esc closes. On a phone the calendar becomes an agenda.
- **Questions.** The five development questions and a free-text box. Answers are computed live
  from the abstraction, with server latency shown. Every `[DOC:L]` reference is a button that
  opens the source line.
- **Documents.** A filterable list. Each source with its role and weight, cited passages highlighted, and the
  claims the extractor read from it.
- **Pipeline** (the infrastructure view):
  - stage counts and cache behaviour of the last run;
  - the authority-vs-latest ablation, recomputed from cached claims in a few milliseconds;
  - the rules-vs-LLM extractor comparison, with token usage and cost;
  - scale benchmarks and the run log.
  "Re-process documents" runs the incremental pipeline and reports what was reused.

![Pipeline view](docs/workbench-pipeline.png)

JSON API (`chartabs/server.py`): `GET /api/patients`, `/api/patient/<mrn>`, `/api/doc/<id>`,
`/api/ask?q=`, `/api/questions`, `/api/system`, `/api/ablate/<mrn>`, `/api/compare/<mrn>`;
`POST /api/process`. Each request opens its own SQLite connection, so the threaded server
needs no shared state. A process lock rejects concurrent re-processing with 409.

---

## Measured LLM extractor run (`gpt-6.3-astra`)

`python -m chartabs process --extractor llm` on the 31 supplied documents:
- **Usage:** 29,452 input and 11,429 output tokens; reasoning tokens 0 at `reasoning_effort=low`.
- **Cost and time:** **$0.69**, **27 s** wall time with 8 parallel requests (1.8–18 s per document).

Same reconciler and arithmetic, different extractor:
- **Agreement:** all 20 encounters, every weekly status and minute total, every PHQ-9 score and
  the treatment-plan goal match the rule-based abstraction. The one difference is the minutes
  on a medication visit (HG-E120, 20 vs 0), which does not count toward therapy.
- **Finding:** the comparison surfaced a reconciler weakness, now fixed. The LLM turned a
  sentence ("arranged a same-day individual meeting") into an ID-less claim with no times or
  attendance statement, and the reconciler briefly counted it as a possible 13th session.
  Bare mentions are now attached to the matching documented encounter as context and can never
  create one; there is a regression test for it. This is exactly the review loop proposed below
  under the observed limitation.

---

## Approach

```
documents/  ──hash──▶  extraction (cached per content hash)  ──▶  claims with verified text spans
                                                                       │
                       explicit authority policy, per field  ◀────────┘
                                   │
                     per-patient abstraction (JSON + SQLite)  ──▶  analytics (code)  ──▶  cited answers
```

**1. Extraction records claims, not conclusions** (`extract_rules.py`). Each document says
things like "the roster says departure 11:30", "this note says patient contact 09:10–09:50" or
"this register says no-show". Every value carries an evidence span (doc, line, char offsets,
quote), and a test re-verifies that `text[start:end] == quote` for every span in the corpus.

Time intervals are classified by the clause they appear in. The categories are scheduled slot,
patient contact, break/disconnect, patient-absent segment (e.g. "partner only") and session.
All cue vocabulary lives in `config.py` as data.

**2. Reconciliation is an explicit, inspectable policy** (`reconcile.py`).
- **Grouping:** claims are grouped by encounter. Appointment IDs are linked to encounter IDs
  wherever any document states both, which is how the telehealth export joins its note.
- **Authority:** each field (presence, arrival, departure, service, date) is resolved
  separately, by the authority of the source role:
  > signed correction > signed clinical note = attendance record > scheduling export > resent copy > unsigned draft / charge
- **What can establish care:** drafts and copies can *raise* conflicts but cannot establish
  care. A later document does not win because it is later.
- **Minutes from intervals:** patient minutes are computed from intervals, never copied from
  stated totals. The basis is either explicit contact intervals, or [arrival, departure] ∩
  scheduled session; breaks, disconnects and partner-only segments are subtracted.
- **Candidates:** each independent source yields a *minute candidate*. Agreeing candidates
  corroborate each other. Disagreeing candidates of equal authority stay **unresolved** and are
  carried as a [low, high] range.
- **Kept, not dropped:** every superseded value is kept with the reason it lost, and with a
  counterfactual where useful ("would give 75 min and overlap HG-E111 by 15 min").
- **Consistency check:** a patient must never be in two contacts at once.

**3. Uncertainty propagates** (`analytics.py`). Counts and totals have low/high values. A
weekly goal is **met** if the low values meet it, **not met** if even the high values fall
short, and **cannot be determined** otherwise. "Two consecutive weeks below goal" is therefore
three-valued: yes / no / depends on unresolved documentation.

**4. Questions are answered from the abstraction** (`answer.py`, `render.py`).
- **Routing:** a question is routed by intent (sessions, minutes, compliance, consecutive
  weeks, plan change, day reconstruction, symptom course, ledger) to report builders.
- **Parsing:** patients, date ranges, "week of …" and specific dates are parsed from the
  question.
- **Collection-wide questions** read a materialised `weeks` table in SQLite.
- **Citations:** every answer ends with an Evidence table that resolves each `[DOC:Lnn]` to
  its quoted passage.

### The abstraction

`outputs/abstraction/HG-M042.json` is machine-readable; `outputs/abstraction/HG-M042.md` is
the reviewer view. It contains:
- the episode and treatment plans (with effective dates);
- an encounter ledger with status, disposition, patient-present intervals, minutes [low, high],
  minute candidates and their bases, decisions, resolved and unresolved conflicts, and sources
  with their authority;
- deduplicated symptom measures (primary record plus copies);
- dated clinician, patient and collateral observations;
- consistency checks;
- the source list, including duplicate files.

### Reuse across questions and runs

| Layer | Keyed by | Re-done when |
|---|---|---|
| File scan | path + mtime + size | file touched |
| Document | whitespace-insensitive content hash | new content (byte, CRLF and padded copies collapse) |
| Extraction | (content hash, extractor version) | new content or new extractor version |
| Patient abstraction | digest of the patient's document hashes + reconciler version + policy | that patient's inputs change |
| Weekly table | patient | patient re-reconciled |
| Answers | — | computed on demand from the above (~1 ms) |

---

## Design decision tested: authority-based reconciliation vs "latest document wins"

`python -m chartabs ablate` runs the same extraction through both policies
([`outputs/bench/ABLATION.md`](outputs/bench/ABLATION.md)).

| | authority (default) | latest-document-wins |
|---|---|---|
| HG-E110 Jan 19 group | 60 min (signed correction) | 75 min (a resent copy of the *uncorrected* roster arrived later) |
| HG-E116 Jan 27 group | not attended (signed register: no-show) | **attended, 90 min** (unsigned template draft exported later) |
| HG-E115 Jan 26 individual | 40–50 min, flagged unresolved | 40 min, conflict silently hidden |
| HG-E109 Jan 16 collateral | patient absent | "attended" (scheduling export) |
| Week of Jan 26 | cannot be determined | **met** (235 min, 4 days) |
| Consistency check | pass | **fails**: patient in two sessions at 11:15–11:30 on Jan 19 |

**What I learned:**
- **Recency is the wrong signal here.** The later documents are a retransmission, an
  autogenerated draft and an administrative export, and none of them is new evidence about
  care.
- **What a document is matters more than when it was filed.** Most of the protection comes
  from the record type (correction, copy, draft) rather than from timestamps.
- **The overlap check is a cheap, independent detector.** It caught the bad merge without
  being told which document was wrong.

---

## Performance (measured)

Full numbers: [`outputs/bench/BENCHMARKS.md`](outputs/bench/BENCHMARKS.md), produced by
`python -m chartabs bench`. Figures below were measured in a Linux sandbox (aarch64, 4 CPUs,
Python 3.10); rerunning `bench` rewrites them for your machine.

**Supplied corpus (31 docs):**
- Cold build: **0.05 s**. Warm re-run: **0.001 s** (31/31 cache hits, 0 patients reconciled).
- 4 duplicate copies added (byte-identical, CRLF, whitespace-padded, in a sub-folder): results
  byte-identical.
- Store 300 KiB (includes document text and the extraction cache); abstraction JSON ~95 KiB.

**Question latency:**
- DEV questions: **0.3–0.6 ms** median in-process; ~30 ms as a fresh `python -m chartabs ask` process.
- Collection question: 0.03 ms for 1 patient.

**Synthetic scale-out:** the corpus was cloned into N patients with new identifiers, each
randomly missing 0–3 documents.

| Patients | Documents | Cold build | Docs/s | Warm re-scan | Store | Collection Q | Patient Q |
|---|---|---|---|---|---|---|---|
| 100 | 2,946 | 4.2 s | 697 | 0.07 s | 24 MiB | 1.9 ms | 0.6 ms |
| 500 | 14,759 | 26 s | 562 | 0.40 s | 122 MiB | 12.9 ms | 6.3 ms |

**Model usage and cost:**
- **Default extractor:** 0 tokens, $0.
- **Optional LLM extractor, `gpt-6.3-astra` (measured on the supplied corpus):** 950 input +
  370 output tokens per document on average; **$0.69 for 31 documents** (≈ $0.022/doc) at list
  prices ($8 in / $40 out per Mtok). Linear estimate for 500K documents: ≈ $11K one-time; only
  new documents cost anything after that.

### Where it gets slow or expensive at 500K–1M documents (estimates extrapolated from the measured runs)

1. **First bottleneck at ~1M documents: per-run full-inventory work.** Every `process` run
   repeats work across the whole collection:
   - stats every file (`ingest.process`, step 1);
   - loads every document→patient mapping (`Store.shas_by_mrn`);
   - recomputes a digest for every patient.
   This is fine at 15K documents (0.4 s warm), but it is linear in collection size and runs
   daily even when only a few hundred documents arrive (~30 s and ~1M SQLite rows per run at
   1M documents).
   **Change:** event-driven ingestion (a queue or manifest of new files), a `dirty_patients`
   table written at extraction time, and reconciliation of only those patients.
2. **Patient lookup is a linear scan.** `answer.resolve_patients` regex-matches every
   patient's name, which is why patient-question latency grew from 0.6 to 6.3 ms between 100
   and 500 patients (measured). At ~30K patients this would be ~0.4 s per question.
   **Change:** a name-token / MRN index table in SQLite.
3. **Cold extraction compute.** About 1.7 ms/doc single-threaded (≈28 min for 1M, ≈14 min
   for 500K). It is embarrassingly parallel, so shard by content hash across processes.
   With the LLM extractor, cost and rate limits dominate instead: at flagship-model prices,
   sending every document to the model is the single most expensive design choice.
   **Changes:**
   - route only documents the rules can't fully parse (no interval or disposition found,
     unknown role) to the model;
   - use batch APIs;
   - cache by content hash, which is already done.
4. **Storage.** About 8 KiB/doc, dominated by stored document text and verbose evidence JSON
   (~4 GiB at 500K). **Changes:** keep text in object storage and store hashes plus spans
   only, and compress the extraction payloads.
5. **Collection questions.** These read the materialised `weeks` table (cheap), but drill-down
   loads whole patient JSON. **Change:** normalise encounters and weeks into indexed tables,
   or a columnar store such as DuckDB/Parquet, for SQL aggregation.

---

## Observed limitation, and how I'd investigate it

**The rule extractor is precise on this document family but tied to its phrasing.** Two bugs I
found and fixed while building show the failure mode:
- the role cue `resent` matched inside "**present**";
- a generic "completed" (about a task) preceded "Rowan joined", so it was taken as the presence
  statement.

The failure mode is silent misclassification, not a crash. Observations used for the symptom
course are also keyword-tagged, so they are high-recall and moderately noisy. The
"supported / not supported" conclusions only use specific, quoted statements.

**Next investigation:**
1. Run the LLM extractor (same schema, quotes machine-verified) over the corpus and diff its
   claims against the rules, field by field (role, service, disposition, interval kinds).
   Disagreements are the review queue.
2. Build a small gold set of document→claim annotations and measure per-field precision and
   recall for both extractors.
3. Add extraction-coverage checks that flag documents for review, e.g. a document mentioning
   an encounter but yielding no interval or disposition.
4. Make tiered routing (rules first, LLM on low coverage or disagreement) the production
   default.

The **data** limitation is separate: HG-E115's 40 vs 50 minutes cannot be settled from the
record. A room or check-in log, or an addendum from either clinician, would settle it.

---

## Optional LLM path

`extract_llm.py` asks the model for claims with verbatim quotes, using the same schema as the
rules. Code then:
- locates every quote in the source;
- drops any value whose quote cannot be found (logged);
- reuses the identical reconciliation, arithmetic and answering.

`ask --llm` only *narrates* the computed report; it is instructed never to compute numbers.

```bash
echo 'OPENAI_API_KEY=sk-...' > .env          # or ANTHROPIC_API_KEY=...
python -m chartabs process --extractor llm   # default model gpt-6.3-astra (OpenAI), reasoning_effort=low
#   → writes to store_llm/ and outputs_llm/ so the rule-based outputs/ stay untouched;
#     8 documents in parallel (CHARTABS_LLM_PARALLEL), per-document progress + running cost,
#     each result saved as it arrives: an interrupted or failed run resumes where it stopped.
python -m chartabs --store store_llm --out outputs_llm answer-all
python -m chartabs ask "How many hours did Rowan receive?" --llm
# override: CHARTABS_LLM_MODEL, CHARTABS_LLM_REASONING_EFFORT, CHARTABS_LLM_PRICE="in,out" (USD / Mtok),
#           CHARTABS_LLM_PROVIDER=anthropic with ANTHROPIC_API_KEY (default claude-haiku-4-5, temperature 0)
```

**Status:** run live on the supplied corpus (see "Measured LLM extractor run" above). The
submitted `outputs/` come from the deterministic extractor; the LLM run's outputs are in
`outputs_llm/`. The quote-verification path, including dropping a fabricated quote, is also
covered by a recorded-response check.

---

## Tests

`python -m unittest discover -s tests`: 16 tests in ~0.2 s.
- Unit tests on small synthetic documents (no facts about the supplied patient):
  - interval arithmetic;
  - break and partner-only classification;
  - correction parsing;
  - a correction beats both the original and a later resent copy (while the naive policy is
    fooled);
  - a draft cannot establish attendance;
  - an equal-authority disagreement becomes a range;
  - a bare mention of a visit attaches to the documented encounter instead of creating one;
  - tri-state consecutive-week logic.
- Invariants on the real corpus:
  - every evidence span re-verifies;
  - duplicates leave results unchanged;
  - re-runs are fully cached;
  - no patient is in two places at once;
  - weekly totals equal the sum of encounters;
  - answers carry resolvable evidence;
  - question parsing works.

## Scope, tradeoffs, incomplete work

- **Single-patient corpus.** Collection-wide and plan-change logic is implemented and
  exercised on the synthetic scale-out (e.g. 443 "yes" / 23 "depends" / 34 "no" for
  consecutive weeks below goal among 500 patients). The supplied data has one patient and one
  plan, so the plan-change report correctly says no change is documented.
- **Question routing is rule-based** (intent patterns plus date and patient parsing). It
  handles rephrasings and new combinations of the covered question families. Genuinely novel
  question types would need a new report builder, or the `--llm` narrator over the ledger.
- **Partial final week.** The week of Jan 26 has only 5 of its 7 days in the episode. It is
  evaluated against the full weekly goal and flagged as partial; a program might pro-rate it.
- **Severity labels** (PHQ-9 bands, the "≥50% response" convention) are external reference
  conventions. They are labelled as such and never presented as statements in the record.
- **Not built:** authentication for the workbench (it binds to localhost), multi-version handling of the same document ID beyond flagging, and
  free-text search over notes.

## Layout

```
chartabs/
  textutil.py       canonical text, evidence spans, dates/times, interval arithmetic
  config.py         vocabulary (services, roles, cues), authority ranks, instruments, LLM settings
  extract_rules.py  deterministic span-cited extractor (default)
  extract_llm.py    optional LLM extractor, same schema, quote-verified
  llm.py            stdlib OpenAI/Anthropic client + narrator
  store.py          SQLite: files, documents, extractions, patients, weeks, runs
  ingest.py         incremental pipeline
  reconcile.py      authority policy → patient abstraction (decisions, conflicts, checks)
  analytics.py      sessions, weeks (tri-state), consecutive weeks, plan periods, symptom course
  render.py         cited Markdown sections and the abstraction document
  answer.py         question parsing/routing; single-patient and collection answers
  bench.py          benchmarks, synthetic scale-out, policy ablation
  cli.py            command line
  server.py         JSON API + static file server for the workbench (stdlib)
  web/              workbench UI: index.html, app.css, app.js (no build step)
tests/test_chartabs.py
docs/                  workbench screenshots
outputs/abstraction/   HG-M042.json, HG-M042.md
outputs/answers/       DEV-01…05 .md/.json, ANSWERS.md
outputs/bench/         BENCHMARKS.md, results.json, ABLATION.md
outputs/logs/          execution_log.jsonl
outputs_llm/           the same answers from the LLM-extracted abstraction
```

## AI assistance and runtime

- **Coding assistance:** Built with Claude (Anthropic, Claude Opus 5.5) as a coding assistant,
  covering design, implementation, tests and documentation. I reviewed the outputs against the
  source documents by hand.
- **Models at runtime:** none by default. The optional extractor and narrator use OpenAI
  `gpt-6.3-astra` (`reasoning_effort=low`), or `claude-haiku-4-5` at temperature 0 if the
  provider is set to Anthropic.
- **Runtime:** about 0.05 s to build, under 1 ms per question, and about 30 s for the full
  benchmark including the scale-out.
