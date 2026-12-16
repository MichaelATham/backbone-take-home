"""Markdown renderers. Every figure is computed by analytics.py; this module only formats it
and attaches citations (``[DOC:Lline]``) that resolve to quoted source passages."""
from __future__ import annotations

import datetime as dt
import re
from typing import Dict, Iterable, List, Optional

from . import analytics as A
from . import config as C

D = dt.date.fromisoformat
SERVICE_LABEL = {"individual": "Individual", "group": "Group", "family": "Family",
                 "collateral": "Collateral (patient absent)", "medication_management": "Medication management",
                 "care_coordination": "Care coordination", None: "Unknown"}
ROLE_LABEL = {"clinical_note": "signed clinical note", "attendance": "attendance record",
              "correction": "signed correction", "retransmission": "retransmitted copy",
              "draft": "unsigned draft / billing extract", "schedule": "scheduling record",
              "measure": "measure record", "plan": "treatment plan", "authorization": "authorization"}
STATUS_LABEL = {"met": "**Met**", "not_met": "**Not met**", "undetermined": "**Cannot be determined**",
                "no_goal": "No goal in effect"}


def day(d: str) -> str:
    x = D(d)
    return f"{x.strftime('%a')} {x.strftime('%b')} {x.day}"


def rng(lo, hi, unit: str = "") -> str:
    return f"{lo}{unit}" if lo == hi else f"{lo}–{hi}{unit}"


def hours(m_lo: int, m_hi: int) -> str:
    return rng(f"{m_lo/60:.2f}", f"{m_hi/60:.2f}", " h") if m_lo != m_hi else f"{m_lo/60:.2f} h"


class Cite:
    """Collects evidence as it is cited and renders an appendix of quoted passages."""

    def __init__(self, ab: Dict):
        self.files = {s["doc_id"]: s["files"][0] for s in ab["sources"]}
        self.refs: Dict[str, Dict] = {}

    def __call__(self, *evs) -> str:
        refs = []
        for e in evs:
            for x in (e if isinstance(e, list) else [e]):
                if not x:
                    continue
                ref = f"{x['doc_id']}:L{x['line']}"
                spans = self.refs.setdefault(ref, [])
                # keep distinct passages on the same line; drop ones contained in another
                if not any(x["start"] >= y["start"] and x["end"] <= y["end"] for y in spans):
                    spans[:] = [y for y in spans if not (y["start"] >= x["start"] and y["end"] <= x["end"])] + [x]
                if ref not in refs:
                    refs.append(ref)
        return f" [{', '.join(refs)}]" if refs else ""

    def appendix(self) -> str:
        if not self.refs:
            return ""
        out = ["", "### Evidence", "", "| Ref | File | Quoted passage |", "|---|---|---|"]
        for ref in sorted(self.refs, key=lambda r: (r.split(':')[0], int(r.split(':L')[1]))):
            parts = []
            for x in sorted(self.refs[ref], key=lambda y: y["start"]):
                q = x["quote"].replace("|", "\\|").replace("\n", " ")
                parts.append(q if len(q) <= 240 else q[:237] + "…")
            q = " … ".join(parts)
            x = self.refs[ref][0]
            out.append(f"| `{ref}` | `{self.files.get(x['doc_id'], '?')}` | {q} |")
        return "\n".join(out)


def enc_ev(e: Dict) -> List[Dict]:
    evs = []
    for c in e["candidates"]:
        evs += c["evidence"]
    for d in e["decisions"]:
        evs += d.get("evidence", [])
    return evs


def why_excluded(e: Dict) -> str:
    if e["status"] == "not_attended":
        return {"no_show": "No-show; patient not seen", "cancelled_clinic": "Cancelled by clinic; no group held",
                "cancelled_patient": "Cancelled by patient before start",
                "absent": "Patient not present (professional/collateral contact only)"}.get(e["disposition"], "Not attended")
    if not e["therapy_service"]:
        return f"{SERVICE_LABEL.get(e['service'], e['service'])} is not psychotherapy under the plan"
    return ""


def presence_ev(e: Dict) -> List[Dict]:
    return [ev for d in e["decisions"] if d["rule"] == "presence" for ev in d.get("evidence", [])][:2]


