## DEV-01: For January 5–30, 2026, how many therapy sessions did Rowan attend, by service type and in total, and on how many distinct days? Provide a reviewable abstraction with source support and explain records that could lead to duplicate or ineligible counts.

**Patient:** Rowan Mercer (HG-M042) · **Period:** 2026-01-05 → 2026-01-30 (question) · **Abstraction:** e688cfacc52b3dc5 (31 documents, policy `authority`)

### Sessions attended

**12 therapy sessions attended on 11 distinct days** (Jan 5–Jan 30, 2026).

| Service type | Sessions attended |
|---|---|
| Individual | 5 |
| Group | 5 |
| Family | 2 |
| **Total** | **12** |

Distinct therapy days: Mon Jan 5, Tue Jan 6, Fri Jan 9, Mon Jan 12, Wed Jan 14, Mon Jan 19, Wed Jan 21, Thu Jan 22, Mon Jan 26, Thu Jan 29, Fri Jan 30.

#### Session-level abstraction

| # | Encounter | Date | Type | Patient-present time | Basis |
|---|---|---|---|---|---|
| 1 | HG-E101 | Mon Jan 5 | Individual | 09:00–09:50 (50 min) | explicit patient-contact interval(s) [BH-D002:L8, BH-D002:L13] |
| 2 | HG-E102 | Tue Jan 6 | Group | 10:15–10:45, 11:00–11:15 (45 min) | attendance [BH-D005:L10, BH-D004:L14, BH-D004:L12] |
| 3 | HG-E104 | Fri Jan 9 | Family | 14:00–14:45 (45 min) | documented interval + statement that the patient was present throughout [BH-D007:L6, BH-D007:L9, BH-D008:L6] |
| 4 | HG-E105 | Mon Jan 12 | Group | 10:00–10:40, 10:55–11:30 (75 min) | attendance [BH-D005:L11, BH-D009:L14, BH-D009:L12] |
| 5 | HG-E107 | Wed Jan 14 | Individual | 11:00–11:45 (45 min) | explicit patient-contact interval(s) [BH-D011:L7, BH-D011:L11] |
| 6 | HG-E110 | Mon Jan 19 | Group | 10:00–10:45, 11:00–11:15 (60 min) | attendance [BH-D103:L7, BH-D101:L10] |
| 7 | HG-E111 | Mon Jan 19 | Individual | 11:15–11:45 (30 min) | explicit patient-contact interval(s) [BH-D105:L6, BH-D105:L11] |
| 8 | HG-E112 | Wed Jan 21 | Individual | 13:00–13:20, 13:30–13:55 (45 min) | explicit patient-contact interval(s); platform connection log segments [BH-D106:L7, BH-D106:L17, BH-D106:L18] |
| 9 | HG-E113 | Thu Jan 22 | Group | 10:30–10:45, 11:00–11:30 (45 min) | attendance [BH-D108:L9, BH-D107:L9, BH-D107:L8] |
| 10 | HG-E115 | Mon Jan 26 | Individual | 09:00–09:50 (BH-D110) or 09:10–09:50 (BH-D111) (40–50 min) | explicit patient-contact interval(s) [BH-D110:L7, BH-D111:L7, BH-D111:L10] |
| 11 | HG-E118 | Thu Jan 29 | Group | 10:00–10:45, 11:00–11:30 (75 min) | attendance [BH-D108:L12, BH-D107:L14, BH-D107:L13] |
| 12 | HG-E119 | Fri Jan 30 | Family | 13:15–13:45 (30 min) | explicit patient-contact interval(s) [BH-D113:L7, BH-D113:L11] |

#### Records that are *not* additional sessions

| Record | Date | What it is | Why it is not counted |
|---|---|---|---|
| HG-E103 | Thu Jan 8 | Individual (no_show) | No-show; patient not seen [BH-D015:L11] |
| HG-E106 | Tue Jan 13 | Medication management (attended) | Medication management is not psychotherapy under the plan [BH-D010:L11] |
| HG-E108 | Thu Jan 15 | Group (cancelled_clinic) | Cancelled by clinic; no group held [BH-D016:L9] |
| HG-E109 | Fri Jan 16 | Collateral (patient absent) (absent) | Patient not present (professional/collateral contact only) [BH-D012:L8] |
| HG-E114 | Fri Jan 23 | Care coordination (absent) | Patient not present (professional/collateral contact only) [BH-D109:L7] |
| HG-E116 | Tue Jan 27 | Group (no_show) | No-show; patient not seen [BH-D108:L10, BH-D108:L16] |
| HG-E117 | Wed Jan 28 | Individual (cancelled_patient) | Cancelled by patient before start [BH-D108:L11, BH-D108:L18] |
| HG-E120 | Fri Jan 30 | Medication management (attended) | Medication management is not psychotherapy under the plan [BH-D114:L8] |

