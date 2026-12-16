"""Command-line interface.

  python -m chartabs process      [--docs DIR] [--extractor rules|llm] [--policy authority|latest]
  python -m chartabs ask "question" [--llm]
  python -m chartabs answer-all   [--questions questions.json]
  python -m chartabs trace HG-E110 | BH-D103
  python -m chartabs show         [MRN]
  python -m chartabs bench
  python -m chartabs ablate
  python -m chartabs serve        # review workbench at http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import config as C
from .store import Store


def _store(args) -> Store:
    return Store(Path(args.store) / "chartabs.db")


def cmd_process(args) -> None:
    from .ingest import process
    if args.extractor == "llm" and args.store == str(C.STORE_DIR) and args.out == str(C.OUT_DIR):
        # keep LLM results separate from the submitted rule-based abstraction
        args.store, args.out = str(C.ROOT / "store_llm"), str(C.ROOT / "outputs_llm")
        print(f"LLM run → store {args.store}, outputs {args.out}\n"
              f"  answer from it with: python -m chartabs --store store_llm --out outputs_llm answer-all", flush=True)
    st = _store(args)
    stats = process(Path(args.docs), st, args.extractor, args.policy, Path(args.out),
                    log=lambda m: print(m, flush=True))
    _log(args, "process", stats)
    print(json.dumps(stats, indent=2))


def cmd_ask(args) -> None:
    from .answer import answer
    st = _store(args)
    if not st.patients():
        sys.exit("Abstraction store is empty — run `python -m chartabs process` first.")
    md, data = answer(args.question, st, use_llm=args.llm)
    print(md)
    _log(args, "ask", {"question": args.question, "intents": data["intents"], "latency_ms": data["latency_ms"],
                       "patients": data["patients"]})
    print(f"\n_(answered from saved abstraction in {data['latency_ms']} ms; intents: {', '.join(data['intents'])})_")


def cmd_answer_all(args) -> None:
    from .answer import answer_all
    st = _store(args)
    qs = json.loads(Path(args.questions).read_text())
    res = answer_all(qs, st, Path(args.out) / "answers", args.llm)
    _log(args, "answer-all", {"results": res})
    for r in res:
        print(f"{r['id']}: {r['latency_ms']} ms  intents={r['intents']}")
    print(f"wrote {Path(args.out) / 'answers'}")


def cmd_trace(args) -> None:
    st = _store(args)
    target = args.id
    for row in st.patients():
        ab = st.get_patient(row["mrn"])
        for e in ab["encounters"]:
            if e["key"] == target:
                print(json.dumps(e, indent=2))
                return
    row = st.db.execute("SELECT sha FROM documents WHERE doc_id=?", (target,)).fetchone()
    if row:
        for r in st.db.execute("SELECT extractor, payload FROM extractions WHERE sha=?", (row[0],)):
            print(f"# extraction by {r[0]}")
            print(json.dumps(json.loads(r[1]), indent=2))
        return
    sys.exit(f"{target}: no encounter or document with that id")


def cmd_show(args) -> None:
    st = _store(args)
    rows = st.patients()
    if not args.mrn:
        for r in rows:
            ws = st.weeks(r["mrn"])
            print(f"{r['mrn']}  {r['name']}  weeks: " + " ".join(f"{w['week_start'][5:]}={w['status']}" for w in ws))
        return
    from .render import render_abstraction_md
    print(render_abstraction_md(st.get_patient(args.mrn)))


def cmd_bench(args) -> None:
    from .bench import run_bench
    run_bench(Path(args.docs), Path(args.out), Path(args.questions))


def cmd_ablate(args) -> None:
    from .bench import run_ablation
    run_ablation(Path(args.docs), Path(args.out))


def cmd_serve(args) -> None:
    from .server import serve
    serve(Path(args.store), Path(args.out), Path(args.docs), args.host, args.port)


def _log(args, command: str, payload: dict) -> None:
    d = Path(args.out) / "logs"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "execution_log.jsonl", "a") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "command": command, **payload}, default=str) + "\n")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="chartabs", description="Auditable clinical abstraction")
    ap.add_argument("--store", default=str(C.STORE_DIR))
    ap.add_argument("--out", default=str(C.OUT_DIR))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("process", help="ingest documents and (re)build the abstraction incrementally")
    p.add_argument("--docs", default=str(C.DOCS_DIR))
    p.add_argument("--extractor", default="rules", choices=["rules", "llm"])
    p.add_argument("--policy", default="authority", choices=["authority", "latest"])
    p.set_defaults(fn=cmd_process)
    p = sub.add_parser("ask", help="answer a question from the saved abstraction")
    p.add_argument("question")
    p.add_argument("--llm", action="store_true", help="add an LLM narrative over the computed report")
    p.set_defaults(fn=cmd_ask)
    p = sub.add_parser("answer-all", help="answer every question in a questions.json")
    p.add_argument("--questions", default=str(C.ROOT / "questions.json"))
    p.add_argument("--llm", action="store_true")
    p.set_defaults(fn=cmd_answer_all)
    p = sub.add_parser("trace", help="print the reconciled encounter or a document's extraction")
    p.add_argument("id")
    p.set_defaults(fn=cmd_trace)
    p = sub.add_parser("show", help="list patients or print one abstraction")
    p.add_argument("mrn", nargs="?")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("bench", help="benchmark cold/warm/incremental runs, duplicates, questions, scale")
    p.add_argument("--docs", default=str(C.DOCS_DIR))
    p.add_argument("--questions", default=str(C.ROOT / "questions.json"))
    p.set_defaults(fn=cmd_bench)
    p = sub.add_parser("ablate", help="compare authority vs latest-document-wins reconciliation")
    p.add_argument("--docs", default=str(C.DOCS_DIR))
    p.set_defaults(fn=cmd_ablate)
    p = sub.add_parser("serve", help="open the review workbench (web UI + JSON API)")
    p.add_argument("--docs", default=str(C.DOCS_DIR))
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(fn=cmd_serve)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