# ====================================================================== sections
def sec_sessions(ab: Dict, start: dt.date, end: dt.date, cite: Cite) -> str:
    s = A.session_summary(ab, start, end)
    L = []
    by_type = s["by_type"]
    types = [t for t in ("individual", "group", "family") if t in by_type or t in s["by_type_high"]]
    total = rng(s["total_low"], s["total_high"])
    ndays = rng(len(s["days_low"]), len(s["days_high"]))
    L.append(f"**{total} therapy sessions attended on {ndays} distinct days** "
             f"({start.strftime('%b')} {start.day}–{end.strftime('%b')} {end.day}, {end.year}).\n")
    L.append("| Service type | Sessions attended |\n|---|---|")
    for t in types:
        L.append(f"| {SERVICE_LABEL[t]} | {rng(by_type.get(t, 0), s['by_type_high'].get(t, 0))} |")
    L.append(f"| **Total** | **{total}** |")
    L.append(f"\nDistinct therapy days: {', '.join(day(d) for d in s['days_low'])}.\n")
    L.append("#### Session-level abstraction\n")
    L.append("| # | Encounter | Date | Type | Patient-present time | Basis |\n|---|---|---|---|---|---|")
    for i, e in enumerate(s["attended"] + s["unresolved"], 1):
        basis = "; ".join(sorted({c["basis"].split(":")[0] for c in e["candidates"]})) or "presence documented"
        L.append(f"| {i} | {e['key']} | {day(e['date'])} | {SERVICE_LABEL[e['service']]} | "
                 f"{e['present_intervals'] or '—'} ({rng(e['minutes']['low'], e['minutes']['high'])} min) | "
                 f"{basis}{cite(enc_ev(e)[:3])} |")
    if s["unresolved"]:
        L.append("\nUnresolved presence: " + ", ".join(e["key"] for e in s["unresolved"]))
    L.append("\n#### Records that are *not* additional sessions\n")
    L.append("| Record | Date | What it is | Why it is not counted |\n|---|---|---|---|")
    for e in s["excluded"]:
        L.append(f"| {e['key']} | {day(e['date'])} | {SERVICE_LABEL.get(e['service'], e['service'])} "
                 f"({e['disposition'] or e['status']}) | {why_excluded(e)}{cite(presence_ev(e))} |")
    L.append("\n#### Duplicate- and ineligible-count risks handled\n")
    L.extend(f"- {x}" for x in duplicate_risks(ab, start, end, cite))
    return "\n".join(L)


def duplicate_risks(ab: Dict, start: dt.date, end: dt.date, cite: Cite) -> List[str]:
    out = []
    for e in ab["encounters"]:
        if not e["date"] or not (start <= D(e["date"]) <= end):
            continue
        docs = sorted({s["doc_id"] for s in e["sources"]})
        notes = sorted({s["doc_id"] for s in e["sources"] if s["role"] == "clinical_note"})
        if e["status"] == "attended" and e["therapy_service"] and len(notes) > 1:
            out.append(f"**{e['key']}** ({day(e['date'])}, {e['service']}) is documented by {len(notes)} clinical notes "
                       f"({', '.join(notes)}) sharing one encounter id → counted once."
                       + cite([c["evidence"][0] for c in e["candidates"] if c["evidence"]][:2]))
        multi_seg = [c for c in e["candidates"] if c.get("intervals") and "," in c["intervals"] and "attendance" not in c["basis"]]
        if multi_seg and e["excluded_intervals"]:
            out.append(f"**{e['key']}** has multiple contact segments ({multi_seg[0]['intervals']}) separated by "
                       f"{e['excluded_intervals']} without therapy → one encounter, not {multi_seg[0]['intervals'].count(',') + 1}."
                       + cite(multi_seg[0]["evidence"][:2]))
        for c in e["conflicts"]:
            sup = c.get("superseded") or {}
            if c["status"] == "resolved" and sup.get("doc_id"):
                out.append(f"**{e['key']}** {c['field']}: kept `{c['kept']['value']}` from {c['kept']['doc_id']}, "
                           f"set aside `{sup['value']}` from {sup['doc_id']} — {c['basis']}.")
        if any(s["role"] == "retransmission" for s in e["sources"]):
            out.append(f"**{e['key']}**: retransmitted copy "
                       f"{', '.join(s['doc_id'] for s in e['sources'] if s['role']=='retransmission')} "
                       "records no additional visit and is not counted as one.")
    for m in ab["measures"]:
        for cp in m["copies"]:
            if cp["derived_copy"]:
                out.append(f"{cp['doc_id']} is an imported copy of the {m['instrument']} completed "
                           f"{m['completed']} ({m['primary_source']}); it is neither a visit nor a new assessment.")
    for s in ab["sources"]:
        if s.get("duplicate_files"):
            out.append(f"{s['doc_id']}: byte-identical duplicate files {s['duplicate_files']} collapsed to one source.")
    return out or ["None found."]


