"""Text primitives: canonical text, line/char spans, dates, clock times and intervals.

Everything that the extractor emits carries an `Evidence` span that can be re-verified
against the canonical document text (``text[start:end] == quote``).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass, field
from typing import Iterator, List, Optional, Tuple

# --------------------------------------------------------------------------- text


def canonical_text(raw: bytes | str) -> str:
    """Decode and normalise line endings. Offsets in evidence refer to this string."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    return raw.replace("\r\n", "\n").replace("\r", "\n")


def content_hash(text: str) -> str:
    """Hash that ignores whitespace-only differences, so re-saved copies dedupe."""
    norm = re.sub(r"\s+", " ", text).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


@dataclass
class Evidence:
    doc_id: str
    line: int          # 1-based line number in canonical text
    start: int         # char offset (inclusive) in canonical text
    end: int           # char offset (exclusive)
    quote: str

    @property
    def ref(self) -> str:
        return f"{self.doc_id}:L{self.line}"

    def to_dict(self) -> dict:
        return {"doc_id": self.doc_id, "line": self.line, "start": self.start,
                "end": self.end, "quote": self.quote}

    @staticmethod
    def from_dict(d: dict) -> "Evidence":
        return Evidence(d["doc_id"], d["line"], d["start"], d["end"], d["quote"])


@dataclass
class Line:
    no: int            # 1-based
    start: int         # offset of first char
    text: str


class SourceText:
    """A document's canonical text with helpers to build verifiable evidence spans."""

    def __init__(self, doc_id: str, text: str):
        self.doc_id = doc_id
        self.text = text
        self.lines: List[Line] = []
        pos = 0
        for i, t in enumerate(text.split("\n"), start=1):
            self.lines.append(Line(i, pos, t))
            pos += len(t) + 1

    def line_of(self, offset: int) -> int:
        lo, hi = 0, len(self.lines) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.lines[mid].start <= offset:
                lo = mid
            else:
                hi = mid - 1
        return self.lines[lo].no

    def span(self, start: int, end: int) -> Evidence:
        return Evidence(self.doc_id, self.line_of(start), start, end, self.text[start:end])

    def line_span(self, line: Line, strip: bool = True) -> Evidence:
        s, e = line.start, line.start + len(line.text)
        if strip:
            lead = len(line.text) - len(line.text.lstrip())
            s += lead
            e = s + len(line.text.strip())
        return self.span(s, e)

    def find(self, quote: str, hint: int = 0) -> Optional[Evidence]:
        """Locate a quote (exact, then whitespace-insensitive). Used to verify LLM output."""
        if not quote:
            return None
        i = self.text.find(quote, hint)
        if i < 0:
            i = self.text.find(quote)
        if i >= 0:
            return self.span(i, i + len(quote))
        pat = r"\s+".join(re.escape(tok) for tok in quote.split())
        m = re.search(pat, self.text)
        return self.span(m.start(), m.end()) if m else None

    def verify(self, ev: Evidence) -> bool:
        return self.text[ev.start:ev.end] == ev.quote


# --------------------------------------------------------------------------- clauses

_CLAUSE_SPLIT = re.compile(r"(?<=[.;])\s+(?=[A-Z0-9(])|;\s+|\s+\|\s+")


@dataclass
class Clause:
    text: str
    start: int          # absolute offset
    line: Line


def clauses(src: SourceText, lines: Optional[List[Line]] = None) -> Iterator[Clause]:
    """Split lines into clauses at sentence ends, semicolons and pipe separators."""
    for ln in lines if lines is not None else src.lines:
        if not ln.text.strip():
            continue
        pos = 0
        for m in _CLAUSE_SPLIT.finditer(ln.text):
            seg = ln.text[pos:m.start()]
            if seg.strip():
                lead = len(seg) - len(seg.lstrip())
                yield Clause(seg.strip(), ln.start + pos + lead, ln)
            pos = m.end()
        seg = ln.text[pos:]
        if seg.strip():
            lead = len(seg) - len(seg.lstrip())
            yield Clause(seg.strip(), ln.start + pos + lead, ln)


