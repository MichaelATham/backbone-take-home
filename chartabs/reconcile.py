"""Reconciliation: per-document claims -> one auditable abstraction per patient.

Resolution policy ("authority", default)
---------------------------------------
1. Claims are grouped by encounter (encounter id; appointment ids are linked to encounter
   ids wherever any document states both; otherwise date+service+start time).
2. Each claim carries the authority of its source role (config.RANK). Signed corrections
   outrank the original record *for the fields they correct*; retransmitted copies and
   unsigned drafts/charges never establish care — they can only raise conflicts.
3. Fields are resolved independently (presence, arrival, departure, service, date).
   A later document does not win because it is later; equal-authority disagreements are
   left **unresolved** and carried as a range.
4. Patient-present minutes are computed from intervals, never copied from a stated total:
      explicit patient-contact intervals, or [arrival, departure] ∩ scheduled session,
      minus non-therapeutic breaks / disconnects / patient-absent segments.
   Each independent source yields a *candidate*; agreeing candidates confirm each other,
   disagreeing ones produce a [low, high] range plus an explicit conflict.

The "latest" policy (latest-recorded document wins every field, all documents trusted)
exists only as an ablation to show why the authority policy matters.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from . import config as C
from .textutil import fmt_ivs, fmt_min, intersect, normalize, overlap, subtract, to_min, total

POLICIES = ("authority", "latest")


def _ivs(claim: Dict, kinds) -> List[Tuple[int, int]]:
    return [(to_min(i["start"]), to_min(i["end"])) for i in claim.get("intervals", []) if i["kind"] in kinds]


def _ev(*evs) -> List[Dict]:
    out, seen = [], set()
    for e in evs:
        if not e:
            continue
        for x in (e if isinstance(e, list) else [e]):
            if x and (x["doc_id"], x["start"]) not in seen:
                seen.add((x["doc_id"], x["start"]))
                out.append(x)
    return out


def claim_rank(claim: Dict, doc: Dict) -> int:
    role = claim["role"]
    rank = C.RANK.get(role, 50)
    if role == "clinical_note" and not doc.get("signed"):
        rank = 40       # unsigned clinical text: informative, not authoritative
    return rank


class PatientReconciler:
    def __init__(self, mrn: str, docs: List[Dict], policy: str = "authority"):
        assert policy in POLICIES
        self.mrn = mrn
        self.docs = docs            # [{sha, paths, extraction}]
        self.policy = policy
        self.by_doc = {d["extraction"]["doc"]["doc_id"]: d for d in docs}
        self.checks: List[Dict] = []

    # ------------------------------------------------------------------ helpers
    def recorded(self, claim: Dict) -> str:
        return self.by_doc[claim["doc_id"]]["extraction"]["doc"].get("recorded_at") or ""

    def order(self, claims: List[Dict]) -> List[Dict]:
        if self.policy == "latest":
            return sorted(claims, key=lambda c: self.recorded(c), reverse=True)
        return sorted(claims, key=lambda c: (-c["rank"], self.recorded(c)))

    def establishing(self, claims: List[Dict]) -> List[Dict]:
        if self.policy == "latest":
            return claims
        return [c for c in claims if c["rank"] >= C.MIN_RANK_TO_ESTABLISH]

    # ------------------------------------------------------------------ main
    def run(self) -> Dict:
        sources, patient = self._sources()
        claims = self._claims()
        groups = self._group(claims)
        encounters = [self._resolve(k, cs) for k, cs in groups.items()]
        encounters.sort(key=lambda e: (e["date"] or "9999", e["first_start"] or 9999, e["key"]))
        for e in encounters:
            e.pop("first_start", None)
        self._overlap_check(encounters)
        plans = self._plans()
        measures = self._measures()
        observations = self._observations()
        episode = self._episode(plans)
        return {
            "schema": "chartabs.patient/1",
            "policy": self.policy,
            "reconciler": C.RECONCILER_VERSION,
            "patient": patient,
            "episode": episode,
            "plans": plans,
            "encounters": encounters,
            "measures": measures,
            "observations": observations,
            "sources": sources,
            "checks": self.checks,
        }

    # ------------------------------------------------------------------ sources
    def _sources(self) -> Tuple[List[Dict], Dict]:
        out, patient = [], {"mrn": self.mrn}
        seen_ids: Dict[str, str] = {}
        for d in sorted(self.docs, key=lambda d: d["extraction"]["doc"]["doc_id"]):
            doc = d["extraction"]["doc"]
            if doc.get("patient"):
                patient.update({k: doc["patient"][k] for k in ("name", "dob", "mrn")})
            if doc["doc_id"] in seen_ids and seen_ids[doc["doc_id"]] != d["sha"]:
                self.checks.append({"check": "document_id_collision", "severity": "warn",
                                    "detail": f"{doc['doc_id']} appears with different content; both versions kept as separate sources"})
            seen_ids[doc["doc_id"]] = d["sha"]
            src = {"doc_id": doc["doc_id"], "role": doc["role"], "signed": doc["signed"],
                   "title": doc.get("title"), "recorded_at": doc.get("recorded_at"),
                   "files": d["paths"], "sha256": d["sha"][:16]}
            if len(d["paths"]) > 1:
                src["duplicate_files"] = d["paths"][1:]
                self.checks.append({"check": "duplicate_file", "severity": "info",
                                    "detail": f"{doc['doc_id']}: {len(d['paths'])} byte-identical files collapsed to one source",
                                    "files": d["paths"]})
            out.append(src)
        return out, patient

    def _claims(self) -> List[Dict]:
        links: Dict[str, str] = {}
        for d in self.docs:
            links.update(d["extraction"]["doc"].get("appointment_links", {}))
        out = []
        for d in self.docs:
            ext = d["extraction"]
            for c in ext["claims"]:
                c = dict(c)
                c["doc_id"] = ext["doc"]["doc_id"]
                c["rank"] = claim_rank(c, ext["doc"])
                if c.get("row_signed") is False and c["role"] == "attendance":
                    c["rank"] = min(c["rank"], 70)
                if not c.get("encounter_id") and c.get("appointment_id") in links:
                    c["encounter_id"] = links[c["appointment_id"]]
                out.append(c)
        return out

    @staticmethod
    def _is_reference(c: Dict) -> bool:
        """A mention of a contact (e.g. 'arranged a same-day individual meeting') with no
        encounter id, no times, no arrival/departure and no attendance statement. It is
        context for an encounter documented elsewhere, never an encounter of its own."""
        return not (c.get("encounter_id") or c.get("disposition") or c.get("intervals")
                    or c.get("arrival") or c.get("departure") or c.get("stated_present_minutes"))

    def _group(self, claims: List[Dict]) -> Dict[str, List[Dict]]:
        groups: Dict[str, List[Dict]] = defaultdict(list)
        refs = [c for c in claims if self._is_reference(c)]
        claims = [c for c in claims if not self._is_reference(c)]
        for c in claims:
            if c.get("encounter_id"):
                key = c["encounter_id"]
            elif c.get("date"):
                starts = [i["start"] for i in c["intervals"]]
                key = f"{c['date']}|{c.get('service') or '?'}|{min(starts) if starts else '?'}"
            else:
                self.checks.append({"check": "unplaced_claim", "severity": "warn",
                                    "detail": f"{c['claim_id']}: no encounter id or date; not used"})
                continue
            groups[key].append(c)
        for c in refs:
            match = [k for k, cs in groups.items()
                     if any(x.get("date") == c.get("date") for x in cs)
                     and (c.get("service") is None or any(x.get("service") == c.get("service") for x in cs))]
            if len(match) == 1:
                c = dict(c, rank=min(c["rank"], C.MIN_RANK_TO_ESTABLISH - 1), reference=True)
                groups[match[0]].append(c)       # contributes context (e.g. reason), not evidence of care
            else:
                self.checks.append({"check": "unlinked_reference", "severity": "info",
                                    "detail": f"{c['claim_id']}: mention of a {c.get('service') or 'contact'} on "
                                              f"{c.get('date')} matches {len(match)} documented encounters; not counted"})
        return groups

    # ------------------------------------------------------------------ encounter
    def _pick(self, claims: List[Dict], getter, label: str, decisions: List[Dict], conflicts: List[Dict]):
        """Resolve one field: highest authority wins; equal-authority disagreement -> conflict."""
        cands = [(c, getter(c)) for c in self.order(self.establishing(claims)) if getter(c) is not None]
        if not cands:
            return None, None
        win_c, win_v = cands[0]
        top = [(c, v) for c, v in cands if (c["rank"] == win_c["rank"] if self.policy == "authority" else c is win_c)]
        disagree_top = sorted({json.dumps(v) for _, v in top}) if len(top) > 1 else []
        if len(disagree_top) > 1:
            conflicts.append({"field": label, "status": "unresolved",
                              "values": [{"value": v, "doc_id": c["doc_id"], "role": c["role"]} for c, v in top]})
            return win_v, "unresolved"
        losers = [(c, v) for c, v in cands[1:] if v != win_v]
        lowrank = [(c, getter(c)) for c in claims if c not in self.establishing(claims) and getter(c) not in (None, win_v)]
        for c, v in losers + lowrank:
            conflicts.append({"field": label, "status": "resolved",
                              "kept": {"value": win_v, "doc_id": win_c["doc_id"], "role": win_c["role"]},
                              "superseded": {"value": v, "doc_id": c["doc_id"], "role": c["role"]},
                              "basis": self._basis(win_c, c)})
        return win_v, win_c

    def _basis(self, win: Dict, lose: Dict) -> str:
        if self.policy == "latest":
            return "latest-recorded document wins (ablation policy)"
        if lose["role"] == "retransmission":
            return (f"{lose['doc_id']} is a retransmitted copy of an earlier record, not independent evidence; "
                    f"it cannot override {win['doc_id']} ({win['role']})")
        if lose["role"] == "draft":
            return f"{lose['doc_id']} is an unsigned template/administrative extract; it cannot establish care"
        if win["role"] == "correction":
            return f"signed correction {win['doc_id']} explicitly replaces this value"
        return f"{win['role']} (authority {win['rank']}) outranks {lose['role']} (authority {lose['rank']})"

    def _resolve(self, key: str, claims: List[Dict]) -> Dict:
        decisions: List[Dict] = []
        conflicts: List[Dict] = []
        est = self.establishing(claims)

        date, _ = self._pick(claims, lambda c: c.get("date"), "date", decisions, conflicts)
        service, _ = self._pick(claims, lambda c: c.get("service"), "service", decisions, conflicts)

        # ---- presence
        def presence(c):
            d = c.get("disposition")
            if d is None:
                # documented patient-contact time is itself a statement of presence
                return "present" if _ivs(c, ("patient_present",)) else None
            return "present" if d in C.PRESENT_DISPOSITIONS else "absent"
        pres, pres_src = self._pick(claims, presence, "patient_presence", decisions, conflicts)
        disp_claim = pres_src if isinstance(pres_src, dict) else None
        disposition = disp_claim.get("disposition") if disp_claim else None
        if pres_src == "unresolved":
            status = "unresolved"
        elif pres == "present":
            status = "attended"
        elif pres == "absent":
            status = "not_attended"
        else:
            status = "unresolved"
            decisions.append({"rule": "no_presence_statement",
                              "text": "No source states whether the patient was present."})
        if disp_claim:
            decisions.append({"rule": "presence", "text": f"Presence = {pres} ({disposition}) per {disp_claim['doc_id']} ({disp_claim['role']}).",
                              "evidence": _ev(disp_claim.get("disposition_ev"), disp_claim.get("notes"))})

        # ---- attendance fields, with corrections applied
        def field_getter(name):
            def g(c):
                for corr in c.get("corrections", []):
                    if corr["field"] == name:
                        return corr["new"]
                return c[name]["value"] if name in c else None
            return g
        arrival, arr_src = self._pick(claims, field_getter("arrival"), "arrival", decisions, conflicts)
        departure, dep_src = self._pick(claims, field_getter("departure"), "departure", decisions, conflicts)

        sched_claims = [c for c in self.order(est) if _ivs(c, ("scheduled",))]
        sched = normalize(_ivs(sched_claims[0], ("scheduled",)))[0] if sched_claims else None
        breaks = normalize([iv for c in est for iv in _ivs(c, ("break",))])
        absent_ivs = normalize([iv for c in est for iv in _ivs(c, ("patient_absent",))])
        excluded = normalize(breaks + absent_ivs)
        if breaks:
            decisions.append({"rule": "non_therapeutic_time",
                              "text": f"Non-therapeutic interval(s) {fmt_ivs(breaks)} excluded from patient minutes.",
                              "evidence": _ev([i["ev"] for c in est for i in c["intervals"] if i["kind"] == "break"])})
        if absent_ivs:
            decisions.append({"rule": "patient_absent_segment",
                              "text": f"Segment(s) {fmt_ivs(absent_ivs)} without the patient excluded.",
                              "evidence": _ev([i["ev"] for c in est for i in c["intervals"] if i["kind"] == "patient_absent"])})

        # ---- minute candidates, one per independent source
        cands: List[Dict] = []
        for c in self.order(est):
            pres_iv = _ivs(c, ("patient_present",))
            enc_iv = _ivs(c, ("encounter",))
            if pres_iv:
                ivs = subtract(normalize(pres_iv), excluded)
                basis = ("platform connection log segments" if c.get("source") == "segments"
                         else "explicit patient-contact interval(s)")
                ev = _ev([i["ev"] for i in c["intervals"] if i["kind"] == "patient_present"])
            elif c.get("full_presence") and enc_iv:
                ivs = subtract(normalize(enc_iv), excluded)
                basis = "documented interval + statement that the patient was present throughout"
                ev = _ev([i["ev"] for i in c["intervals"] if i["kind"] == "encounter"], c["full_presence"])
            elif c.get("stated_present_minutes") and presence(c) != "absent":
                cands.append({"minutes": c["stated_present_minutes"]["value"], "intervals": None,
                              "basis": "stated patient-present minutes (no interval)", "doc_id": c["doc_id"],
                              "claim_id": c["claim_id"], "evidence": _ev(c["stated_present_minutes"]["ev"])})
                continue
            else:
                continue
            cand = {"minutes": total(ivs), "intervals": fmt_ivs(ivs), "_ivs": ivs, "basis": basis,
                    "doc_id": c["doc_id"], "claim_id": c["claim_id"], "evidence": ev}
            stated = c.get("stated_present_minutes")
            if stated and stated["value"] != cand["minutes"]:
                cand["note"] = f"source states {stated['value']} min; interval arithmetic gives {cand['minutes']} min"
            cands.append(cand)
        if arrival and departure and to_min(departure) > to_min(arrival):
            window = [(to_min(arrival), to_min(departure))]
            if sched:
                window = intersect(window, sched)
            ivs = subtract(window, excluded)
            src_docs = sorted({x["doc_id"] for x in (arr_src, dep_src) if isinstance(x, dict)})
            ev = []
            for c in claims:
                if c["doc_id"] in src_docs:
                    for f in ("arrival", "departure"):
                        if f in c:
                            ev.append(c[f]["ev"])
                    ev += [x["ev"] for x in c.get("corrections", [])]
            cands.append({"minutes": total(ivs), "intervals": fmt_ivs(ivs), "_ivs": ivs,
                          "basis": f"attendance: arrival {arrival}, departure {departure}"
                                   + (f" ∩ scheduled {fmt_ivs([sched])}" if sched else "")
                                   + (f" − excluded {fmt_ivs(excluded)}" if excluded else ""),
                          "doc_id": "+".join(src_docs), "claim_id": None, "evidence": _ev(ev)})

        # ---- minutes
        minutes = {"low": 0, "high": 0, "resolved": True}
        chosen_ivs: List[Tuple[int, int]] = []
        if status == "attended" or status == "unresolved":
            vals = sorted({c["minutes"] for c in cands})
            if vals:
                lo, hi = vals[0], vals[-1]
                if self.policy == "latest":
                    lo = hi = cands[0]["minutes"]
                minutes = {"low": lo, "high": hi, "resolved": lo == hi}
                chosen_ivs = next((c["_ivs"] for c in cands if c.get("_ivs")), [])
                if lo != hi:
                    conflicts.append({"field": "patient_present_minutes", "status": "unresolved",
                                      "values": [{"value": c["minutes"], "doc_id": c["doc_id"], "basis": c["basis"],
                                                  "intervals": c["intervals"]} for c in cands]})
                elif len(cands) > 1:
                    decisions.append({"rule": "corroborated_minutes",
                                      "text": f"{len(cands)} independent bases agree on {lo} min: "
                                              + "; ".join(f"{c['doc_id']} ({c['basis']})" for c in cands)})
            else:
                full = subtract([sched], excluded) if sched else []
                hi = total(full) if full else 0
                if self.policy == "latest" and status == "attended":
                    minutes = {"low": hi, "high": hi, "resolved": True}
                    chosen_ivs = full
                    decisions.append({"rule": "assumed_full_session",
                                      "text": "No patient-specific time; naive policy assumes the full scheduled session."})
                else:
                    minutes = {"low": 0, "high": hi, "resolved": False}
                    conflicts.append({"field": "patient_present_minutes", "status": "unresolved",
                                      "values": [], "detail": "Presence documented but no patient-specific time; "
                                                             f"bounded by the scheduled session ({hi} min)."})
        if status == "unresolved":
            minutes["low"] = 0
            minutes["resolved"] = False

        # counterfactuals: what a superseded arrival/departure would have produced
        for cf in conflicts:
            if cf["status"] == "resolved" and cf["field"] in ("arrival", "departure") and arrival and departure:
                a = cf["superseded"]["value"] if cf["field"] == "arrival" else arrival
                b = cf["superseded"]["value"] if cf["field"] == "departure" else departure
                w = [(to_min(a), to_min(b))]
                if sched:
                    w = intersect(w, sched)
                alt = subtract(w, excluded)
                cf["alt_minutes"] = total(alt)
                cf["_alt_ivs"] = alt
        span = (max(b for _, b in chosen_ivs) - min(a for a, _ in chosen_ivs)) if chosen_ivs else None

        therapy = service in C.DEFAULT_THERAPY_SERVICES
        reasons = _ev([r for c in claims for r in c.get("reasons", [])])
        first = min((iv[0] for iv in chosen_ivs), default=(sched[0] if sched else None))
        return {
            "key": key,
            "encounter_id": key if not "|" in key else None,
            "date": date,
            "service": service,
            "therapy_service": therapy,
            "status": status,
            "disposition": disposition,
            "minutes": minutes,
            "present_intervals": (" or ".join(sorted({f"{c['intervals']} ({c['doc_id']})" for c in cands if c.get("intervals")}))
                                  if not minutes["resolved"] and len({c["minutes"] for c in cands}) > 1
                                  else fmt_ivs(chosen_ivs) if chosen_ivs else None),
            "_ivs": chosen_ivs,
            "scheduled": fmt_ivs([sched]) if sched else None,
            "excluded_intervals": fmt_ivs(excluded) if excluded else None,
            "span_minutes": span,
            "arrival": arrival, "departure": departure,
            "candidates": [{k: v for k, v in c.items() if k != "_ivs"} for c in cands],
            "sources": [{"claim_id": c["claim_id"], "doc_id": c["doc_id"], "role": c["role"], "rank": c["rank"],
                         "disposition": c.get("disposition"), "establishes": c in est}
                        for c in self.order(claims)],
            "decisions": decisions,
            "conflicts": conflicts,
            "reasons": reasons,
            "first_start": first,
        }

    def _overlap_check(self, encounters: List[Dict]) -> None:
        by_date = defaultdict(list)
        for e in encounters:
            if e["status"] == "attended" and e["_ivs"]:
                by_date[e["date"]].append(e)
        for date, es in by_date.items():
            for i in range(len(es)):
                for j in range(i + 1, len(es)):
                    ov = overlap(es[i]["_ivs"], es[j]["_ivs"])
                    if ov:
                        self.checks.append({
                            "check": "patient_in_two_places", "severity": "error",
                            "detail": f"{date}: {es[i]['key']} ({es[i]['present_intervals']}) overlaps "
                                      f"{es[j]['key']} ({es[j]['present_intervals']}) by {ov} min"})
        # counterfactual overlaps (e.g. an uncorrected departure that would collide with the next contact)
        for date, es in by_date.items():
            for e in es:
                for cf in e["conflicts"]:
                    alt = cf.pop("_alt_ivs", None)
                    if not alt:
                        continue
                    for o in es:
                        if o is not e and overlap(alt, o["_ivs"]):
                            cf["alt_overlap"] = (f"would overlap {o['key']} ({o['present_intervals']}) by "
                                                 f"{overlap(alt, o['_ivs'])} min — the patient cannot be in both")
        for e in encounters:
            e.pop("_ivs", None)
            for cf in e["conflicts"]:
                cf.pop("_alt_ivs", None)
        self.checks.append({"check": "patient_in_two_places", "severity": "ok",
                            "detail": "no overlapping patient-present intervals"} if not any(
            c["check"] == "patient_in_two_places" for c in self.checks) else {"check": "_", "severity": "noop", "detail": ""})
        self.checks = [c for c in self.checks if c["check"] != "_"]

    # ------------------------------------------------------------------ plan / measures / obs
    def _plans(self) -> List[Dict]:
        plans = []
        for d in self.docs:
            for p in d["extraction"].get("plans", []):
                plans.append(dict(p))
        plans.sort(key=lambda p: (p.get("effective_from") or "", p["plan_id"]))
        for a, b in zip(plans, plans[1:]):
            if b.get("effective_from"):
                a["effective_to"] = (dt.date.fromisoformat(b["effective_from"]) - dt.timedelta(days=1)).isoformat()
                a["superseded_by"] = b["plan_id"]
        for p in plans:
            p.setdefault("effective_to", p.get("episode_end"))
        return plans

    def _episode(self, plans: List[Dict]) -> Dict:
        starts = [p["episode_start"] for p in plans if p.get("episode_start")]
        ends = [p["episode_end"] for p in plans if p.get("episode_end")]
        if starts and ends:
            ev = [p["ev"]["episode"] for p in plans if p["ev"].get("episode")]
            return {"start": min(starts), "end": max(ends), "basis": "treatment plan episode dates", "evidence": ev}
        return {"start": None, "end": None, "basis": "no episode dates documented"}

    def _measures(self) -> List[Dict]:
        rows = []
        for d in self.docs:
            doc = d["extraction"]["doc"]
            for m in d["extraction"].get("measures", []):
                rows.append(dict(m, doc_id=doc["doc_id"], role=doc["role"]))
        groups: Dict[str, List[Dict]] = defaultdict(list)
        form_of: Dict[Tuple, str] = {}
        for m in rows:
            if m.get("form_id"):
                form_of[(m["instrument"], m["completed"], m["score"])] = m["form_id"]
        for m in rows:
            form = m.get("form_id") or form_of.get((m["instrument"], m["completed"], m["score"]))
            key = f"{m['instrument']}|{form}" if form else f"{m['instrument']}|{m['completed']}|{m['score']}"
            groups[key].append(m)
        out = []
        for key, ms in groups.items():
            ms.sort(key=lambda m: (m.get("derived_copy", False), m["doc_id"]))
            primary = ms[0]
            scores = sorted({m["score"] for m in ms})
            info = C.INSTRUMENTS.get(primary["instrument"], {})
            band = next((b[2] for b in info.get("bands", []) if b[0] <= primary["score"] <= b[1]), None)
            out.append({
                "assessment_key": key,
                "instrument": primary["instrument"], "score": primary["score"],
                "completed": primary["completed"],
                "form_id": next((m["form_id"] for m in ms if m.get("form_id")), None),
                "items": next((m.get("items") for m in ms if m.get("items")), {}),
                "severity_label": band, "severity_reference": info.get("reference"),
                "primary_source": primary["doc_id"],
                "copies": [{"doc_id": m["doc_id"], "derived_copy": m.get("derived_copy", False)} for m in ms[1:]],
                "conflict": None if len(scores) == 1 else f"sources disagree on score: {scores}",
                "evidence": _ev([m["ev"] for m in ms], [m.get("completed_ev") for m in ms]),
            })
        out.sort(key=lambda m: (m["completed"] or "", m["instrument"]))
        return out

    def _observations(self) -> List[Dict]:
        out, seen = [], set()
        for d in self.docs:
            doc = d["extraction"]["doc"]
            for o in d["extraction"].get("observations", []):
                k = o["ev"]["quote"]
                if k in seen:
                    continue
                seen.add(k)
                out.append(dict(o, doc_id=doc["doc_id"]))
        out.sort(key=lambda o: (o["date"] or "", o["doc_id"], o["ev"]["start"]))
        return out


def digest(mrn: str, shas: List[str], extractor: str, policy: str) -> str:
    h = hashlib.sha256()
    for part in [mrn, extractor, policy, C.RECONCILER_VERSION, *sorted(shas)]:
        h.update(part.encode())
        h.update(b"\0")
    return h.hexdigest()