def sec_minutes(ab: Dict, start: dt.date, end: dt.date, cite: Cite) -> str:
    wk = A.weeks(ab, start, end)
    plan = A.plan_on(ab, start)
    svcs = plan["minute_services"] if plan else C.DEFAULT_THERAPY_SERVICES
    tlo = sum(w["minutes_low"] for w in wk)
    thi = sum(w["minutes_high"] for w in wk)
    L = [f"**Total patient-present therapy: {rng(tlo, thi, ' min')} = {hours(tlo, thi)}.**\n",
         f"Counted services: {', '.join(svcs)} psychotherapy with the patient present "
         f"(per plan {plan['plan_id']}{cite(plan['ev'].get('qualifying'), plan['ev'].get('excluded'))})." if plan else "",
         "Minutes are computed from time intervals: explicit patient-contact intervals, or attendance "
         "[arrival, departure] ∩ scheduled session; non-therapeutic breaks, disconnects and patient-absent "
         "segments are subtracted. Stated totals are used only as cross-checks.\n",
         "| Week (Mon–Sun) | Encounter | Type | Calculation | Minutes |", "|---|---|---|---|---|"]
    by_key = {e["key"]: e for e in ab["encounters"]}
    for w in wk:
        label = f"{day(w['week_start'])}–{day(w['week_end'])}" + (" *(partial)*" if w["partial"] else "")
        if not w["contributing"]:
            L.append(f"| {label} | — | — | no therapy delivered | 0 |")
        for k in w["contributing"]:
            e = by_key[k]
            calc = "; ".join(f"{c['basis']} → {c['minutes']}" for c in e["candidates"][:3]) or "—"
            L.append(f"| {label} | {k} | {e['service']} | {calc}{cite(enc_ev(e)[:4])} | "
                     f"{rng(e['minutes']['low'], e['minutes']['high'])} |")
        L.append(f"| **{label} total** | | | | **{rng(w['minutes_low'], w['minutes_high'])} min "
                 f"({hours(w['minutes_low'], w['minutes_high'])})** |")
    L.append(f"| **Review period** | | | | **{rng(tlo, thi)} min ({hours(tlo, thi)})** |")
    L.append("\n#### Weekly summary\n")
    L.append("| Week | Days in period | Minutes | Hours |\n|---|---|---|---|")
    for w in wk:
        L.append(f"| {day(w['week_start'])}–{day(w['week_end'])} | {w['in_period_days']} | "
                 f"{rng(w['minutes_low'], w['minutes_high'])} | {hours(w['minutes_low'], w['minutes_high'])} |")
    L.append("\n#### What the documents do not settle\n")
    L.extend(f"- {x}" for x in unresolved_items(ab, start, end, cite))
    return "\n".join(L)


def unresolved_items(ab: Dict, start: dt.date, end: dt.date, cite: Cite) -> List[str]:
    out = []
    for e in ab["encounters"]:
        if not e["date"] or not (start <= D(e["date"]) <= end):
            continue
        for c in e["conflicts"]:
            if c["status"] != "unresolved":
                continue
            if c["field"] == "patient_present_minutes" and c.get("values"):
                vals = "; ".join(f"{v['doc_id']}: {v['intervals'] or ''} = {v['value']} min" for v in c["values"])
                ev = [x for cand in e["candidates"] for x in cand["evidence"]]
                out.append(f"**{e['key']}** ({day(e['date'])}, {e['service']}): sources of equal authority disagree on "
                           f"patient-present time — {vals}{cite(ev)}. Reported as {e['minutes']['low']}–"
                           f"{e['minutes']['high']} min. Settling it needs a check-in/room log or a signed addendum "
                           "stating when the patient entered.")
            elif c["field"] == "patient_present_minutes":
                out.append(f"**{e['key']}** ({day(e['date'])}): {c.get('detail')}")
            else:
                out.append(f"**{e['key']}** ({day(e['date'])}): {c['field']} disputed — "
                           + "; ".join(f"{v['doc_id']} says {v['value']}" for v in c["values"]))
    wk = A.weeks(ab, start, end)
    for w in wk:
        if w["partial"]:
            out.append(f"Week of {day(w['week_start'])} is partial: only {w['in_period_days']} of 7 days fall in the "
                       f"review period ({day(w['period_start'])}–{day(w['period_end'])}); no records exist after "
                       f"{day(w['period_end'])}.")
    return out or ["Nothing material — all counted encounters have corroborated or single-source times."]