#### Duplicate- and ineligible-count risks handled

- **HG-E104** (Fri Jan 9, family) is documented by 2 clinical notes (BH-D007, BH-D008) sharing one encounter id → counted once. [BH-D007:L6, BH-D008:L6]
- **HG-E109** patient_presence: kept `absent` from BH-D012, set aside `present` from BH-D006 — clinical_note (authority 80) outranks schedule (authority 50).
- **HG-E110** departure: kept `11:15` from BH-D103, set aside `11:30` from BH-D102 — signed correction BH-D103 explicitly replaces this value.
- **HG-E110** departure: kept `11:15` from BH-D103, set aside `11:30` from BH-D104 — BH-D104 is a retransmitted copy of an earlier record, not independent evidence; it cannot override BH-D103 (correction).
- **HG-E110**: retransmitted copy BH-D104 records no additional visit and is not counted as one.
- **HG-E112** has multiple contact segments (13:00–13:20, 13:30–13:55) separated by 13:20–13:30 without therapy → one encounter, not 2. [BH-D106:L7]
- **HG-E115** (Mon Jan 26, individual) is documented by 2 clinical notes (BH-D110, BH-D111) sharing one encounter id → counted once. [BH-D110:L7, BH-D111:L7]
- **HG-E116** patient_presence: kept `absent` from BH-D108, set aside `present` from BH-D112 — BH-D112 is an unsigned template/administrative extract; it cannot establish care.
- BH-D014 is an imported copy of the PHQ-9 completed 2026-01-16 (BH-D013); it is neither a visit nor a new assessment.


### Evidence

