"""Question answering over the *saved* abstraction (never re-extracts documents).

A question is routed to one or more report builders by intent; patient(s), review period
and specific dates are parsed from the question. Every builder computes from the
abstraction and cites source lines. An optional LLM step (``--llm``) only rewrites the
deterministic report into a short narrative; it never computes numbers.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from typing import Dict, List, Optional, Tuple

from . import analytics as A
from . import render as R
from .store import Store
from .textutil import LONG_DATE, MONTHS, find_dates, iso_week

INTENTS = [
    ("sessions", r"how many (?:\w+ )?(?:therapy )?sessions|sessions? (?:did|were)|attend(?:ed|ance)|service type|distinct days|how many (?:visits|contacts)"),
    ("minutes", r"\bminutes?\b|\bhours?\b|how much therapy|amount of (?:care|therapy)"),
    ("compliance", r"\bgoal\b|treatment[- ]plan(?:'s)? (?:goal|requirement)|requirement|\bmeet\b|\bmet\b|compliance|threshold|below"),
    ("consecutive", r"consecutive|in a row|back[- ]to[- ]back"),
    ("plan_change", r"plan change|before and after|after (?:the|a) (?:treatment[- ])?plan change|plan was (?:changed|revised)|changed? (?:in|after) the plan"),
    ("days", r"reconstruct|what happened on|care on"),
    ("symptoms", r"symptom|progress|phq|gad|assessment|improv|course|outcome"),
    ("ledger", r"\blist\b|ledger|every (?:encounter|contact)|medication|collateral|coordination|cancel|no[- ]show"),
]
COLLECTION_CUES = r"which patients|all patients|each patient|across (?:the )?(?:collection|patients)|collection[- ]wide|every patient|how many patients"
_MON = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
RANGE_RX = re.compile(rf"\b({_MON})\.?\s+(\d{{1,2}})\s*(?:[–—-]|to|through|until)\s*(?:({_MON})\.?\s+)?(\d{{1,2}})(?:,?\s*(20\d{{2}}))?", re.I)


def parse_question(q: str, default_year: int) -> Dict:
    ql = q.lower()
    intents = [name for name, pat in INTENTS if re.search(pat, ql)]
    yr = re.search(r"\b(20\d{2})\b", q)
    year = int(yr.group(1)) if yr else default_year
    start = end = None
    m = RANGE_RX.search(q)
    if m:
        mon1 = MONTHS[m.group(1).lower()[:3]]
        mon2 = MONTHS[m.group(3).lower()[:3]] if m.group(3) else mon1
        y = int(m.group(5)) if m.group(5) else year
        start, end = dt.date(y, mon1, int(m.group(2))), dt.date(y, mon2, int(m.group(4)))
    wk = re.search(rf"week (?:of|beginning|starting)\s+({_MON}\.?\s+\d{{1,2}}(?:,?\s*20\d{{2}})?)", q, re.I)
    if wk and not m:
        d = find_dates(wk.group(1), year)[0].date
        start, end = iso_week(d), iso_week(d) + dt.timedelta(days=6)
    stripped = RANGE_RX.sub(" ", q)
    dates = [h.date for h in find_dates(stripped, year)]
    if dates and not intents:
        intents = ["days"]
    if dates and "days" not in intents and re.search(r"\bon (?:" + _MON + r")", q, re.I):
        intents.append("days")
    if not intents:
        intents = ["sessions", "minutes", "compliance"]
    if "consecutive" in intents and "compliance" not in intents:
        intents.append("compliance")
    if dates and "days" in intents:
        # a date-specific question is answered per date, not with whole-period tables
        intents = [i for i in intents if i not in ("sessions", "minutes")]
    order = ["days", "sessions", "compliance", "minutes", "consecutive", "plan_change", "symptoms", "ledger"]
    intents = sorted(dict.fromkeys(intents), key=order.index)
    return {"intents": intents, "start": start, "end": end, "dates": dates,
            "collection": bool(re.search(COLLECTION_CUES, ql))}


def resolve_patients(q: str, store: Store) -> List[str]:
    pts = store.patients()
    hits = []
    for r in pts:
        name = (r["name"] or "").lower()
        toks = [t for t in name.split() if len(t) > 2]
        if r["mrn"].lower() in q.lower() or (toks and any(re.search(rf"\b{re.escape(t)}\b", q.lower()) for t in toks)):
            hits.append(r["mrn"])
    return hits


SECTION_TITLES = {"sessions": "Sessions attended", "minutes": "Therapy minutes and hours",
                  "compliance": "Treatment-plan goal by week", "consecutive": "Consecutive weeks below goal",
                  "plan_change": "Care before and after a treatment-plan change",
                  "days": "Day reconstruction", "symptoms": "Symptom course and progress",
                  "ledger": "All documented encounters"}


def answer(question: str, store: Store, qid: Optional[str] = None, use_llm: bool = False) -> Tuple[str, Dict]:
    t0 = time.perf_counter()
    mrns = resolve_patients(question, store)
    all_pts = [r["mrn"] for r in store.patients()]
    pq = parse_question(question, default_year=dt.date.today().year)
    collection = pq["collection"] or (not mrns and len(all_pts) > 1)
    if not mrns:
        mrns = all_pts if (collection or len(all_pts) == 1) else []
    if pq["dates"] and not pq["start"]:
        pq["default_year_hint"] = True
    hdr = [f"## {qid + ': ' if qid else ''}{question}", ""]
    data: Dict = {"question": question, "id": qid, "intents": pq["intents"], "patients": mrns,
                  "collection": collection, "sections": {}}
    body: List[str] = []
    if not mrns:
        body.append("No matching patient in the abstraction store.")
    elif collection:
        body.append(collection_report(store, mrns, pq, data))
    else:
        for mrn in mrns:
            ab = store.get_patient(mrn)
            # re-anchor parsed dates to the patient's episode year when the question omits a year
            ep_year = int((ab["episode"].get("start") or f"{dt.date.today().year}")[:4])
            if not re.search(r"\b20\d{2}\b", question):
                pq = parse_question(question, ep_year)
            start, end, basis = A.period(ab, pq["start"] and pq["start"].isoformat(), pq["end"] and pq["end"].isoformat())
            cite = R.Cite(ab)
            p = ab["patient"]
            body.append(f"**Patient:** {p.get('name')} ({mrn}) · **Period:** {start} → {end} ({basis}) · "
                        f"**Abstraction:** {ab['generated']['digest']} ({ab['generated']['documents']} documents, policy `{ab['policy']}`)\n")
            for intent in pq["intents"]:
                if intent == "consecutive":
                    continue   # rendered inside compliance
                body.append(f"### {SECTION_TITLES[intent]}\n")
                if intent == "sessions":
                    body.append(R.sec_sessions(ab, start, end, cite))
                elif intent == "minutes":
                    body.append(R.sec_minutes(ab, start, end, cite))
                elif intent == "compliance":
                    body.append(R.sec_compliance(ab, start, end, cite))
                elif intent == "plan_change":
                    body.append(R.sec_plan_change(ab, start, end, cite))
                elif intent == "days":
                    body.append(R.sec_days(ab, pq["dates"] or [start], cite))
                elif intent == "symptoms":
                    body.append(R.sec_symptoms(ab, cite, pq["dates"] or None))
                elif intent == "ledger":
                    body.append(R.sec_ledger(ab, cite))
                body.append("")
            data["sections"][mrn] = section_data(ab, start, end, pq)
            body.append(cite.appendix())
    md = "\n".join(hdr + body)
    if use_llm:
        from .llm import narrate
        summary, usage = narrate(question, md)
        md = "\n".join(hdr + ["### Summary (LLM narrative over the computed report)", "", summary, ""] + body)
        data["llm_usage"] = usage
    data["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return md + "\n", data


def section_data(ab: Dict, start: dt.date, end: dt.date, pq: Dict) -> Dict:
    s = A.session_summary(ab, start, end)
    wk = A.weeks(ab, start, end)
    return {"period": [start.isoformat(), end.isoformat()],
            "sessions": {"by_type": s["by_type"], "by_type_high": s["by_type_high"],
                         "total": [s["total_low"], s["total_high"]],
                         "distinct_days": [len(s["days_low"]), len(s["days_high"])],
                         "encounters": [e["key"] for e in s["attended"]],
                         "unresolved": [e["key"] for e in s["unresolved"]]},
            "minutes_total": [sum(w["minutes_low"] for w in wk), sum(w["minutes_high"] for w in wk)],
            "weeks": [{k: w[k] for k in ("week_start", "week_end", "days_low", "days_high", "minutes_low",
                                         "minutes_high", "status", "uncertain", "partial")} for w in wk],
            "consecutive_below": A.consecutive_below(wk),
            "measures": [{k: m[k] for k in ("instrument", "score", "completed", "primary_source")} for m in ab["measures"]],
            "days": {d.isoformat(): [{"key": e["key"], "service": e["service"], "status": e["status"],
                                      "minutes": e["minutes"]} for e in ab["encounters"] if e["date"] == d.isoformat()]
                     for d in pq["dates"]}}


def collection_report(store: Store, mrns: List[str], pq: Dict, data: Dict) -> str:
    """Collection-wide answers read the materialised `weeks` table, then drill into patients
    only for the evidence of those that matter."""
    L = [f"**Collection:** {len(mrns)} patient(s) in the abstraction store.\n"]
    rows = store.weeks()
    by = {}
    for r in rows:
        if r["mrn"] in mrns:
            by.setdefault(r["mrn"], []).append(dict(r))
    if any(i in pq["intents"] for i in ("compliance", "consecutive")):
        yes, dep, no = [], [], []
        for mrn, ws in sorted(by.items()):
            cb = A.consecutive_below([{"status": w["status"], "week_start": w["week_start"]} for w in ws])
            (yes if cb["verdict"] == "yes" else dep if cb["verdict"] == "depends_on_unresolved" else no).append((mrn, cb, ws))
        L.append("### Patients with two consecutive weeks below their treatment-plan goal\n")
        L.append("| Patient | Verdict | Week pairs | Weekly statuses |\n|---|---|---|---|")
        for group, label in ((yes, "**Yes**"), (dep, "**Depends on unresolved documentation**"), (no, "No")):
            for mrn, cb, ws in group:
                pairs = cb["definite_pairs"] or cb["possible_pairs"]
                L.append(f"| {mrn} | {label} | {'; '.join(f'{a} & {b}' for a, b in pairs) or '—'} | "
                         + ", ".join(f"{w['week_start'][5:]}:{w['status']} ({w['minutes_low']}"
                                     f"{'–' + str(w['minutes_high']) if w['minutes_high'] != w['minutes_low'] else ''} min, "
                                     f"{w['days_low']}d)" for w in ws) + " |")
        data["collection_consecutive"] = {"yes": [m for m, _, _ in yes], "depends": [m for m, _, _ in dep],
                                          "no": [m for m, _, _ in no]}
        for mrn, cb, ws in dep:
            ab = store.get_patient(mrn)
            keys = {k for w in A.weeks(ab) if w["status"] == "undetermined" for k in w["uncertain"]}
            L.append(f"\n- {mrn} depends on: " + "; ".join(
                f"{e['key']} ({e['date']}, {e['minutes']['low']}–{e['minutes']['high']} min)"
                for e in ab["encounters"] if e["key"] in keys))
    if any(i in pq["intents"] for i in ("sessions", "minutes")) or len(pq["intents"]) == 0:
        L.append("\n### Sessions and minutes per patient\n")
        L.append("| Patient | Sessions (ind/grp/fam) | Therapy days | Minutes | Hours |\n|---|---|---|---|---|")
        for mrn in mrns:
            ab = store.get_patient(mrn)
            s, e, _ = A.period(ab, pq["start"] and pq["start"].isoformat(), pq["end"] and pq["end"].isoformat())
            ss = A.session_summary(ab, s, e)
            wk = A.weeks(ab, s, e)
            lo, hi = sum(w["minutes_low"] for w in wk), sum(w["minutes_high"] for w in wk)
            bt = ss["by_type"]
            L.append(f"| {mrn} | {R.rng(ss['total_low'], ss['total_high'])} ({bt.get('individual', 0)}/{bt.get('group', 0)}/"
                     f"{bt.get('family', 0)}) | {R.rng(len(ss['days_low']), len(ss['days_high']))} | {R.rng(lo, hi)} | "
                     f"{R.hours(lo, hi)} |")
    if "symptoms" in pq["intents"] or "plan_change" in pq["intents"]:
        L.append("\n_For progress or plan-change questions, name a patient for a detailed, cited report._")
    return "\n".join(L)


def answer_all(questions: List[Dict], store: Store, out_dir, use_llm: bool = False) -> List[Dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    results, combined = [], ["# Answers to development questions", "",
                             "Generated by `python -m chartabs answer-all` from the saved abstraction. "
                             "Citations `[DOC:Lnn]` resolve to quoted passages in each answer's Evidence table.", ""]
    for q in questions:
        md, data = answer(q["question"], store, q.get("id"), use_llm)
        (out_dir / f"{q['id']}.md").write_text(md)
        (out_dir / f"{q['id']}.json").write_text(json.dumps(data, indent=2, default=str))
        combined += [md, "\n---\n"]
        results.append({"id": q["id"], "latency_ms": data["latency_ms"], "intents": data["intents"]})
    (out_dir / "ANSWERS.md").write_text("\n".join(combined))
    return results