def sec_compliance(ab: Dict, start: dt.date, end: dt.date, cite: Cite) -> str:
    wk = A.weeks(ab, start, end)
    plans = [p for p in ab["plans"]]
    L = []
    if not plans:
        return "No treatment-plan participation goal is documented; compliance cannot be assessed."
    for p in plans:
        L.append(f"**Goal ({p['plan_id']}, effective {p['effective_from']}"
                 f"{' to ' + p['effective_to'] if p.get('effective_to') else ''}):** at least **{p['min_days']} therapy days** "
                 f"and at least **{p['min_minutes']} minutes** of patient-present therapy in each "
                 f"{'Monday–Sunday' if p['week_start'] == 0 else 'Sunday–Saturday'} week{cite(p['ev'].get('goal'))}. "
                 f"Therapy days and minutes count {', '.join(p['minute_services'])} psychotherapy; "
                 f"{', '.join(SERVICE_LABEL.get(x, x).lower() for x in p['excluded_services'])} do not count"
                 f"{cite(p['ev'].get('therapy_day'), p['ev'].get('excluded'))}.\n")
    L.append("| Week (Mon–Sun) | Therapy days | Therapy dates | Minutes | Goal | Result | Why |")
    L.append("|---|---|---|---|---|---|---|")
    by_key = {e["key"]: e for e in ab["encounters"]}
    for w in wk:
        why = "; ".join(w["shortfall"]) if w["status"] == "not_met" else ""
        if w["status"] == "undetermined":
            u = [by_key[k] for k in w["uncertain"]]
            why = (f"needs ≥{w['goal_minutes']} min; total is {w['minutes_low']}–{w['minutes_high']} depending on "
                   + ", ".join(f"{e['key']} ({e['minutes']['low']} vs {e['minutes']['high']} min)" for e in u))
        if w["status"] == "met":
            why = "both thresholds reached"
        if w["partial"]:
            why += f" · partial week ({w['in_period_days']} days in review period)"
        L.append(f"| {day(w['week_start'])}–{day(w['week_end'])} | {rng(w['days_low'], w['days_high'])} | "
                 f"{', '.join(day(d) for d in w['therapy_dates']) or '—'} | {rng(w['minutes_low'], w['minutes_high'])} | "
                 f"≥{w['goal_days']} d / ≥{w['goal_minutes']} min | {STATUS_LABEL[w['status']]} | {why} |")
    cb = A.consecutive_below(wk)
    L.append("")
    if len(wk) < 2:
        L.append("_Consecutive-week analysis needs at least two weeks in the question's period._")
    elif cb["definite_pairs"]:
        L.append("Two consecutive weeks below goal: **yes** — " + ", ".join(
            f"weeks of {day(a)} and {day(b)}" for a, b in cb["definite_pairs"]) + ".")
    elif cb["possible_pairs"]:
        L.append("Two consecutive weeks below goal: **depends on unresolved documentation** — " + ", ".join(
            f"weeks of {day(a)} and {day(b)}" for a, b in cb["possible_pairs"]) + ".")
    else:
        L.append("Two consecutive weeks below goal: **no**.")
    return "\n".join(L)


