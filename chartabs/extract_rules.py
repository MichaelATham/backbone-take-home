"""Deterministic extractor: document text -> span-cited claims.

Design notes
------------
* The extractor never decides what *happened*; it records what each document *claims*
  (e.g. "this roster says departure 11:30", "this note says patient contact 09:10–09:50").
  Deciding between claims is the reconciler's job, where the policy is explicit.
* Every emitted value carries an Evidence span (doc, line, char offsets, quote) that can be
  re-verified against the source text.
* Units of extraction are *blocks*: a whole narrative document, a dated section of a
  multi-encounter document, or a single table row.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Dict, List, Optional, Tuple

from . import config as C
from .textutil import (INTERVAL_RE, TIME, Clause, Evidence, Line, SourceText, clauses,
                       dominant_year, find_dates, to_min)

PATIENT_RX = re.compile(
    r"([A-Z][a-z'\-]+(?:\s+[A-Z][a-z'\-]+)+)\s*\|\s*DOB:?\s*(\d{4}-\d{2}-\d{2})\s*\|\s*MRN:?\s*([A-Z0-9][A-Z0-9\-]*[A-Z0-9])")
DOC_ID_RX = re.compile(r"Document ID:\s*([A-Za-z0-9\-_.]+)")
ENC_RX = re.compile(r"\b([A-Z]{2,4}-E\d+)\b")
APPT_RX = re.compile(r"\b([A-Z]{2,4}-A\d{1,4})\b(?!-)")
FORM_RX = re.compile(r"\b(?:form|source form)\s*:?\s*([A-Z]{2,4}-[A-Z]\d+)\b", re.I)
NON_SERVICE_DATE_LINE = re.compile(
    r"signed|received|export|prepared|produced|entered|indexed|creation time|posting date|notice entered|run \d", re.I)
SIGNED_RX = re.compile(r"\b(?:electronically )?signed\b", re.I)
UNSIGNED_RX = re.compile(r"\bunsigned\b|signature:\s*none|status:\s*draft", re.I)
MINUTES_RX = re.compile(r"\b(\d{1,3})\s*(?:minutes|min)\b", re.I)


def _rx(pattern: str, first: str) -> re.Pattern:
    return re.compile(pattern.replace("{first}", re.escape(first) if first else r"(?!x)x"), re.I)


class RuleExtractor:
    name = "rules"
    version = C.EXTRACTOR_VERSION

    def extract(self, doc_key: str, text: str, path: str = "") -> Dict:
        return _DocExtraction(doc_key, text, path).run()


class _DocExtraction:
    def __init__(self, doc_key: str, text: str, path: str):
        m = DOC_ID_RX.search(text)
        self.doc_id = m.group(1) if m else doc_key
        self.src = SourceText(self.doc_id, text)
        self.text = text
        self.path = path
        self.year = dominant_year(text)
        self.warnings: List[str] = []
        pm = PATIENT_RX.search(text)
        self.patient = None
        self.first = ""
        if pm:
            self.patient = {"name": pm.group(1), "dob": pm.group(2), "mrn": pm.group(3),
                            "ev": self.src.span(pm.start(), pm.end()).to_dict()}
            self.first = pm.group(1).split()[0]
        self.kind_rx = [(k, _rx(p, self.first)) for k, p in C.INTERVAL_KIND_CUES]
        self.disp_rx = [(k, _rx(p, self.first)) for k, p in C.DISPOSITION_CUES]
        self.full_rx = _rx(C.FULL_PRESENCE_CUE, self.first)
        self.present_min_rx = _rx(C.PRESENT_MINUTES_CUE, self.first)
        self.reason_rx = _rx(C.VISIT_REASON_CUE, self.first)

    # ------------------------------------------------------------------ doc level
    def title_area(self) -> List[Line]:
        body = [ln for ln in self.src.lines if ln.text.strip()
                and not DOC_ID_RX.search(ln.text) and "SYNTHETIC" not in ln.text]
        return body[:4]

    def role(self) -> str:
        title = " ".join(ln.text for ln in self.title_area())
        for role, pat in C.ROLE_BODY_CUES:
            if re.search(pat, self.text, re.I):
                return role
        for role, pat in C.ROLE_TITLE_CUES:
            if re.search(pat, title, re.I):
                return role
        return "clinical_note"

    def service_of(self, lines: List[Line], title_lines: Optional[List[Line]] = None) -> Tuple[Optional[str], Optional[Evidence]]:
        """Service type: title wins; otherwise the earliest service keyword in the block."""
        for ln in (title_lines or []):
            for name, rx in C.SERVICE_RX:
                m = rx.search(ln.text)
                if m:
                    return name, self.src.span(ln.start + m.start(), ln.start + m.end())
        best = None
        for ln in lines:
            for name, rx in C.SERVICE_RX:
                m = rx.search(ln.text)
                if m and (best is None or (ln.start + m.start()) < best[1]):
                    best = (name, ln.start + m.start(), ln.start + m.end())
        if best:
            return best[0], self.src.span(best[1], best[2])
        return None, None

    def signed(self) -> bool:
        return bool(SIGNED_RX.search(self.text)) and not UNSIGNED_RX.search(self.text)

    def recorded_at(self) -> Optional[str]:
        """Latest date on a signature/receipt/entry line — used only by the 'latest' ablation."""
        best = None
        for ln in self.src.lines:
            if NON_SERVICE_DATE_LINE.search(ln.text):
                for h in find_dates(ln.text, self.year):
                    tm = re.search(TIME, ln.text[h.end:h.end + 12])
                    stamp = f"{h.date.isoformat()}T{tm.group(0) if tm else '00:00'}"
                    best = max(best or stamp, stamp)
        return best

    # ------------------------------------------------------------------ blocks
    def split(self) -> Tuple[List[List[Line]], List[Tuple[List[str], List[Line]]]]:
        """Return (narrative blocks, tables). Tables: (header cells, row lines)."""
        lines = self.src.lines
        tables: List[Tuple[List[str], List[Line]]] = []
        in_table = set()
        i = 0
        while i < len(lines):
            cells = [c.strip() for c in lines[i].text.split("|")]
            if (len(cells) >= 3 and all(c and not re.search(r"[\d:]", c) for c in cells)):
                rows = []
                j = i + 1
                while j < len(lines):
                    rc = lines[j].text.split("|")
                    if len(rc) == len(cells) and re.search(r"\d", lines[j].text):
                        rows.append(lines[j])
                        j += 1
                    else:
                        break
                if rows:
                    tables.append((cells, rows))
                    in_table.update(range(i, j))
                    i = j
                    continue
            i += 1
        narrative = [ln for k, ln in enumerate(lines) if k not in in_table]
        # Split narrative where a line starts with a date and names an encounter id.
        starts = [k for k, ln in enumerate(narrative)
                  if ENC_RX.search(ln.text) and find_dates(ln.text, self.year)
                  and find_dates(ln.text, self.year)[0].start == 0]
        if len(starts) >= 2:
            blocks = [narrative[:starts[0]]] if starts[0] > 0 else []
            for a, b in zip(starts, starts[1:] + [len(narrative)]):
                blocks.append(narrative[a:b])
            header = blocks.pop(0) if starts[0] > 0 else []
            # trailing shared paragraph (e.g. "For both dates ...") applies to all blocks
            tail = []
            for ln in reversed(blocks[-1]):
                if ln.text.strip() and re.match(r"(?:for (?:both|all|each)|in (?:both|all))\b", ln.text.strip(), re.I):
                    tail.insert(0, ln)
            if tail:
                blocks = [b + [t for t in tail if t not in b] for b in blocks]
            self._header = header
            return blocks, tables
        self._header = []
        return [narrative], tables

    # ------------------------------------------------------------------ claims
    def block_date(self, lines: List[Line]) -> Tuple[Optional[str], Optional[Evidence]]:
        for ln in lines:
            if NON_SERVICE_DATE_LINE.search(ln.text) and not re.search(r"service date", ln.text, re.I):
                continue
            # blank out the date of birth so it is never read as a service date
            txt = re.sub(r"DOB:?\s*\d{4}-\d{2}-\d{2}", lambda m: " " * len(m.group(0)), ln.text)
            hits = find_dates(txt, self.year)
            if hits:
                h = hits[0]
                return h.date.isoformat(), self.src.span(ln.start + h.start, ln.start + h.end)
        return None, None

    def classify_interval(self, clause_text: str, left: str) -> str:
        for kind, rx in self.kind_rx:
            if rx.search(left) or (kind in ("break", "patient_absent") and rx.search(clause_text)):
                return kind
        return "encounter"

    def disposition(self, lines: List[Line]) -> Tuple[Optional[str], Optional[Evidence]]:
        cls = list(clauses(self.src, lines))
        for kind, rx in self.disp_rx:
            for cl in cls:
                if rx.search(cl.text):
                    # cite the whole clause, not just the cue word
                    return kind, self.src.span(cl.start, cl.start + len(cl.text))
        return None, None

    def narrative_claim(self, lines: List[Line], role: str, idx: int, title: List[Line]) -> Optional[Dict]:
        text = "\n".join(ln.text for ln in lines)
        enc = ENC_RX.search(text)
        appt = APPT_RX.search(text)
        date, date_ev = self.block_date(lines)
        service, service_ev = self.service_of(lines, title)
        claim: Dict = {
            "claim_id": f"{self.doc_id}#n{idx}",
            "source": "narrative",
            "encounter_id": enc.group(1) if enc else None,
            "appointment_id": appt.group(1) if appt else None,
            "date": date, "date_ev": date_ev.to_dict() if date_ev else None,
            "service": service, "service_ev": service_ev.to_dict() if service_ev else None,
            "intervals": [], "corrections": [], "reasons": [],
        }
        # --- intervals, classified by their clause
        for cl in clauses(self.src, lines):
            for m in INTERVAL_RE.finditer(cl.text):
                kind = self.classify_interval(cl.text, cl.text[:m.start()])
                a, b = m.group(1), m.group(2)
                if to_min(b) <= to_min(a):
                    continue
                claim["intervals"].append({
                    "kind": kind, "start": a, "end": b,
                    "ev": self.src.span(cl.start, cl.start + len(cl.text)).to_dict()})
            # --- stated patient-present minutes
            mm = MINUTES_RX.search(cl.text)
            if mm and not re.search(r"session interval|therapist session", cl.text, re.I):
                ctx = cl.text if self.present_min_rx.search(cl.text) else (
                    cl.line.text if self.present_min_rx.search(cl.line.text) and
                    not re.search(r"session interval|partner only", cl.line.text, re.I) else "")
                if ctx and "stated_present_minutes" not in claim:
                    claim["stated_present_minutes"] = {
                        "value": int(mm.group(1)),
                        "ev": self.src.span(cl.start, cl.start + len(cl.text)).to_dict()}
            # --- full-presence statements
            fm = self.full_rx.search(cl.text)
            if fm and "full_presence" not in claim:
                claim["full_presence"] = self.src.span(cl.start, cl.start + len(cl.text)).to_dict()
            # --- reasons for an added / unscheduled contact
            if self.reason_rx.search(cl.text):
                claim["reasons"].append(self.src.span(cl.start, cl.start + len(cl.text)).to_dict())
        # --- labelled attendance fields ("Patient arrival: 10:00 | Patient departure: 11:30")
        for field, pat in (("arrival", r"(?:patient |actual )?arriv\w*:\s*(" + TIME + ")"),
                           ("departure", r"(?:patient |actual )?depart\w*:\s*(" + TIME + ")"),
                           ("sched_start", r"scheduled (?:opening|start):\s*(" + TIME + ")"),
                           ("sched_end", r"scheduled (?:closing|end):\s*(" + TIME + ")")):
            for ln in lines:
                m = re.search(pat, ln.text, re.I)
                if m:
                    claim[field] = {"value": m.group(1),
                                    "ev": self.src.span(ln.start + m.start(), ln.start + m.end()).to_dict()}
                    break
        if "sched_start" in claim and "sched_end" in claim:
            claim["intervals"].append({"kind": "scheduled", "start": claim["sched_start"]["value"],
                                       "end": claim["sched_end"]["value"], "ev": claim["sched_start"]["ev"]})
        # --- explicit corrections ("departure ... is 11:15, replacing the original ... 11:30")
        for ln in lines:
            for m in re.finditer(rf"\b(arrival|departure)\b[^.]*?\b(?:is|to)\s+({TIME})[^.]*?\breplac\w*[^.]*?({TIME})", ln.text, re.I):
                claim["corrections"].append({
                    "field": m.group(1).lower(), "new": m.group(2), "old": m.group(3),
                    "ev": self.src.span(ln.start + m.start(), ln.start + m.end()).to_dict()})
            for m in re.finditer(rf"\b(arrival|departure)\b remains ({TIME})", ln.text, re.I):
                claim["corrections"].append({
                    "field": m.group(1).lower(), "new": m.group(2), "old": m.group(2), "confirm": True,
                    "ev": self.src.span(ln.start + m.start(), ln.start + m.end()).to_dict()})
        disp, disp_ev = self.disposition(lines)
        # a "Status:" label is a direct statement; prefer it to narrative cues
        for ln in lines:
            sm = re.search(r"\bstatus:\s*([A-Za-z][A-Za-z ,;\-]+)", ln.text, re.I)
            if sm and not re.search(r"final|draft|posted|signed", sm.group(1), re.I):
                d2, _ = self._disp_from_text(sm.group(1))
                if d2:
                    disp, disp_ev = d2, self.src.span(ln.start + sm.start(), ln.start + sm.end())
                    break
        if role == "draft":
            tm = re.search(r"template attendance text:\s*([^\n]+)", text, re.I)
            if tm:
                d2, _ = self._disp_from_text(tm.group(1))
                if d2:
                    i = self.text.find(tm.group(0))
                    disp, disp_ev = d2, self.src.span(i, i + len(tm.group(0)))
        claim["disposition"] = disp
        claim["disposition_ev"] = disp_ev.to_dict() if disp_ev else None
        if not (claim["encounter_id"] or claim["intervals"] or disp):
            return None
        return claim

    def _disp_from_text(self, s: str) -> Tuple[Optional[str], None]:
        for kind, rx in self.disp_rx:
            if rx.search(s):
                return kind, None
        return None, None

    def table_claims(self, header: List[str], rows: List[Line], role: str, ti: int) -> Tuple[List[Dict], List[Dict]]:
        cols = {}
        for i, h in enumerate(header):
            hl = h.lower()
            for key, pat in (("measure", r"measure|instrument"), ("result", r"result|score"),
                             ("form", r"form"), ("completed", r"date completed|completed"),
                             ("appointment", r"appointment id"), ("call", r"call"),
                             ("connected", r"connected"), ("ended", r"ended|disconnected"),
                             ("encounter", r"encounter"), ("date", r"date"),
                             ("service", r"service|appointment type|type"),
                             ("scheduled", r"scheduled|slot"), ("arrival", r"arriv"),
                             ("departure", r"depart"), ("status", r"status|disposition")):
                if key not in cols.values() and re.search(pat, hl):
                    cols[i] = key
                    break
        claims, measures = [], []
        # attestation / desk-note lines that start with a date annotate rows of that date
        notes: Dict[str, List[Line]] = {}
        for ln in self.src.lines:
            hits = find_dates(ln.text, self.year)
            if hits and hits[0].start == 0 and "|" not in ln.text:
                notes.setdefault(hits[0].date.isoformat(), []).append(ln)
        for r, ln in enumerate(rows):
            cells = [c.strip() for c in ln.text.split("|")]
            row = {cols[i]: cells[i] for i in cols if i < len(cells)}
            cell_off = []
            pos = 0
            for c in ln.text.split("|"):
                cell_off.append(ln.start + pos + (len(c) - len(c.lstrip())))
                pos += len(c) + 1
            ev = self.src.line_span(ln).to_dict()
            if "measure" in row:
                date_hits = find_dates(row.get("completed", ""), self.year)
                measures.append({
                    "instrument": row["measure"], "score": int(re.sub(r"\D", "", row.get("result", "")) or -1),
                    "completed": date_hits[0].date.isoformat() if date_hits else None,
                    "form_id": row.get("form") or None, "ev": ev})
                continue
            if "connected" in row:   # telehealth platform segments
                a = re.search(TIME, row["connected"])
                b = re.search(TIME, row.get("ended", ""))
                key = row.get("appointment") or "?"
                existing = next((c for c in claims if c.get("appointment_id") == key and c["source"] == "segments"), None)
                if existing is None:
                    dh = find_dates(row["connected"], self.year)
                    existing = {"claim_id": f"{self.doc_id}#t{ti}s{len(claims)}", "source": "segments",
                                "encounter_id": None, "appointment_id": key,
                                "date": dh[0].date.isoformat() if dh else None, "date_ev": ev,
                                "service": None, "intervals": [], "corrections": [], "reasons": [],
                                "disposition": "attended", "disposition_ev": ev}
                    claims.append(existing)
                if a and b:
                    existing["intervals"].append({"kind": "patient_present", "start": a.group(0),
                                                  "end": b.group(0), "ev": ev})
                continue
            dh = find_dates(row.get("date", ""), self.year)
            date = dh[0].date.isoformat() if dh else None
            svc = None
            if row.get("service"):
                for name, rx in C.SERVICE_RX:
                    if rx.search(row["service"]):
                        svc = name
                        break
                if svc is None and re.search(r"therapy|psychotherapy", row["service"], re.I):
                    svc = "individual" if re.search(r"individual", row["service"], re.I) else None
            disp, _ = self._disp_from_text(row.get("status", ""))
            claim = {"claim_id": f"{self.doc_id}#t{ti}r{r}", "source": "table_row",
                     "encounter_id": (ENC_RX.search(row.get("encounter", "")) or [None, None])[1] if row.get("encounter") else None,
                     "appointment_id": None, "date": date, "date_ev": ev,
                     "service": svc, "service_ev": ev if svc else None,
                     "intervals": [], "corrections": [], "reasons": [],
                     "disposition": disp, "disposition_ev": ev if disp else None, "row_ev": ev}
            sched = INTERVAL_RE.search(row.get("scheduled", ""))
            if sched:
                claim["intervals"].append({"kind": "scheduled", "start": sched.group(1), "end": sched.group(2), "ev": ev})
            for field in ("arrival", "departure"):
                tm = re.search(TIME, row.get(field, ""))
                if tm:
                    claim[field] = {"value": tm.group(0), "ev": ev}
            # attach dated attestation / desk notes
            att = notes.get(date or "", [])
            if att:
                claim["notes"] = [self.src.line_span(a).to_dict() for a in att]
                claim["row_signed"] = any(SIGNED_RX.search(a.text) for a in att)
            claims.append(claim)
        return claims, measures

    # ------------------------------------------------------------------ measures / plan / obs
    def narrative_measures(self) -> List[Dict]:
        out = []
        im = C.INSTRUMENT_RX.search(self.text)
        if not im:
            return out
        instrument = im.group(1)
        sm = re.search(r"(?:total score|PHQ-9 total|GAD-7 total|total)\s*:?\s*(\d{1,2})\b", self.text, re.I)
        if not sm:
            return out
        completed, cev = None, None
        for ln in self.src.lines:
            if re.search(r"complet", ln.text, re.I) and not re.search(r"date completed", ln.text, re.I):
                hits = find_dates(ln.text, self.year)
                if hits:
                    completed = hits[0].date.isoformat()
                    cev = self.src.span(ln.start + hits[0].start, ln.start + hits[0].end).to_dict()
                    break
        form = FORM_RX.search(self.text)
        items = {f"item {m.group(1)}": int(m.group(2))
                 for m in re.finditer(r"\bitem (\d{1,2}):\s*(\d)\b", self.text, re.I)}
        out.append({"instrument": instrument, "score": int(sm.group(1)), "completed": completed,
                    "completed_ev": cev, "form_id": form.group(1) if form else None, "items": items,
                    "ev": self.src.span(sm.start(), sm.end()).to_dict()})
        return out

    def plans(self) -> List[Dict]:
        days = re.search(r"at least (\d+) therapy days", self.text, re.I)
        mins = re.search(r"at least (\d+) minutes", self.text, re.I)
        if not (days or mins):
            return []
        wk = re.search(r"each (Monday|Sunday)[–\-](Sunday|Saturday) week", self.text, re.I)
        week_start = 6 if wk and wk.group(1).lower() == "sunday" else 0
        goal_sentence = None
        for cl in clauses(self.src):
            if days and cl.start <= days.start() < cl.start + len(cl.text) + 1:
                goal_sentence = self.src.span(cl.start, cl.start + len(cl.text)).to_dict()

        def services_in(pattern: str) -> Tuple[List[str], Optional[Dict]]:
            for cl in clauses(self.src):
                if re.search(pattern, cl.text, re.I):
                    found = [n for n, rx in C.SERVICE_RX if rx.search(cl.text)]
                    return found, self.src.span(cl.start, cl.start + len(cl.text)).to_dict()
            return [], None

        day_svcs, day_ev = services_in(r"therapy day is")
        q_svcs, q_ev = services_in(r"(?<!not )contribute to the minute goal")
        x_svcs, x_ev = services_in(r"do not contribute|does not contribute|excluded")
        ep = re.search(r"episode dates?:\s*(.+)", self.text, re.I)
        ep_dates = find_dates(ep.group(1), self.year) if ep else []
        eff = re.search(r"effective\s+(?:from\s+|date:?\s*)?(.{0,30})", self.text, re.I)
        eff_dates = find_dates(eff.group(1), self.year) if eff else []
        signed_dates = [h for ln in self.src.lines if SIGNED_RX.search(ln.text)
                        for h in find_dates(ln.text, self.year)]
        effective_from = (eff_dates[0].date if eff_dates else
                          ep_dates[0].date if ep_dates else
                          signed_dates[0].date if signed_dates else None)
        return [{
            "plan_id": self.doc_id,
            "min_days": int(days.group(1)) if days else None,
            "min_minutes": int(mins.group(1)) if mins else None,
            "week_start": week_start,
            "therapy_day_services": [s for s in day_svcs if s in C.DEFAULT_THERAPY_SERVICES] or C.DEFAULT_THERAPY_SERVICES,
            "minute_services": [s for s in q_svcs if s in C.DEFAULT_THERAPY_SERVICES] or C.DEFAULT_THERAPY_SERVICES,
            "excluded_services": x_svcs,
            "patient_present_only": bool(re.search(r"patient-present", self.text, re.I)),
            "effective_from": effective_from.isoformat() if effective_from else None,
            "episode_start": ep_dates[0].date.isoformat() if ep_dates else None,
            "episode_end": ep_dates[1].date.isoformat() if len(ep_dates) > 1 else None,
            "signed": self.signed(),
            "ev": {"goal": goal_sentence, "therapy_day": day_ev, "qualifying": q_ev, "excluded": x_ev,
                   "episode": self.src.span(ep.start(), ep.end()).to_dict() if ep else None},
        }]

    def observations(self, date: Optional[str], role: str, service: Optional[str], patient_present: bool) -> List[Dict]:
        out = []
        reporter = ("collateral" if service == "collateral" else
                    "measure_review" if role == "measure" else
                    "clinician" if role == "clinical_note" else role)
        if role not in ("clinical_note", "measure") or service in ("care_coordination",):
            return out
        who = re.compile(rf"\b(?:{re.escape(self.first)}|the patient|they|their|patient)\b", re.I) if self.first else re.compile(r"patient", re.I)
        for cl in clauses(self.src):
            if len(cl.text) < 25 or INTERVAL_RE.search(cl.text) or "|" in cl.text:
                continue
            doms = [d for d, p in C.OBS_DOMAINS.items() if re.search(p, cl.text, re.I)]
            # in a patient's own note an unattributed clinical statement is about the patient;
            # in collateral notes require the patient to be named
            if not who.search(cl.text) and (service == "collateral" or doms != ["safety"]):
                continue
            if not doms:
                continue
            out.append({"date": date, "domains": doms, "reporter": reporter,
                        "change_cue": bool(re.search(C.CHANGE_CUES, cl.text, re.I)),
                        "ev": self.src.span(cl.start, cl.start + len(cl.text)).to_dict()})
        return out

    # ------------------------------------------------------------------ main
    def run(self) -> Dict:
        role = self.role()
        title = self.title_area()
        blocks, tables = self.split()
        claims: List[Dict] = []
        measures: List[Dict] = []
        if role not in ("plan", "authorization"):
            table_encs = set()
            for ti, (hdr, rows) in enumerate(tables):
                tc, tm = self.table_claims(hdr, rows, role, ti)
                claims.extend(tc)
                measures.extend(tm)
                table_encs.update(c["encounter_id"] for c in tc if c.get("encounter_id"))
            header_text = " ".join(l.text for l in title)
            for i, blk in enumerate(blocks):
                if role == "measure" and not ENC_RX.search("\n".join(l.text for l in blk)):
                    continue
                # In a tabular register the surrounding prose annotates rows (attached as
                # row notes); it is only a separate claim if the title names an encounter.
                if table_encs and len(blocks) == 1 and not ENC_RX.search(header_text):
                    continue
                c = self.narrative_claim(blk, role, i, title if len(blocks) == 1 else blk[:1])
                if c:
                    claims.insert(i, c)
        if role in ("measure", "clinical_note") and not any(t for t in tables if "measure" in " ".join(t[0]).lower()):
            measures.extend(self.narrative_measures())
        derived = bool(re.search(r"\bcopied\b|\bimport|no newly completed|re-?entered from", self.text, re.I))
        for m in measures:
            m["derived_copy"] = derived
        # link appointment ids to encounter ids stated in the same document
        links = {}
        for ln in self.src.lines:
            e, a = ENC_RX.search(ln.text), APPT_RX.search(ln.text)
            if e and a:
                links[a.group(1)] = e.group(1)
        for c in claims:
            if not c.get("encounter_id") and c.get("appointment_id") in links:
                c["encounter_id"] = links[c["appointment_id"]]
            if c.get("date") is None and claims and claims[0].get("date"):
                c["date"] = claims[0]["date"]
            c["role"] = role
        primary = claims[0] if claims else {}
        obs = self.observations(primary.get("date") or (measures[0]["completed"] if measures else None),
                                role, primary.get("service"),
                                primary.get("disposition") in C.PRESENT_DISPOSITIONS)
        if not self.patient:
            self.warnings.append("no patient identifier found")
        return {
            "doc": {"doc_id": self.doc_id, "path": self.path, "role": role, "signed": self.signed(),
                    "title": " | ".join(l.text.strip() for l in title[:2]),
                    "patient": self.patient, "recorded_at": self.recorded_at(),
                    "encounter_ids": sorted(set(ENC_RX.findall(self.text))),
                    "appointment_links": links},
            "claims": claims, "measures": measures, "plans": self.plans() if role == "plan" else [],
            "observations": obs, "warnings": self.warnings,
        }
