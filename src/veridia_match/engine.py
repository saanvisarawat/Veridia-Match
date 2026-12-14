"""Matching = hard rules (who is allowed) + transparent scoring (who is best).

Design rule: AI is NOT used here. Ranking must be reproducible and explainable
line by line, so it is plain arithmetic over numbers in config.py.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import config
from .data import BUYER_VISIBLE_FLAGS, Dataset, Manufacturer
from .models import Requirement

# Order matters: it is the order of the "funnel" shown to the buyer.
CHECK_LABELS = {
    "material": "handle the material",
    "process": "offer the process",
    "cert_held": "hold the certification(s)",
    "cert_valid": "have a certificate valid at delivery",
    "lead_time": "meet the lead-time limit",
    "qty_min": "accept an order this small (MOQ)",
    "qty_max": "accept an order this large",
    "capacity": "have the monthly capacity",
}
CHECKS = tuple(CHECK_LABELS)
RELAXABLE = {"cert_valid", "lead_time", "qty_min", "qty_max", "capacity"}  # near-miss candidates


@dataclass(frozen=True)
class Failure:
    check: str
    detail: str
    unknown: bool = False   # True = we could not verify (missing data), not that it failed


@dataclass
class Match:
    m: Manufacturer
    score: float
    factors: list[dict]
    why: list[str]
    warnings: list[str]
    delivery: date | None          # None when the manufacturer's lead time is unknown
    rank: int = 0
    notes: list[str] = field(default_factory=list)  # coordination notes (contention)


@dataclass
class Outcome:
    req: Requirement
    passing: list[Match]
    needs_confirmation: list[tuple[Manufacturer, list[Failure]]]
    near_misses: list[tuple[Manufacturer, Failure]]
    funnel: list[dict]
    total: int
    stale_warning: str | None
    dataset_sha: str = ""


# --- helpers ---------------------------------------------------------------------
def add_months(d: date, n: int) -> date:
    y, mo = divmod(d.month - 1 + n, 12)
    year, month = d.year + y, mo + 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(d.day, last))


def months_between(a: date, b: date) -> float:
    return (b - a).days / 30.4375


def _clamp(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def delivery_date(m: Manufacturer, req: Requirement) -> date | None:
    """as_of + lead time, or None when the lead time is unknown (we never pretend it is 0 weeks)."""
    return None if m.lead_weeks is None else req.as_of + timedelta(weeks=m.lead_weeks)


# --- hard rules --------------------------------------------------------------------
def evaluate(m: Manufacturer, req: Requirement) -> list[Failure]:
    f: list[Failure] = []
    miss = [x for x in req.materials if x not in m.materials]
    if miss:
        f.append(Failure("material", f"does not list {', '.join(miss)}"))
    if not set(req.processes) & set(m.processes):
        f.append(Failure("process", f"offers {', '.join(m.processes)}; need {' or '.join(req.processes)}"))
    if req.certifications:
        missing = [c for c in req.certifications if c not in m.certifications]
        if missing:
            f.append(Failure("cert_held", f"does not hold {', '.join(missing)}"))
        elif m.cert_expiry is None:
            f.append(Failure("cert_valid", "certificate expiry date not on file", unknown=True))
        elif m.cert_expiry < req.as_of:
            f.append(Failure("cert_valid", f"certificate expired {m.cert_expiry}"))
        elif m.lead_weeks is None:
            # Valid today, but we cannot say whether it is still valid on a delivery date we do not know.
            f.append(Failure("cert_valid", f"certificate valid until {m.cert_expiry}, but with no lead time on file we cannot confirm it covers delivery", unknown=True))
        else:
            d = delivery_date(m, req)
            if m.cert_expiry < d:
                f.append(Failure("cert_valid", f"certificate expires {m.cert_expiry}, before delivery ({d})"))
    if req.max_lead_weeks is not None:
        if m.lead_weeks is None:
            f.append(Failure("lead_time", "lead time not on file", unknown=True))
        elif m.lead_weeks > req.max_lead_weeks:
            f.append(Failure("lead_time", f"{m.lead_weeks} weeks is longer than the {req.max_lead_weeks}-week limit"))
    if req.quantity < m.min_qty:
        f.append(Failure("qty_min", f"minimum order {m.min_qty:,} is above {req.quantity:,}"))
    if req.quantity > m.max_qty:
        f.append(Failure("qty_max", f"maximum order {m.max_qty:,} is below {req.quantity:,}"))
    if m.capacity < req.monthly_need:
        f.append(Failure("capacity", f"capacity {m.capacity:,}/month is below the {req.monthly_need:,.0f}/month needed"))
    return f


# --- scoring -----------------------------------------------------------------------
def score(m: Manufacturer, req: Requirement) -> Match:
    d = delivery_date(m, req)
    ref = req.max_lead_weeks or config.LEAD_REF_WEEKS
    factors: list[dict] = []
    why: list[str] = []
    warn: list[str] = []

    speed = 0.0 if m.lead_weeks is None else _clamp(1 - m.lead_weeks / ref)
    factors.append({"name": "speed", "value": speed})
    if m.lead_weeks is None:
        warn.append("No lead time on file: speed scored as 0 until confirmed.")
    elif req.max_lead_weeks:
        why.append(f"Lead time {m.lead_weeks} wks vs {req.max_lead_weeks}-wk limit ({req.max_lead_weeks - m.lead_weeks} wks to spare).")
    else:
        why.append(f"Lead time {m.lead_weeks} wks.")

    rel = 0.0 if m.on_time is None else _clamp((m.on_time - config.ON_TIME_FLOOR) / (100 - config.ON_TIME_FLOOR))
    factors.append({"name": "reliability", "value": rel})
    tag = "" if m.on_time_source == "reported" else " (estimated from rating " + m.rating + ")"
    why.append(f"On-time delivery {m.on_time:.1f}%{tag}, rating {m.rating}." if m.on_time is not None else "On-time delivery unknown.")

    if req.certifications and m.cert_expiry and d is not None:
        runway = months_between(d, m.cert_expiry)
        factors.append({"name": "cert_runway", "value": _clamp(runway / req.horizon_months)})
        why.append(f"{', '.join(req.certifications)} valid until {m.cert_expiry} ({runway:.0f} months after delivery).")
        horizon_end = add_months(req.as_of, req.horizon_months)
        if m.cert_expiry < horizon_end:
            warn.append(f"Certificate expires {m.cert_expiry}, before your {req.horizon_months}-month supply horizon ends ({horizon_end}). Ask for renewal evidence.")

    ratio = m.capacity / req.monthly_need
    if ratio < 1.25:
        warn.append(f"Capacity barely covers your need ({ratio:.2f}x): little room for rework, a second batch or growth.")
    if req.max_lead_weeks and m.lead_weeks == req.max_lead_weeks:
        warn.append("Lead time equals your limit: no buffer for delay.")
    factors.append({"name": "capacity", "value": _clamp((ratio - 1) / (config.CAPACITY_RATIO_FULL - 1))})
    why.append(f"Capacity {m.capacity:,}/month vs {req.monthly_need:,.0f} needed ({ratio:.1f}x).")

    if m.last_audit:
        age = months_between(m.last_audit, req.as_of)
        factors.append({"name": "audit", "value": _clamp(1 - age / config.AUDIT_FULL_STALE_MONTHS)})
        why.append(f"Last audit {m.last_audit} ({max(age, 0):.0f} months ago).")
        if age > config.AUDIT_WARN_MONTHS:
            warn.append(f"Last audit was {age:.0f} months ago.")
    else:
        factors.append({"name": "audit", "value": 0.0})
        warn.append("No audit date on file.")

    weights = {k: v for k, v in config.WEIGHTS[req.priority].items() if k in {f["name"] for f in factors}}
    total_w = sum(weights.values())
    for f in factors:
        w = weights[f["name"]] / total_w
        f["weight"] = round(w, 4)
        f["points"] = round(w * f["value"] * 100, 2)
        f["value"] = round(f["value"], 4)
    total = round(sum(f["points"] for f in factors), 2)

    for flag in m.flags:
        if flag in BUYER_VISIBLE_FLAGS:
            text = BUYER_VISIBLE_FLAGS[flag]
            if flag == "ID_COLLISION":
                text += f" (Other: {'; '.join(m.shares_id_with)})"
            warn.append(text)
    return Match(m, total, factors, why, warn, d)


# --- the main entry point ---------------------------------------------------------------
def run(req: Requirement, ds: Dataset) -> Outcome:
    passing: list[Match] = []
    unconfirmed: list[tuple[Manufacturer, list[Failure]]] = []
    near: list[tuple[Manufacturer, Failure]] = []
    survivors = {c: 0 for c in CHECKS}

    for m in ds.manufacturers:
        fails = evaluate(m, req)
        failed = {x.check for x in fails}
        # funnel: count manufacturers that cleared every check up to and including this one
        for i, c in enumerate(CHECKS):
            if not failed & set(CHECKS[: i + 1]):
                survivors[c] += 1
        if not fails:
            passing.append(score(m, req))
        elif all(x.unknown for x in fails):
            unconfirmed.append((m, fails))
        elif len(fails) == 1 and fails[0].check in RELAXABLE:
            near.append((m, fails[0]))

    # Deterministic order: score, then faster, then more reliable, then id.
    passing.sort(key=lambda x: (-x.score, x.m.lead_weeks if x.m.lead_weeks is not None else 999, -(x.m.on_time or 0), x.m.uid))
    for i, mt in enumerate(passing, 1):
        mt.rank = i
    unconfirmed.sort(key=lambda t: t[0].uid)
    near.sort(key=lambda t: (t[1].check, t[0].uid))

    skip = set()
    if not req.certifications:
        skip |= {"cert_held", "cert_valid"}
    if req.max_lead_weeks is None:
        skip.add("lead_time")
    funnel = [{"stage": f"{survivors[c]:,} {CHECK_LABELS[c]}", "remaining": survivors[c], "check": c}
              for c in CHECKS if c not in skip]
    newest = ds.newest_audit
    stale = None
    if newest and (req.as_of - newest).days > config.STALE_DATA_DAYS:
        stale = (f"The newest record in the dataset is from {newest}, {(req.as_of - newest).days} days before {req.as_of}. "
                 "Certificates may have changed since: verify before ordering.")
    return Outcome(req, passing, unconfirmed, near, funnel, len(ds.manufacturers), stale, ds.sha)


def _card(mt: Match) -> dict:
    m = mt.m
    return {
        "rank": mt.rank, "id": m.uid, "source_id": m.source_id, "name": m.name,
        "location": f"{m.city}, {m.state}", "score": mt.score,
        "lead_weeks": m.lead_weeks, "delivery_by": mt.delivery.isoformat() if mt.delivery else None,
        "on_time_pct": m.on_time, "on_time_source": m.on_time_source,
        "capacity_per_month": m.capacity, "order_range": [m.min_qty, m.max_qty],
        "certifications": list(m.certifications),
        "certificate_valid_until": m.cert_expiry.isoformat() if m.cert_expiry else None,
        "why": mt.why, "warnings": mt.warnings + mt.notes, "score_breakdown": mt.factors,
    }


def summarise(out: Outcome, shown: list[Match]) -> str:
    r = out.req
    need = f"{r.quantity:,} x {'/'.join(r.materials)} via {' or '.join(r.processes)}"
    if r.certifications:
        need += f", {' + '.join(r.certifications)}"
    if r.max_lead_weeks:
        need += f", within {r.max_lead_weeks} weeks"
    if not out.passing:
        return f"No manufacturer meets every requirement for {need}. See 'suggestions' for what to relax."
    best = shown[0]
    return (f"{len(out.passing)} of {out.total:,} manufacturers meet every requirement for {need}. "
            f"Top match: {best.m.name} ({best.m.city}), score {best.score:.0f}/100, {best.m.lead_weeks} weeks.")


def suggestions(out: Outcome) -> list[str]:
    s: list[str] = []
    by_check: dict[str, list[tuple[Manufacturer, Failure]]] = {}
    for m, f in out.near_misses:
        by_check.setdefault(f.check, []).append((m, f))
    r = out.req
    if (c := by_check.get("lead_time")):
        nxt = min((m.lead_weeks for m, _ in c if m.lead_weeks), default=None)
        s.append(f"{len(c)} more manufacturers fail ONLY on lead time; the closest needs {nxt} weeks (your limit: {r.max_lead_weeks}).")
    if (c := by_check.get("cert_valid")):
        s.append(f"{len(c)} more fail ONLY because their certificate expires or expired before delivery; ask them whether renewal is done.")
    if (c := by_check.get("qty_min")):
        s.append(f"{len(c)} more fail ONLY on minimum order size; a larger first batch would qualify them.")
    if (c := by_check.get("qty_max")):
        s.append(f"{len(c)} more fail ONLY because {r.quantity:,} exceeds their maximum order; splitting the batch would qualify them.")
    if (c := by_check.get("capacity")):
        s.append(f"{len(c)} more fail ONLY on monthly capacity; fewer batches per month would qualify them.")
    if out.needs_confirmation:
        s.append(f"{len(out.needs_confirmation)} manufacturers could qualify but have missing data (see 'needs_confirmation').")
    return s


def render(out: Outcome) -> dict:
    """Turn an Outcome into the JSON-friendly answer shown to the buyer."""
    r = out.req
    shown = out.passing[: r.top_n]
    return {
        "provenance": {
            "engine_version": config.ENGINE_VERSION, "as_of": r.as_of.isoformat(),
            "request_fingerprint": r.fingerprint(), "dataset_sha": out.dataset_sha, "coordinated_with": [],
            "rules": "hard filters, then score = weighted sum of speed, reliability, certificate runway, capacity, audit recency",
            "priority": r.priority,
        },
        "requirement": {**r.canonical(), "label": r.label},
        "interpretation": list(r.notes),
        "summary": summarise(out, shown),
        "matches": [_card(x) for x in shown],
        "total_matching": len(out.passing),
        "funnel": out.funnel,
        "suggestions": suggestions(out),
        "needs_confirmation": [
            {"id": m.uid, "name": m.name, "location": f"{m.city}, {m.state}", "unverified": [f.detail for f in fs]}
            for m, fs in out.needs_confirmation[:10]],
        "near_misses": [
            {"id": m.uid, "name": m.name, "failed_only_on": f.check, "detail": f.detail}
            for m, f in out.near_misses[:10]],
        "warnings": ([out.stale_warning] if out.stale_warning else []) + (
            ["Only one manufacturer qualifies: single-source risk. See 'suggestions' and 'near_misses' for ways to widen the pool."]
            if len(out.passing) == 1 else []),
    }


def match(req: Requirement, ds: Dataset) -> dict:
    return render(run(req, ds))


def diff(old: dict, new: dict) -> dict:
    """What changed between two answers (used when a buyer changes their mind)."""
    changes = {k: [old["requirement"].get(k), v] for k, v in new["requirement"].items()
               if old["requirement"].get(k) != v}
    o = {m["id"]: m for m in old["matches"]}
    n = {m["id"]: m for m in new["matches"]}
    return {
        "requirement_changes": changes,
        "added": [{"id": i, "name": n[i]["name"], "rank": n[i]["rank"]} for i in n if i not in o],
        "removed": [{"id": i, "name": o[i]["name"], "was_rank": o[i]["rank"]} for i in o if i not in n],
        "moved": [{"id": i, "name": n[i]["name"], "from": o[i]["rank"], "to": n[i]["rank"]}
                  for i in n if i in o and o[i]["rank"] != n[i]["rank"]],
        "total_matching": [old["total_matching"], new["total_matching"]],
    }