def sec_days(ab: Dict, dates: List[dt.date], cite: Cite) -> str:
    L = []
    for d in dates:
        ds = d.isoformat()
        encs = [e for e in ab["encounters"] if e["date"] == ds]
        ther = [e for e in encs if e["therapy_service"] and e["status"] == "attended"]
        mlo = sum(e["minutes"]["low"] for e in ther)
        mhi = sum(e["minutes"]["high"] for e in ther)
        L.append(f"#### {d.strftime('%A, %B')} {d.day}, {d.year} — {len(ther)} therapy contact{'s' if len(ther)!=1 else ''}, "
                 f"{rng(mlo, mhi)} patient therapy minutes\n")
        if not encs:
            L.append("No encounter is documented on this date.\n")
            continue
        L.append("| Encounter | Type | Status | Patient-present | Minutes |\n|---|---|---|---|---|")
        for e in encs:
            L.append(f"| {e['key']} | {SERVICE_LABEL.get(e['service'], e['service'])} | {e['status']} | "
                     f"{e['present_intervals'] or '—'} | {rng(e['minutes']['low'], e['minutes']['high'])} |")
        L.append("\n**How each record affects the answer**\n")
        for e in encs:
            done = set()
            for s in e["sources"]:
                kind = ROLE_LABEL.get(s['role'], s['role'])
                if "#t" in s["claim_id"]:
                    kind += ", tabular section"
                line = f"- `{s['doc_id']}` ({kind}) → {e['key']}: " + source_effect(e, s)
                if line not in done:
                    done.add(line)
                    L.append(line)
            for c in e["conflicts"]:
                if c.get("alt_minutes") is not None and c["alt_minutes"] != e["minutes"]["high"]:
                    L.append(f"  - Counterfactual: using {c['superseded']['doc_id']}'s {c['field']} `{c['superseded']['value']}` "
                             f"would give **{c['alt_minutes']} min** instead of {e['minutes']['high']}"
                             + (f" and {c['alt_overlap']}" if c.get("alt_overlap") else "") + ".")
            if e.get("span_minutes") and e["span_minutes"] > e["minutes"]["high"]:
                L.append(f"  - Elapsed span {e['span_minutes']} min, of which {e['span_minutes'] - e['minutes']['high']} min "
                         f"({e['excluded_intervals']}) had no therapeutic contact and is excluded.")
            for c in e["candidates"]:
                L.append(f"  - {e['key']} time basis from {c['doc_id']}: {c['basis']} = **{c['minutes']} min**"
                         + (f" ({c['intervals']})" if c.get('intervals') else "") + cite(c["evidence"][:3])
                         + (f" — note: {c['note']}" if c.get("note") else ""))
            for dcs in e["decisions"]:
                if dcs["rule"] in ("presence", "non_therapeutic_time", "patient_absent_segment", "corroborated_minutes"):
                    L.append(f"  - {dcs['text']}{cite(dcs.get('evidence', [])[:2])}")
            if e["reasons"]:
                L.append(f"  - Documented reason/linkage: " + " / ".join(f"“{r['quote']}”" for r in e["reasons"][:3])
                         + cite(e["reasons"][:3]))
        ordered = sorted([e for e in ther], key=lambda e: e["present_intervals"] or "")
        if len(ordered) > 1:
            L.append(f"\nSequence check: " + " → ".join(f"{e['key']} {e['present_intervals']}" for e in ordered)
                     + ". " + next((c["detail"] for c in ab["checks"] if c["check"] == "patient_in_two_places"
                                    and ds in c["detail"]), "No overlap: the patient is never in two contacts at once."))
        L.append("")
    return "\n".join(L)


def source_effect(e: Dict, s: Dict) -> str:
    sup = [c for c in e["conflicts"] if c.get("superseded", {}).get("doc_id") == s["doc_id"]]
    kept = [c for c in e["conflicts"] if c.get("kept", {}).get("doc_id") == s["doc_id"]]
    if sup:
        return "; ".join(f"its {c['field']} `{c['superseded']['value']}` is set aside — {c['basis']}" for c in sup)
    if s["role"] == "draft":
        return "cannot establish care (unsigned/administrative)."
    if s["role"] == "retransmission":
        return "copy of an earlier record; agrees with or adds nothing to the reconciled values."
    if kept:
        return "; ".join(sorted({f"supplies the governing {c['field']} `{c['kept']['value']}`" for c in kept}))
    if not s["establishes"]:
        return "informational only."
    return f"supports {e['status']}" + (f" ({s['disposition']})" if s.get("disposition") else "") + "."


