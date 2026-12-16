"""SQLite store: content-addressed extraction cache + materialised patient abstractions.

Tables
  files        path -> content hash (+ mtime/size so unchanged files are not re-read)
  documents    one row per *unique content*; duplicate files point at the same row
  extractions  (sha, extractor) -> claims JSON   (the expensive, reusable step)
  patients     mrn -> reconciled abstraction JSON + input digest (skip if unchanged)
  weeks        materialised weekly totals for fast collection-wide questions
  runs         execution log of every command
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  path TEXT PRIMARY KEY, sha TEXT NOT NULL, mtime REAL, size INTEGER, seen_at REAL);
CREATE INDEX IF NOT EXISTS files_sha ON files(sha);
CREATE TABLE IF NOT EXISTS documents (
  sha TEXT PRIMARY KEY, doc_id TEXT, mrn TEXT, role TEXT, first_path TEXT,
  bytes INTEGER, text TEXT, added_at REAL);
CREATE INDEX IF NOT EXISTS documents_mrn ON documents(mrn);
CREATE TABLE IF NOT EXISTS extractions (
  sha TEXT, extractor TEXT, payload TEXT, ms REAL, tokens_in INTEGER, tokens_out INTEGER,
  cost_usd REAL, created_at REAL, PRIMARY KEY (sha, extractor));
CREATE TABLE IF NOT EXISTS patients (
  mrn TEXT PRIMARY KEY, name TEXT, digest TEXT, abstraction TEXT, reconciled_at REAL);
CREATE TABLE IF NOT EXISTS weeks (
  mrn TEXT, week_start TEXT, week_end TEXT, in_period_days INTEGER, plan_id TEXT,
  goal_days INTEGER, goal_minutes INTEGER, days_low INTEGER, days_high INTEGER,
  minutes_low INTEGER, minutes_high INTEGER, status TEXT, PRIMARY KEY (mrn, week_start));
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at REAL, command TEXT, stats TEXT);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.execute("PRAGMA journal_mode=WAL")

    # ---------------------------------------------------------------- files / docs
    def file_row(self, path: str) -> Optional[sqlite3.Row]:
        return self.db.execute("SELECT * FROM files WHERE path=?", (path,)).fetchone()

    def upsert_file(self, path: str, sha: str, mtime: float, size: int) -> None:
        self.db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?)",
                        (path, sha, mtime, size, time.time()))

    def drop_files_except(self, keep: Iterable[str]) -> List[str]:
        keep = set(keep)
        gone = [r["path"] for r in self.db.execute("SELECT path FROM files") if r["path"] not in keep]
        self.db.executemany("DELETE FROM files WHERE path=?", [(p,) for p in gone])
        return gone

    def has_document(self, sha: str) -> bool:
        return self.db.execute("SELECT 1 FROM documents WHERE sha=?", (sha,)).fetchone() is not None

    def add_document(self, sha: str, path: str, text: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO documents (sha, first_path, bytes, text, added_at) VALUES (?,?,?,?,?)",
                        (sha, path, len(text.encode()), text, time.time()))

    def set_doc_meta(self, sha: str, doc_id: str, mrn: Optional[str], role: str) -> None:
        self.db.execute("UPDATE documents SET doc_id=?, mrn=?, role=? WHERE sha=?", (doc_id, mrn, role, sha))

    def live_shas(self) -> List[str]:
        return [r[0] for r in self.db.execute("SELECT DISTINCT sha FROM files")]

    def paths_for(self, sha: str) -> List[str]:
        return [r[0] for r in self.db.execute("SELECT path FROM files WHERE sha=? ORDER BY path", (sha,))]

    def doc_text(self, sha: str) -> str:
        return self.db.execute("SELECT text FROM documents WHERE sha=?", (sha,)).fetchone()[0]

    def shas_by_mrn(self) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        for r in self.db.execute(
                "SELECT d.sha, COALESCE(d.mrn,'UNASSIGNED') m FROM documents d "
                "WHERE d.sha IN (SELECT sha FROM files) ORDER BY d.sha"):
            out.setdefault(r["m"], []).append(r["sha"])
        return out

    # ---------------------------------------------------------------- extractions
    def get_extraction(self, sha: str, extractor: str) -> Optional[dict]:
        r = self.db.execute("SELECT payload FROM extractions WHERE sha=? AND extractor=?", (sha, extractor)).fetchone()
        return json.loads(r[0]) if r else None

    def put_extraction(self, sha: str, extractor: str, payload: dict, ms: float,
                       tokens_in: int = 0, tokens_out: int = 0, cost: float = 0.0) -> None:
        self.db.execute("INSERT OR REPLACE INTO extractions VALUES (?,?,?,?,?,?,?,?)",
                        (sha, extractor, json.dumps(payload), ms, tokens_in, tokens_out, cost, time.time()))

    def extraction_usage(self, extractor: str) -> dict:
        r = self.db.execute("SELECT COUNT(*), SUM(ms), SUM(tokens_in), SUM(tokens_out), SUM(cost_usd) "
                            "FROM extractions WHERE extractor=?", (extractor,)).fetchone()
        return {"documents": r[0], "extract_ms_total": r[1] or 0, "tokens_in": r[2] or 0,
                "tokens_out": r[3] or 0, "cost_usd": r[4] or 0.0}

    # ---------------------------------------------------------------- patients
    def patient_digest(self, mrn: str) -> Optional[str]:
        r = self.db.execute("SELECT digest FROM patients WHERE mrn=?", (mrn,)).fetchone()
        return r[0] if r else None

    def put_patient(self, mrn: str, name: str, digest: str, abstraction: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO patients VALUES (?,?,?,?,?)",
                        (mrn, name, digest, json.dumps(abstraction), time.time()))

    def get_patient(self, mrn: str) -> Optional[dict]:
        r = self.db.execute("SELECT abstraction FROM patients WHERE mrn=?", (mrn,)).fetchone()
        return json.loads(r[0]) if r else None

    def patients(self) -> List[sqlite3.Row]:
        return list(self.db.execute("SELECT mrn, name FROM patients ORDER BY mrn"))

    def drop_patients_except(self, keep: Iterable[str]) -> None:
        keep = set(keep)
        for r in list(self.db.execute("SELECT mrn FROM patients")):
            if r[0] not in keep:
                self.db.execute("DELETE FROM patients WHERE mrn=?", (r[0],))
                self.db.execute("DELETE FROM weeks WHERE mrn=?", (r[0],))

    def put_weeks(self, mrn: str, rows: List[dict]) -> None:
        self.db.execute("DELETE FROM weeks WHERE mrn=?", (mrn,))
        self.db.executemany(
            "INSERT INTO weeks VALUES (:mrn,:week_start,:week_end,:in_period_days,:plan_id,:goal_days,"
            ":goal_minutes,:days_low,:days_high,:minutes_low,:minutes_high,:status)",
            [dict(r, mrn=mrn) for r in rows])

    def weeks(self, mrn: Optional[str] = None) -> List[sqlite3.Row]:
        if mrn:
            return list(self.db.execute("SELECT * FROM weeks WHERE mrn=? ORDER BY week_start", (mrn,)))
        return list(self.db.execute("SELECT * FROM weeks ORDER BY mrn, week_start"))

    # ---------------------------------------------------------------- misc
    def log_run(self, command: str, stats: dict) -> None:
        self.db.execute("INSERT INTO runs (started_at, command, stats) VALUES (?,?,?)",
                        (time.time(), command, json.dumps(stats)))
        self.commit()

    def commit(self) -> None:
        self.db.commit()

    def size_bytes(self) -> int:
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return self.path.stat().st_size