# --------------------------------------------------------------------------- dates

MONTHS = {m.lower(): i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"], start=1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9
_MON = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"

ISO_DATE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
LONG_DATE = re.compile(rf"\b({_MON})\.?\s+(\d{{1,2}})(?!\d|:)(?:st|nd|rd|th)?(?:,?\s*(20\d{{2}}))?\b", re.I)
COMPACT_DATE = re.compile(rf"\b({_MON})(\d{{2}})\b")


@dataclass
class DateHit:
    date: dt.date
    start: int
    end: int
    explicit_year: bool


def find_dates(text: str, default_year: Optional[int] = None) -> List[DateHit]:
    hits: List[DateHit] = []
    taken: List[Tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= s or a >= e for s, e in taken)

    for m in ISO_DATE.finditer(text):
        try:
            d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        hits.append(DateHit(d, m.start(), m.end(), True))
        taken.append((m.start(), m.end()))
    for rx in (LONG_DATE, COMPACT_DATE):
        for m in rx.finditer(text):
            if not free(m.start(), m.end()):
                continue
            mon = MONTHS.get(m.group(1).lower().rstrip("."))
            if mon is None:
                mon = MONTHS.get(m.group(1).lower()[:3])
            year_s = m.group(3) if rx is LONG_DATE else None
            year = int(year_s) if year_s else default_year
            if year is None:
                continue
            try:
                d = dt.date(year, mon, int(m.group(2)))
            except (ValueError, TypeError):
                continue
            hits.append(DateHit(d, m.start(), m.end(), bool(year_s)))
            taken.append((m.start(), m.end()))
    hits.sort(key=lambda h: h.start)
    return hits


def dominant_year(text: str) -> Optional[int]:
    years = [int(y) for y in re.findall(r"\b(20\d{2})\b", text)]
    return max(set(years), key=years.count) if years else None


# --------------------------------------------------------------------------- times

TIME = r"(?:[01]?\d|2[0-3]):[0-5]\d"
INTERVAL_RE = re.compile(
    rf"(?:\bfrom\s+)?(?<![\d:])({TIME})(?:\s*[–—-]\s*|\s+(?:to|until|through)\s+)({TIME})(?![\d:])")
TIME_RE = re.compile(rf"(?<![\d:])({TIME})(?![\d:])")


def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def fmt_min(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


# --------------------------------------------------------------------------- intervals
Interval = Tuple[int, int]   # minutes since midnight, half-open [a, b)


def normalize(ivs: List[Interval]) -> List[Interval]:
    out: List[Interval] = []
    for a, b in sorted(iv for iv in ivs if iv[1] > iv[0]):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def subtract(ivs: List[Interval], minus: List[Interval]) -> List[Interval]:
    res = normalize(ivs)
    for c, d in normalize(minus):
        nxt: List[Interval] = []
        for a, b in res:
            if d <= a or c >= b:
                nxt.append((a, b))
                continue
            if a < c:
                nxt.append((a, c))
            if d < b:
                nxt.append((d, b))
        res = nxt
    return res


def intersect(ivs: List[Interval], window: Interval) -> List[Interval]:
    w0, w1 = window
    return normalize([(max(a, w0), min(b, w1)) for a, b in ivs])


def total(ivs: List[Interval]) -> int:
    return sum(b - a for a, b in normalize(ivs))


def overlap(x: List[Interval], y: List[Interval]) -> int:
    return total(x) + total(y) - total(x + y)


def fmt_ivs(ivs: List[Interval]) -> str:
    return ", ".join(f"{fmt_min(a)}–{fmt_min(b)}" for a, b in normalize(ivs)) or "—"


def iso_week(d: dt.date, week_start: int = 0) -> dt.date:
    """Start date of the week containing d (week_start: 0=Monday … 6=Sunday)."""
    return d - dt.timedelta(days=(d.weekday() - week_start) % 7)