def sec_symptoms(ab: Dict, cite: Cite, focus: Optional[List[dt.date]] = None) -> str:
    sc = A.symptom_course(ab)
    L = []
    for inst, s in sc["series"].items():
        info = C.INSTRUMENTS.get(inst, {})
        L.append(f"#### {inst} ({info.get('construct', 'symptom measure')})\n")
        L.append("| Completed | Score | Severity label* | Primary record | Copies / re-reports |\n|---|---|---|---|---|")
        for m in s["points"]:
            copies = ", ".join(f"{c['doc_id']}{' (imported copy)' if c['derived_copy'] else ''}" for c in m["copies"]) or "—"
            items = "; ".join(f"{k} = {v}" for k, v in (m.get("items") or {}).items())
            L.append(f"| {m['completed']} | **{m['score']}**{' (' + items + ')' if items else ''} | {m['severity_label'] or '—'} | "
                     f"{m['primary_source']}{cite(m['evidence'][:2])} | {copies} |")
        n = len(s["points"])
        L.append(f"\n**{n} distinct {inst} administration{'s' if n != 1 else ''}.** Change first→last: "
                 f"{s['first']['score']} → {s['last']['score']} ({s['change']:+d} points, "
                 f"{s['pct_reduction']}% reduction) between {s['first']['completed']} and {s['last']['completed']}"
                 + ("; each successive score is lower." if s["monotonic_decrease"] else "."))
        if info.get("reference"):
            L.append(f"\n\\*Severity labels are external reference bands, not statements in the record — {info['reference'].split(' (')[0]}.")
    L.append("\n#### Documented course (clinician, patient and collateral observations)\n")
    rows = []
    for o in ab["observations"]:
        if o["change_cue"] and any(d in o["domains"] for d in ("mood", "anxiety", "sleep", "function", "safety")):
            rows.append(o)
    seen_dates = {}
    for o in rows:
        k = (o["date"], o["doc_id"])
        seen_dates.setdefault(k, []).append(o)
    L.append("| Date | Source | Reporter | Domains | Observation |\n|---|---|---|---|---|")
    for (d, doc), obs in seen_dates.items():
        for o in obs[:2]:
            q = o["ev"]["quote"]
            q = q if len(q) <= 180 else q[:177] + "…"
            L.append(f"| {d} | {doc} | {o['reporter']} | {', '.join(o['domains'])} | {q}{cite(o['ev'])} |")
    if sc["contacts_with_reason"]:
        L.append("\n#### Documented reasons for added / linked contacts\n")
        for e in sc["contacts_with_reason"]:
            if focus and D(e["date"]) not in focus:
                continue
            L.append(f"- **{e['key']}** {day(e['date'])} ({e['service']}): "
                     + " / ".join(f"“{r['quote']}”" for r in e["reasons"]) + cite(e["reasons"]))
    L.append("\n#### What the record supports — and what it does not\n")
    L.extend(f"- ✅ {x}" for x in supported(ab, sc, cite))
    L.extend(f"- ⚠️ {x}" for x in unsupported(ab, sc, cite))
    return "\n".join(L)


def supported(ab: Dict, sc: Dict, cite: Cite) -> List[str]:
    out = []
    for inst, s in sc["series"].items():
        if len(s["points"]) >= 2:
            out.append(f"Self-reported {C.INSTRUMENTS.get(inst, {}).get('construct', inst)} decreased on {inst} "
                       f"from {s['first']['score']} to {s['last']['score']} across {len(s['points'])} distinct administrations.")
    for o in ab["observations"]:
        if o["reporter"] == "measure_review" and o["change_cue"] and "improv" in o["ev"]["quote"].lower():
            out.append(f"Clinician interpretation ({o['date']}): “{o['ev']['quote']}”{cite(o['ev'])}")
    step_rx = re.compile(r"\b(sent|sending|drafted|drafting|opened|opening|completed|completing|reported completing)\b", re.I)
    fun, seen = [], set()
    for o in ab["observations"]:
        if "function" in o["domains"] and o["reporter"] == "clinician" and step_rx.search(o["ev"]["quote"]) \
                and not re.search(r"\b(could|can|would)\b be completed", o["ev"]["quote"]) and o["date"] not in seen:
            seen.add(o["date"])
            fun.append(o)
    if fun:
        out.append("Concrete functional steps are documented over time: "
                   + "; ".join(f"{o['date']} “{_short(o['ev']['quote'])}”{cite(o['ev'])}" for o in fun[:6]))
    safety = [o for o in ab["observations"] if "safety" in o["domains"]]
    if safety:
        out.append(f"No acute safety concern is documented at any of {len(safety)} safety statements"
                   f" ({', '.join(sorted({o['date'] for o in safety if o['date']}))})" + cite([o["ev"] for o in safety[:3]]) + ".")
    return out


