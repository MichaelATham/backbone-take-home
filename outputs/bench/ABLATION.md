# Ablation: authority-based reconciliation vs. latest-document-wins

Same extraction; only the conflict-resolution policy differs. `latest` lets the most recently recorded document win every field and trusts drafts/copies (a common naive default).

## HG-M042

| Encounter | authority: status / min | latest: status / min |
|---|---|---|
| HG-E109 (2026-01-16, collateral) | not_attended / 0 | attended / 40 |
| HG-E110 (2026-01-19, group) | attended / 60 | attended / 75 |
| HG-E115 (2026-01-26, individual) | attended / 40–50 | attended / 40 |
| HG-E116 (2026-01-27, group) | not_attended / 0 | attended / 90 |

| Week | authority | latest |
|---|---|---|
| 2026-01-05 | not_met (140–140 min, 3 d) | not_met (140–140 min, 3 d) |
| 2026-01-12 | not_met (120–120 min, 2 d) | not_met (120–120 min, 2 d) |
| 2026-01-19 | met (180–180 min, 3 d) | met (195–195 min, 3 d) |
| 2026-01-26 | undetermined (145–155 min, 3 d) | met (235–235 min, 4 d) |

Consistency checks under `latest`: [error] 2026-01-19: HG-E110 (10:00–10:45, 11:00–11:30) overlaps HG-E111 (11:15–11:45) by 15 min