| Ref | File | Quoted passage |
|---|---|---|
| `BH-D002:L8` | `intake_and_individual_jan05.txt` | Patient-present individual therapy: 09:00–09:50 local |
| `BH-D002:L13` | `intake_and_individual_jan05.txt` | Rowan arrived independently and participated throughout the appointment. |
| `BH-D004:L12` | `group_facilitator_jan06.txt` | The whole group took a break from 10:45 to 11:00. |
| `BH-D004:L14` | `group_facilitator_jan06.txt` | Rowan practiced a breathing exercise and selected reading the message before deciding how to respond as a possible next step. |
| `BH-D005:L10` | `early_group_attendance_roster.txt` | 2026-01-06 \| HG-E102   \| 10:00–11:30    \| 10:15           \| 11:15            \| Attended part |
| `BH-D005:L11` | `early_group_attendance_roster.txt` | 2026-01-12 \| HG-E105   \| 10:00–11:30    \| 10:00           \| 11:30            \| Attended full |
| `BH-D007:L6` | `family_primary_jan09.txt` | 2026-01-09, 14:00–14:45 local |
| `BH-D007:L9` | `family_primary_jan09.txt` | Patient-present family therapy duration: 45 minutes |
| `BH-D008:L6` | `family_cofacilitator_jan09.txt` | 14:00–14:45 local |
| `BH-D009:L12` | `group_facilitator_jan12.txt` | Group break: 10:40–10:55 |
| `BH-D009:L14` | `group_facilitator_jan12.txt` | Rowan contributed an example about leaving work messages unopened. |
| `BH-D010:L11` | `medication_review_jan13.txt` | Rowan attended for medication management. |
| `BH-D011:L7` | `individual_therapy_jan14.txt` | Patient-present session 11:00–11:45 local |
| `BH-D011:L11` | `individual_therapy_jan14.txt` | Rowan reported completing several small activities since the prior individual appointment, including opening a work message and taking two short walks. |
| `BH-D012:L8` | `partner_collateral_jan16.txt` | Rowan was absent for the entire contact. |
| `BH-D015:L11` | `missed_visit_outreach_jan08.txt` | 11:45: Appointment marked no show. |
| `BH-D016:L9` | `group_cancellation_notice_jan15.txt` | The coping skills group scheduled for January 15 from 10:00 to 11:30 is cancelled by the clinic because of staff illness. |
| `BH-D101:L10` | `BH-D101_group_content_2026-01-19.txt` | Rowan initially followed the exercise and identified postponing a message to a supervisor as a familiar pattern. |
| `BH-D103:L7` | `BH-D103_attendance_correction_2026-01-20.txt` | departure for HG-E110 is 11:15, replacing the original roster value of 11:30 … arrival remains 10:00 |
| `BH-D105:L6` | `BH-D105_individual_2026-01-19.txt` | Patient contact: 11:15–11:45 |
| `BH-D105:L11` | `BH-D105_individual_2026-01-19.txt` | Rowan participated throughout the individual contact and reported that the immediate intensity of anxiety eased enough to discuss a next step. |
| `BH-D106:L7` | `BH-D106_telehealth_2026-01-21.txt` | Patient contact occurred 13:00–13:20 and 13:30–13:55. |
| `BH-D106:L17` | `BH-D106_telehealth_2026-01-21.txt` | HG-A112 \| VC-112A \| January 21 13:00 \| January 21 13:20 |
| `BH-D106:L18` | `BH-D106_telehealth_2026-01-21.txt` | HG-A112 \| VC-112B \| January 21 13:30 \| January 21 13:55 |
| `BH-D107:L8` | `BH-D107_group_activity_records_2026-01-22_and_29.txt` | Nontherapeutic break 10:45–11:00. |
| `BH-D107:L9` | `BH-D107_group_activity_records_2026-01-22_and_29.txt` | Rowan joined the discussion after it had begun |
| `BH-D107:L13` | `BH-D107_group_activity_records_2026-01-22_and_29.txt` | Nontherapeutic break 10:45–11:00. |
| `BH-D107:L14` | `BH-D107_group_activity_records_2026-01-22_and_29.txt` | Rowan reported opening the work calendar but delaying a follow-up conversation. |
| `BH-D108:L9` | `BH-D108_final_attendance_and_cancellation_register.txt` | January 22 \| HG-E113 \| Skills group \| 10:00–11:30 \| 10:30 \| 11:30 \| Attended, late arrival |
| `BH-D108:L10` | `BH-D108_final_attendance_and_cancellation_register.txt` | January 27 \| HG-E116 \| Skills group \| 10:00–11:30 \| — \| — \| No show; patient did not attend |
| `BH-D108:L11` | `BH-D108_final_attendance_and_cancellation_register.txt` | January 28 \| HG-E117 \| Individual \| 14:00–14:45 \| — \| — \| Patient cancelled before appointment |
| `BH-D108:L12` | `BH-D108_final_attendance_and_cancellation_register.txt` | January 29 \| HG-E118 \| Skills group \| 10:00–11:30 \| 10:00 \| 11:30 \| Attended |
| `BH-D108:L16` | `BH-D108_final_attendance_and_cancellation_register.txt` | January 27 attendance attestation: Final roster confirms Rowan was absent for the entire group. No patient treatment contact occurred. An outreach message inviting the patient to contact scheduling was left after the group; no clinical d… |
| `BH-D108:L18` | `BH-D108_final_attendance_and_cancellation_register.txt` | January 28 scheduling entry: Cancellation received from patient January 28, 08:12. Rowan reported a personal scheduling conflict. Appointment HG-E117 was cancelled before the scheduled start; no replacement appointment was booked within … |
| `BH-D109:L7` | `BH-D109_care_coordination_2026-01-23.txt` | Patient participation: None. |
| `BH-D110:L7` | `BH-D110_individual_primary_record_2026-01-26.txt` | Actual patient psychotherapy contact: 09:00–09:50, 50 minutes. |
| `BH-D111:L7` | `BH-D111_individual_second_record_2026-01-26.txt` | Actual patient psychotherapy contact: 09:10–09:50, 40 minutes. |
| `BH-D111:L10` | `BH-D111_individual_second_record_2026-01-26.txt` | The full patient-contact interval for the encounter was 09:10–09:50. |
| `BH-D113:L7` | `BH-D113_family_therapy_2026-01-30.txt` | Partner only: 13:00–13:15. … Rowan present with partner: 13:15–13:45, 30 minutes. |
| `BH-D113:L11` | `BH-D113_family_therapy_2026-01-30.txt` | Rowan joined at 13:15 and participated through the end of the session. |
| `BH-D114:L8` | `BH-D114_medication_management_2026-01-30.txt` | Rowan reported taking the medication as prescribed and did not describe a new adverse effect. |