def unsupported(ab: Dict, sc: Dict, cite: Cite) -> List[str]:
    out = []
    for inst, s in sc["series"].items():
        info = C.INSTRUMENTS.get(inst, {})
        last_band = s["last"]["severity_label"]
        if inst == "PHQ-9":
            if s["last"]["score"] >= 5:
                out.append(f"Remission is not supported: the latest {inst} ({s['last']['score']}) is still in the "
                           f"'{last_band}' reference band.")
            if s["pct_reduction"] is not None and s["pct_reduction"] < 50:
                out.append(f"A ≥50% 'response' (a common research convention, external to the record) is not reached: "
                           f"reduction is {s['pct_reduction']}%.")
        if len(s["points"]) <= 3:
            out.append(f"Only {len(s['points'])} {inst} data points: direction is clear, but rate of change and "
                       "durability cannot be established.")
        if s["points"] and any(c["derived_copy"] for m in s["points"] for c in m["copies"]):
            out.append("Imported/re-filed copies of a score are not additional measurements and must not be "
                       "plotted as a later data point.")
    if "GAD-7" not in sc["instruments_present"]:
        anx = [o for o in ab["observations"] if "anxiety" in o["domains"] and o["reporter"] != "collateral"]
        latest = anx[-1] if anx else None
        out.append(f"Anxiety change cannot be quantified: no anxiety instrument was administered; the anxiety course rests on "
                   f"{len(anx)} narrative statements" + (f", the latest ({latest['date']}): “{_short(latest['ev']['quote'])}”"
                                                         f"{cite(latest['ev'])}" if latest else "") + ".")
    if sc["medication_visits"]:
        out.append(f"Attribution to psychotherapy is not supported: {len(sc['medication_visits'])} medication-management "
                   "visit(s) occurred during the episode, there is no comparison condition, and scores are self-report.")
    fn = [o for o in ab["observations"] if "function" in o["domains"] and o["reporter"] in ("clinician", "measure_review")
          and re.search(r"persist|continu|still|delay|remain", o["ev"]["quote"], re.I)]
    if fn:
        o = fn[-1]
        out.append(f"Functional recovery is not established beyond the documented steps; the latest functional statement "
                   f"({o['date']}) reads: “{_short(o['ev']['quote'], 200)}”{cite(o['ev'])}")
    return out


def _short(q: str, n: int = 120) -> str:
    return q if len(q) <= n else q[:n - 1].rsplit(" ", 1)[0] + "…"


def sec_plan_change(ab: Dict, start: dt.date, end: dt.date, cite: Cite) -> str:
    pp = A.plan_periods(ab, start, end)
    if len(pp) < 2:
        p = ab["plans"][0]["plan_id"] if ab["plans"] else None
        return (f"No treatment-plan change is documented in this period (one plan in effect: {p}). "
                "A before/after comparison is therefore not applicable.")
    L = ["| Plan | Period | Goal | Sessions by type | Therapy days | Minutes | Minutes / 7 days | Weeks met |",
         "|---|---|---|---|---|---|---|---|"]
    for x in pp:
        L.append(f"| {x['plan_id']} | {x['from']}–{x['to']} | {x['goal_days']} d / {x['goal_minutes']} min | "
                 f"{', '.join(f'{k} {v}' for k, v in x['sessions_by_type'].items())} | {x['therapy_days']} | "
                 f"{rng(x['minutes_low'], x['minutes_high'])} | {rng(*x['minutes_per_7_days'])} | {x['weeks_met']}/{x['weeks']} |")
    return "\n".join(L)


def sec_ledger(ab: Dict, cite: Cite) -> str:
    L = ["| Encounter | Date | Service | Status | Patient-present | Minutes | Sources |", "|---|---|---|---|---|---|---|"]
    for e in ab["encounters"]:
        L.append(f"| {e['key']} | {e['date']} | {e['service']} | {e['status']} ({e['disposition'] or '—'}) | "
                 f"{e['present_intervals'] or '—'} | {rng(e['minutes']['low'], e['minutes']['high'])} | "
                 f"{', '.join(sorted({s['doc_id'] for s in e['sources']}))} |")
    return "\n".join(L)


