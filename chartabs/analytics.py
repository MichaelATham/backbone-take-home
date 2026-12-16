"""Calculations over a patient abstraction. Pure functions; no text parsing here.

Uncertainty is carried, not hidden: every count/total has a low and a high value.
  low  = only what the record establishes
  high = also counting encounters whose presence or minutes are unresolved
A weekly goal is *met* if the low values meet it, *not met* if even the high values
fall short, and *cannot be determined* otherwise.
"""
from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

from . import config as C
from .textutil import iso_week

D = dt.date.fromisoformat


def period(ab: Dict, start: Optional[str] = None, end: Optional[str] = None) -> Tuple[dt.date, dt.date, str]:
    ep = ab.get("episode") or {}
    dates = [e["date"] for e in ab["encounters"] if e["date"]]
    s = start or ep.get("start") or (min(dates) if dates else None)
    e = end or ep.get("end") or (max(dates) if dates else None)
    basis = "question" if start else ("treatment-plan episode" if ep.get("start") else "span of documented encounters")
    return D(s), D(e), basis


def plan_on(ab: Dict, day: dt.date) -> Optional[Dict]:
    best = None
    for p in ab.get("plans", []):
        f = p.get("effective_from")
        t = p.get("effective_to")
        if (f is None or D(f) <= day) and (t is None or day <= D(t)):
            best = p
    return best


def therapy_encounters(ab: Dict, start: dt.date, end: dt.date, services=None) -> List[Dict]:
    services = services or C.DEFAULT_THERAPY_SERVICES
    return [e for e in ab["encounters"] if e["date"] and start <= D(e["date"]) <= end
            and e["service"] in services]


# ---------------------------------------------------------------- sessions (counts)
def session_summary(ab: Dict, start: dt.date, end: dt.date) -> Dict:
    inside = [e for e in ab["encounters"] if e["date"] and start <= D(e["date"]) <= end]
    attended = [e for e in inside if e["therapy_service"] and e["status"] == "attended"]
    unresolved = [e for e in inside if e["therapy_service"] and e["status"] == "unresolved"]
    by_type = Counter(e["service"] for e in attended)
    by_type_hi = Counter(e["service"] for e in attended + unresolved)
    days = sorted({e["date"] for e in attended})
    days_hi = sorted({e["date"] for e in attended + unresolved})
    excluded = [e for e in inside if e not in attended and e not in unresolved]
    return {"attended": attended, "unresolved": unresolved, "excluded": excluded,
            "by_type": dict(by_type), "by_type_high": dict(by_type_hi),
            "total_low": len(attended), "total_high": len(attended) + len(unresolved),
            "days_low": days, "days_high": days_hi}


# ---------------------------------------------------------------- weeks
def weeks(ab: Dict, start: Optional[dt.date] = None, end: Optional[dt.date] = None) -> List[Dict]:
    if start is None or end is None:
        s, e, _ = period(ab)
        start, end = start or s, end or e
    plans = ab.get("plans", [])
    wstart = plans[0]["week_start"] if plans else 0
    out = []
    ws = iso_week(start, wstart)
    while ws <= end:
        we = ws + dt.timedelta(days=6)
        lo, hi = max(ws, start), min(we, end)
        plan = plan_on(ab, lo)
        later_plans = [p for p in plans if p.get("effective_from") and lo < D(p["effective_from"]) <= hi]
        day_svcs = plan["therapy_day_services"] if plan else C.DEFAULT_THERAPY_SERVICES
        min_svcs = plan["minute_services"] if plan else C.DEFAULT_THERAPY_SERVICES
        encs = [x for x in ab["encounters"] if x["date"] and lo <= D(x["date"]) <= hi]
        contrib, uncertain = [], []
        days_low, days_high = set(), set()
        m_lo = m_hi = 0
        for x in encs:
            if x["service"] in day_svcs and x["status"] == "attended":
                days_low.add(x["date"]); days_high.add(x["date"])
            elif x["service"] in day_svcs and x["status"] == "unresolved":
                days_high.add(x["date"])
            if x["service"] in min_svcs and x["status"] in ("attended", "unresolved"):
                m_lo += x["minutes"]["low"]
                m_hi += x["minutes"]["high"]
                contrib.append(x)
                if not x["minutes"]["resolved"] or x["status"] == "unresolved":
                    uncertain.append(x)
        gd = plan["min_days"] if plan else None
        gm = plan["min_minutes"] if plan else None
        if plan is None:
            status = "no_goal"
        else:
            ok_lo = (gd is None or len(days_low) >= gd) and (gm is None or m_lo >= gm)
            bad_hi = (gd is not None and len(days_high) < gd) or (gm is not None and m_hi < gm)
            status = "met" if ok_lo else ("not_met" if bad_hi else "undetermined")
        short = []
        if plan and gd is not None and len(days_high) < gd:
            short.append(f"therapy days {len(days_high)} < {gd}")
        if plan and gm is not None and m_hi < gm:
            short.append(f"minutes {m_hi} < {gm}")
        out.append({
            "week_start": ws.isoformat(), "week_end": we.isoformat(),
            "period_start": lo.isoformat(), "period_end": hi.isoformat(),
            "in_period_days": (hi - lo).days + 1, "partial": (hi - lo).days + 1 < 7,
            "plan_id": plan["plan_id"] if plan else None,
            "plan_changes_mid_week": [p["plan_id"] for p in later_plans],
            "goal_days": gd, "goal_minutes": gm,
            "days_low": len(days_low), "days_high": len(days_high),
            "therapy_dates": sorted(days_high),
            "minutes_low": m_lo, "minutes_high": m_hi,
            "status": status, "shortfall": short,
            "contributing": [x["key"] for x in contrib],
            "uncertain": [x["key"] for x in uncertain],
        })
        ws = we + dt.timedelta(days=1)
    return out


