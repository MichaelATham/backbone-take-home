## DEV-04: Reconstruct the care on January 19 and January 21. How many therapy contacts and patient therapy minutes occurred on each date, and how do the attendance records, clinical notes, later documents, and telehealth records affect your answer?

**Patient:** Rowan Mercer (HG-M042) · **Period:** 2026-01-05 → 2026-01-30 (treatment-plan episode) · **Abstraction:** e688cfacc52b3dc5 (31 documents, policy `authority`)

### Day reconstruction

#### Monday, January 19, 2026 — 2 therapy contacts, 90 patient therapy minutes

| Encounter | Type | Status | Patient-present | Minutes |
|---|---|---|---|---|
| HG-E110 | Group | attended | 10:00–10:45, 11:00–11:15 | 60 |
| HG-E111 | Individual | attended | 11:15–11:45 | 30 |

**How each record affects the answer**

- `BH-D103` (signed correction) → HG-E110: supplies the governing departure `11:15`
- `BH-D101` (signed clinical note) → HG-E110: supports attended (attended).
- `BH-D102` (attendance record) → HG-E110: its departure `11:30` is set aside — signed correction BH-D103 explicitly replaces this value
- `BH-D104` (retransmitted copy) → HG-E110: its departure `11:30` is set aside — BH-D104 is a retransmitted copy of an earlier record, not independent evidence; it cannot override BH-D103 (correction)
  - Counterfactual: using BH-D102's departure `11:30` would give **75 min** instead of 60 and would overlap HG-E111 (11:15–11:45) by 15 min — the patient cannot be in both.
  - Counterfactual: using BH-D104's departure `11:30` would give **75 min** instead of 60 and would overlap HG-E111 (11:15–11:45) by 15 min — the patient cannot be in both.
  - Elapsed span 75 min, of which 15 min (10:45–11:00) had no therapeutic contact and is excluded.
  - HG-E110 time basis from BH-D103: attendance: arrival 10:00, departure 11:15 ∩ scheduled 10:00–11:30 − excluded 10:45–11:00 = **60 min** (10:00–10:45, 11:00–11:15) [BH-D103:L7]
  - Presence = present (attended) per BH-D101 (clinical_note). [BH-D101:L10]
  - Non-therapeutic interval(s) 10:45–11:00 excluded from patient minutes. [BH-D101:L6]
  - Documented reason/linkage: “The facilitator offered grounding and arranged a same-day individual meeting with the treating clinician.” / “During review of the same-day transfer, the original group roster was found to retain the scheduled group closing time in Rowan's departure field.” [BH-D101:L10, BH-D103:L9]
- `BH-D105` (signed clinical note) → HG-E111: supports attended (attended).
  - HG-E111 time basis from BH-D105: explicit patient-contact interval(s) = **30 min** (11:15–11:45) [BH-D105:L6]
  - Presence = present (attended) per BH-D105 (clinical_note). [BH-D105:L11]
  - Documented reason/linkage: “This visit was added because Rowan became anxious during group and needed individual grounding and review of coping strategies.” [BH-D105:L9]

Sequence check: HG-E110 10:00–10:45, 11:00–11:15 → HG-E111 11:15–11:45. No overlap: the patient is never in two contacts at once.

#### Wednesday, January 21, 2026 — 1 therapy contact, 45 patient therapy minutes

| Encounter | Type | Status | Patient-present | Minutes |
|---|---|---|---|---|
| HG-E112 | Individual | attended | 13:00–13:20, 13:30–13:55 | 45 |

**How each record affects the answer**

- `BH-D106` (signed clinical note) → HG-E112: supports attended (attended).
- `BH-D106` (signed clinical note, tabular section) → HG-E112: supports attended (attended).
  - Elapsed span 55 min, of which 10 min (13:20–13:30) had no therapeutic contact and is excluded.
  - HG-E112 time basis from BH-D106: explicit patient-contact interval(s) = **45 min** (13:00–13:20, 13:30–13:55) [BH-D106:L7]
  - HG-E112 time basis from BH-D106: platform connection log segments = **45 min** (13:00–13:20, 13:30–13:55) [BH-D106:L17, BH-D106:L18]
  - Presence = present (attended) per BH-D106 (clinical_note). [BH-D106:L9]
  - Non-therapeutic interval(s) 13:20–13:30 excluded from patient minutes. [BH-D106:L7]
  - 2 independent bases agree on 45 min: BH-D106 (explicit patient-contact interval(s)); BH-D106 (platform connection log segments)



### Evidence

| Ref | File | Quoted passage |
|---|---|---|
| `BH-D101:L6` | `BH-D101_group_content_2026-01-19.txt` | Nontherapeutic break: 10:45–11:00. |
| `BH-D101:L10` | `BH-D101_group_content_2026-01-19.txt` | Rowan initially followed the exercise and identified postponing a message to a supervisor as a familiar pattern. … The facilitator offered grounding and arranged a same-day individual meeting with the treating clinician. |
| `BH-D103:L7` | `BH-D103_attendance_correction_2026-01-20.txt` | departure for HG-E110 is 11:15, replacing the original roster value of 11:30 … arrival remains 10:00 |
| `BH-D103:L9` | `BH-D103_attendance_correction_2026-01-20.txt` | During review of the same-day transfer, the original group roster was found to retain the scheduled group closing time in Rowan's departure field. |
| `BH-D105:L6` | `BH-D105_individual_2026-01-19.txt` | Patient contact: 11:15–11:45 |
| `BH-D105:L9` | `BH-D105_individual_2026-01-19.txt` | This visit was added because Rowan became anxious during group and needed individual grounding and review of coping strategies. |
| `BH-D105:L11` | `BH-D105_individual_2026-01-19.txt` | Rowan participated throughout the individual contact and reported that the immediate intensity of anxiety eased enough to discuss a next step. |
| `BH-D106:L7` | `BH-D106_telehealth_2026-01-21.txt` | Patient contact occurred 13:00–13:20 and 13:30–13:55. … Connection was lost from 13:20–13:30 |
| `BH-D106:L9` | `BH-D106_telehealth_2026-01-21.txt` | Rowan reported drafting a short message about a possible gradual return to work but stopping before sending it. |
| `BH-D106:L17` | `BH-D106_telehealth_2026-01-21.txt` | HG-A112 \| VC-112A \| January 21 13:00 \| January 21 13:20 |
| `BH-D106:L18` | `BH-D106_telehealth_2026-01-21.txt` | HG-A112 \| VC-112B \| January 21 13:30 \| January 21 13:55 |