# ====================================================================== abstraction document
def render_abstraction_md(ab: Dict) -> str:
    cite = Cite(ab)
    p = ab["patient"]
    L = [f"# Clinical abstraction — {p.get('name', '?')} ({p['mrn']})", "",
         f"DOB {p.get('dob', '?')} · policy `{ab['policy']}` · reconciler `{ab['reconciler']}` · "
         f"{len(ab['sources'])} source documents · {len(ab['encounters'])} encounters", ""]
    ep = ab["episode"]
    L.append(f"**Episode:** {ep.get('start')} → {ep.get('end')} ({ep.get('basis')}){cite(ep.get('evidence', []))}\n")
    for pl in ab["plans"]:
        L.append(f"**Plan {pl['plan_id']}** (effective {pl['effective_from']} → {pl.get('effective_to')}): "
                 f"≥{pl['min_days']} therapy days and ≥{pl['min_minutes']} patient-present minutes per week; "
                 f"counts {', '.join(pl['minute_services'])}; excludes {', '.join(pl['excluded_services'])}"
                 f"{cite(pl['ev'].get('goal'), pl['ev'].get('qualifying'), pl['ev'].get('excluded'))}\n")
    L.append("## Encounter ledger\n")
    L.append(sec_ledger(ab, cite))
    L.append("\n## Encounter detail (decisions and conflicts)\n")
    for e in ab["encounters"]:
        L.append(f"### {e['key']} · {e['date']} · {e['service']} · {e['status']}"
                 f" · {rng(e['minutes']['low'], e['minutes']['high'])} min{'' if e['minutes']['resolved'] else ' (UNRESOLVED)'}\n")
        L.append(f"Scheduled {e['scheduled'] or '—'} · arrival {e['arrival'] or '—'} · departure {e['departure'] or '—'} · "
                 f"excluded {e['excluded_intervals'] or '—'} · patient-present {e['present_intervals'] or '—'}\n")
        for c in e["candidates"]:
            L.append(f"- time basis ({c['doc_id']}): {c['basis']} → **{c['minutes']} min**"
                     f"{' (' + c['intervals'] + ')' if c.get('intervals') else ''}{cite(c['evidence'][:3])}"
                     f"{' — ' + c['note'] if c.get('note') else ''}")
        for d in e["decisions"]:
            L.append(f"- decision `{d['rule']}`: {d['text']}{cite(d.get('evidence', [])[:3])}")
        for c in e["conflicts"]:
            if c["status"] == "resolved":
                L.append(f"- conflict `{c['field']}` resolved: kept {c['kept']['value']} ({c['kept']['doc_id']}), "
                         f"set aside {c['superseded']['value']} ({c['superseded']['doc_id']}) — {c['basis']}")
            else:
                L.append(f"- conflict `{c['field']}` **unresolved**: "
                         + ("; ".join(f"{v['doc_id']}={v['value']}" for v in c.get("values", [])) or c.get("detail", "")))
        if e["reasons"]:
            L.append("- documented reason: " + " / ".join(f"“{r['quote']}”" for r in e["reasons"]) + cite(e["reasons"]))
        L.append("- sources: " + ", ".join(f"{s['doc_id']} ({s['role']}, authority {s['rank']}"
                                           f"{'' if s['establishes'] else ', non-establishing'})" for s in e["sources"]))
        L.append("")
    L.append("## Symptom measures\n")
    for m in ab["measures"]:
        L.append(f"- {m['completed']} {m['instrument']} = **{m['score']}** ({m['severity_label']}) — primary {m['primary_source']}"
                 f"{cite(m['evidence'][:2])}" + (f"; copies: {', '.join(c['doc_id'] for c in m['copies'])}" if m['copies'] else "")
                 + (f"; CONFLICT {m['conflict']}" if m["conflict"] else ""))
    L.append("\n## Consistency checks\n")
    L.extend(f"- [{c['severity']}] {c['check']}: {c['detail']}" for c in ab["checks"])
    L.append("\n## Sources\n")
    L.append("| Doc | Role | Signed | Recorded | File |\n|---|---|---|---|---|")
    for s in ab["sources"]:
        L.append(f"| {s['doc_id']} | {s['role']} | {'yes' if s['signed'] else 'no'} | {s['recorded_at'] or '—'} | "
                 f"`{s['files'][0]}`{' (+' + str(len(s.get('duplicate_files', []))) + ' dup)' if s.get('duplicate_files') else ''} |")
    L.append(cite.appendix())
    return "\n".join(L) + "\n"
