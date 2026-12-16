"""Tests. Unit tests use small synthetic documents written here (no facts about the supplied
patient are encoded); property tests run on the supplied corpus and check invariants
(evidence verifiable, duplicates inert, re-runs cached, policy differences explainable)."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from chartabs import analytics as A  # noqa: E402
from chartabs.answer import answer, parse_question  # noqa: E402
from chartabs.extract_rules import RuleExtractor  # noqa: E402
from chartabs.ingest import process  # noqa: E402
from chartabs.store import Store  # noqa: E402
from chartabs.textutil import SourceText, canonical_text, content_hash, subtract, total  # noqa: E402

DOCS = ROOT / "documents"
HDR = "Document ID: {id}\nTest Clinic\n{title}\nAlex Rivera | DOB 1980-02-02 | MRN TC-M001\n"


def doc(id_, title, body):
    return HDR.format(id=id_, title=title) + body


class TestIntervals(unittest.TestCase):
    def test_subtract_and_total(self):
        self.assertEqual(total(subtract([(600, 690)], [(645, 660)])), 75)
        self.assertEqual(total(subtract([(600, 690)], [(500, 800)])), 0)
        self.assertEqual(total([(600, 620), (610, 650)]), 50)


class TestExtraction(unittest.TestCase):
    X = RuleExtractor()

    def ex(self, text):
        return self.X.extract("t", text)

    def test_break_and_presence_classification(self):
        r = self.ex(doc("T1", "Skills group record", "Encounter TC-E1 | Service date 2025-03-03\n"
                        "Scheduled group 09:00–10:30. Nontherapeutic break 09:45–10:00.\nAlex participated.\n"
                        "Signed: Dr X | March 3, 2025\n"))
        kinds = {(i["kind"], i["start"]) for i in r["claims"][0]["intervals"]}
        self.assertIn(("scheduled", "09:00"), kinds)
        self.assertIn(("break", "09:45"), kinds)
        self.assertEqual(r["claims"][0]["service"], "group")
        self.assertEqual(r["claims"][0]["disposition"], "attended")

    def test_partner_only_segment(self):
        r = self.ex(doc("T2", "Family psychotherapy", "Encounter TC-E2 | 2025-03-04\n"
                        "Partner only: 13:00–13:20. Alex present with partner: 13:20–13:50, 30 minutes.\nSigned 2025-03-04\n"))
        kinds = [i["kind"] for i in r["claims"][0]["intervals"]]
        self.assertEqual(kinds, ["patient_absent", "patient_present"])

    def test_correction_parsed(self):
        r = self.ex(doc("T3", "Attendance correction", "Applies to encounter TC-E3, service date March 5, 2025\n"
                        "Correction: Patient arrival for TC-E3 is 10:20, replacing the original roster value of 10:00.\n"
                        "Signed: Y | March 6, 2025\n"))
        c = r["claims"][0]["corrections"][0]
        self.assertEqual((c["field"], c["new"], c["old"]), ("arrival", "10:20", "10:00"))
        self.assertEqual(r["doc"]["role"], "correction")

    def test_every_evidence_span_verifies(self):
        for p in sorted(DOCS.glob("*.txt")):
            text = canonical_text(p.read_bytes())
            r = self.X.extract(p.name, text)
            src = SourceText(r["doc"]["doc_id"], text)
            spans = []

            def walk(o):
                if isinstance(o, dict):
                    if {"doc_id", "start", "end", "quote"} <= set(o):
                        spans.append(o)
                    for v in o.values():
                        walk(v)
                elif isinstance(o, list):
                    for v in o:
                        walk(v)
            walk(r)
            for s in spans:
                self.assertEqual(text[s["start"]:s["end"]], s["quote"], f"{p.name}: bad span {s}")


class TestReconciliation(unittest.TestCase):
    def build(self, files, policy="authority"):
        tmp = Path(tempfile.mkdtemp())
        d = tmp / "docs"
        d.mkdir()
        for name, text in files.items():
            (d / name).write_text(text)
        st = Store(tmp / "s.db")
        process(d, st, policy=policy, log=lambda *a: None)
        return st.get_patient("TC-M001")

    def test_correction_beats_later_copy_and_original(self):
        plan = doc("P", "Outpatient treatment plan", "Episode dates: 2025-03-03 through 2025-03-09\n"
                   "Goal: at least 2 therapy days and at least 60 minutes of patient-present therapy in each Monday–Sunday week.\nSigned 2025-03-03\n")
        roster = doc("R", "Attendance roster extract", "Group encounter: TC-E5 | Service date: March 4, 2025\n"
                     "Scheduled opening: 10:00 | Scheduled closing: 11:00\nPatient arrival: 10:00 | Patient departure: 11:00 | Status: Attended\n"
                     "Electronically signed: A | March 4, 2025, 12:00\n")
        corr = doc("C", "Attendance correction", "Applies to group encounter TC-E5, service date March 4, 2025\n"
                   "Correction: Patient departure for TC-E5 is 10:30, replacing the original roster value of 11:00.\n"
                   "Electronically signed: A | March 5, 2025, 09:00\n")
        resent = doc("X", "Records inbox cover sheet", "Received: March 9, 2025, 16:00\nSubject: March 4 attendance copy\n"
                     "Group encounter: TC-E5 | Service date: March 4, 2025\nScheduled opening: 10:00 | Scheduled closing: 11:00\n"
                     "Patient arrival: 10:00 | Patient departure: 11:00 | Status: Attended\n")
        files = {"p.txt": plan, "r.txt": roster, "c.txt": corr, "x.txt": resent}
        e = self.build(files)["encounters"][0]
        self.assertEqual(e["departure"], "10:30")
        self.assertEqual(e["minutes"]["low"], 30)
        e2 = self.build(files, policy="latest")["encounters"][0]
        self.assertEqual(e2["minutes"]["low"], 60)   # the naive policy is fooled by the resent copy

    def test_draft_cannot_establish_attendance(self):
        reg = doc("G", "Attendance register", "Service date | Encounter | Service | Scheduled | Actual arrival | Actual departure | Final disposition\n"
                  "March 6 | TC-E6 | Skills group | 10:00–11:00 | — | — | No show; patient did not attend\nMarch 6 attendance attestation: absent. Signed: A, March 6, 2025.\n")
        draft = doc("DR", "Administrative chart extract", "Service date March 6, 2025 | Encounter TC-E6\nStatus: DRAFT — UNSIGNED\n"
                    "Scheduled service: Skills group, 10:00–11:00\nTemplate attendance text: Patient attended the full session.\n")
        e = self.build({"g.txt": reg, "d.txt": draft})["encounters"][0]
        self.assertEqual(e["status"], "not_attended")
        self.assertTrue(any(c.get("superseded", {}).get("doc_id") == "DR" for c in e["conflicts"]))

    def test_equal_authority_disagreement_is_a_range(self):
        a = doc("N1", "Individual psychotherapy", "Encounter TC-E7 | March 7, 2025\nActual patient psychotherapy contact: 09:00–09:50, 50 minutes.\nElectronically signed: A | March 7, 2025\n")
        b = doc("N2", "Participating clinician record", "Encounter TC-E7 | March 7, 2025\nService: Individual psychotherapy\nActual patient psychotherapy contact: 09:15–09:50, 35 minutes.\nElectronically signed: B | March 7, 2025\n")
        e = self.build({"a.txt": a, "b.txt": b})["encounters"][0]
        self.assertEqual((e["minutes"]["low"], e["minutes"]["high"], e["minutes"]["resolved"]), (35, 50, False))

    def test_bare_mention_attaches_instead_of_creating_encounter(self):
        from chartabs.reconcile import PatientReconciler
        def claim(cid, doc, **kw):
            base = {"claim_id": cid, "role": "clinical_note", "encounter_id": None, "date": "2025-03-08",
                    "service": "individual", "disposition": None, "intervals": [], "corrections": [], "reasons": []}
            base.update(kw); return base
        note = {"doc": {"doc_id": "A", "role": "clinical_note", "signed": True, "appointment_links": {}},
                "claims": [claim("A#1", "A", encounter_id="TC-E9", disposition="attended",
                                 intervals=[{"kind": "patient_present", "start": "11:00", "end": "11:30", "ev": None}])],
                "measures": [], "plans": [], "observations": []}
        mention = {"doc": {"doc_id": "B", "role": "clinical_note", "signed": True, "appointment_links": {}},
                   "claims": [claim("B#1", "B", reasons=[{"doc_id": "B", "line": 1, "start": 0, "end": 5, "quote": "added"}])],
                   "measures": [], "plans": [], "observations": []}
        ab = PatientReconciler("TC-M001", [{"sha": "a", "paths": ["a"], "extraction": note},
                                           {"sha": "b", "paths": ["b"], "extraction": mention}]).run()
        self.assertEqual([e["key"] for e in ab["encounters"]], ["TC-E9"])
        e = ab["encounters"][0]
        self.assertEqual((e["status"], e["minutes"]["low"]), ("attended", 30))
        self.assertEqual(len(e["reasons"]), 1)

    def test_week_status_tristate(self):
        ws = [{"status": "not_met", "week_start": "a"}, {"status": "undetermined", "week_start": "b"}]
        self.assertEqual(A.consecutive_below(ws)["verdict"], "depends_on_unresolved")
        ws[1]["status"] = "not_met"
        self.assertEqual(A.consecutive_below(ws)["verdict"], "yes")


class TestCorpusInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.docs = cls.tmp / "docs"
        shutil.copytree(DOCS, cls.docs)
        cls.st = Store(cls.tmp / "s.db")
        process(cls.docs, cls.st, log=lambda *a: None)
        cls.mrn = cls.st.patients()[0]["mrn"]
        cls.base = json.dumps(cls.st.get_patient(cls.mrn)["encounters"], sort_keys=True)

    def test_duplicates_do_not_change_results(self):
        f = sorted(self.docs.iterdir())
        for i, p in enumerate(f[:5]):
            (self.docs / f"dup{i}_{p.name}").write_bytes(p.read_bytes().replace(b"\n", b"\r\n"))
        stats = process(self.docs, self.st, log=lambda *a: None)
        self.assertEqual(stats["extracted"], 0)
        self.assertEqual(json.dumps(self.st.get_patient(self.mrn)["encounters"], sort_keys=True), self.base)

    def test_rerun_uses_cache(self):
        stats = process(self.docs, self.st, log=lambda *a: None)
        self.assertEqual(stats["extracted"], 0)
        self.assertEqual(stats["patients_reconciled"], 0)

    def test_no_patient_in_two_places(self):
        checks = self.st.get_patient(self.mrn)["checks"]
        self.assertFalse([c for c in checks if c["severity"] == "error"])

    def test_weekly_minutes_equal_sum_of_encounters(self):
        ab = self.st.get_patient(self.mrn)
        ws = A.weeks(ab)
        enc_sum = sum(e["minutes"]["low"] for e in ab["encounters"]
                      if e["therapy_service"] and e["status"] == "attended")
        self.assertEqual(sum(w["minutes_low"] for w in ws), enc_sum)

    def test_answers_cite_resolvable_evidence(self):
        md, data = answer("How many therapy minutes did the patient receive each week?", self.st)
        self.assertIn("### Evidence", md)
        self.assertGreater(len(data["sections"][self.mrn]["weeks"]), 0)

    def test_question_parsing(self):
        pq = parse_question("Reconstruct the care on January 19 and January 21.", 2026)
        self.assertEqual(pq["intents"], ["days"])
        self.assertEqual([d.day for d in pq["dates"]], [19, 21])
        pq = parse_question("For January 5–30, 2026, how many sessions?", 2026)
        self.assertEqual((pq["start"].day, pq["end"].day), (5, 30))


if __name__ == "__main__":
    unittest.main()
