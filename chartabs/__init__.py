"""chartabs — auditable clinical abstraction over heterogeneous behavioral-health records.

Pipeline (each stage is cached / incremental):

    documents/*.txt
        │  ingest.py      content-hash every file; exact duplicates collapse to one source
        ▼
    extraction          extract_rules.py (deterministic, default) or extract_llm.py (optional)
        │               -> per-document *claims*, every value tied to a verifiable text span
        ▼
    reconcile.py        claims grouped per patient/encounter, resolved by an explicit
        │               authority policy; conflicts and decisions are kept, never dropped
        ▼
    abstraction         one JSON document per patient (+ SQLite weekly table for
        │               collection-wide queries)
        ▼
    analytics.py /      numbers computed in code from the abstraction;
    answer.py           questions are routed to report builders that cite source lines
"""

__version__ = "1.0.0"