def weekly_rows(ab: Dict) -> List[Dict]:
    """Materialised form stored in SQLite for collection-wide queries."""
    if not ab["encounters"]:
        return []
    return [{k: w[k] for k in ("week_start", "week_end", "in_period_days", "plan_id", "goal_days",
                               "goal_minutes", "days_low", "days_high", "minutes_low", "minutes_high", "status")}
            for w in weeks(ab)]


def consecutive_below(ws: List[Dict]) -> Dict:
    definite, possible = [], []
    for a, b in zip(ws, ws[1:]):
        sa, sb = a["status"], b["status"]
        if sa == "not_met" and sb == "not_met":
            definite.append((a["week_start"], b["week_start"]))
        elif {sa, sb} <= {"not_met", "undetermined"}:
            possible.append((a["week_start"], b["week_start"]))
    verdict = "yes" if definite else ("depends_on_unresolved" if possible else "no")
    return {"verdict": verdict, "definite_pairs": definite, "possible_pairs": possible}


# ---------------------------------------------------------------- plan change
def plan_periods(ab: Dict, start: dt.date, end: dt.date) -> List[Dict]:
    out = []
    for p in ab.get("plans", []):
        f = D(p["effective_from"]) if p.get("effective_from") else start
        t = D(p["effective_to"]) if p.get("effective_to") else end
        lo, hi = max(f, start), min(t, end)
        if lo > hi:
            continue
        ss = session_summary(ab, lo, hi)
        wk = weeks(ab, lo, hi)
        mins_lo = sum(e["minutes"]["low"] for e in ss["attended"])
        mins_hi = sum(e["minutes"]["high"] for e in ss["attended"] + ss["unresolved"])
        n_days = (hi - lo).days + 1
        out.append({"plan_id": p["plan_id"], "from": lo.isoformat(), "to": hi.isoformat(),
                    "goal_days": p["min_days"], "goal_minutes": p["min_minutes"],
                    "sessions_by_type": ss["by_type"], "sessions": ss["total_low"],
                    "therapy_days": len(ss["days_low"]), "minutes_low": mins_lo, "minutes_high": mins_hi,
                    "calendar_days": n_days,
                    "minutes_per_7_days": (round(mins_lo * 7 / n_days, 1), round(mins_hi * 7 / n_days, 1)),
                    "weeks_met": sum(w["status"] == "met" for w in wk), "weeks": len(wk)})
    return out


# ---------------------------------------------------------------- symptom course
def symptom_course(ab: Dict) -> Dict:
    measures = ab.get("measures", [])
    by_inst = defaultdict(list)
    for m in measures:
        by_inst[m["instrument"]].append(m)
    series = {}
    for inst, ms in by_inst.items():
        ms = sorted(ms, key=lambda m: m["completed"] or "")
        first, last = ms[0], ms[-1]
        delta = last["score"] - first["score"]
        pct = round(100 * -delta / first["score"], 1) if first["score"] else None
        steps = [{"from": a["completed"], "to": b["completed"], "change": b["score"] - a["score"]}
                 for a, b in zip(ms, ms[1:])]
        series[inst] = {"points": ms, "first": first, "last": last, "change": delta,
                        "pct_reduction": pct, "steps": steps,
                        "monotonic_decrease": all(s["change"] < 0 for s in steps) if steps else None}
    obs = ab.get("observations", [])
    by_domain = defaultdict(list)
    for o in obs:
        for d in o["domains"]:
            by_domain[d].append(o)
    meds = [e for e in ab["encounters"] if e["service"] == "medication_management" and e["status"] == "attended"]
    added = [e for e in ab["encounters"] if e["reasons"] and e["status"] == "attended"]
    return {"series": series, "observations_by_domain": dict(by_domain), "medication_visits": meds,
            "contacts_with_reason": added,
            "instruments_present": sorted(by_inst), "copies": [(m["primary_source"], c) for m in measures for c in m["copies"]]}
