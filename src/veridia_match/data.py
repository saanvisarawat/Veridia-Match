"""Load the CSV and clean it WITHOUT silently changing facts.

Rule of thumb used throughout: never invent a value, never drop a row for a
cosmetic problem. Each problem gets one of three treatments:
  * KEEP + FLAG    the row stays, the flag follows it into any result it appears in
  * UNKNOWN        the bad value becomes None and the engine treats it as unknown
  * QUARANTINE     the row is unusable (e.g. no processes); it is excluded and listed
The result is a data-quality report you can print (`python -m veridia_match quality`).
"""
from __future__ import annotations

import csv
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import config
from .vocab import UnknownTerm, resolve

REQUIRED_COLUMNS = {
    "manufacturer_id", "name", "city", "state", "processes", "materials", "certifications",
    "certification_expiry", "last_audit_date", "min_order_qty", "max_order_qty",
    "capacity_units_per_month", "lead_time_weeks", "on_time_delivery_pct", "delivery_rating",
    "founded_year", "export_experience_years",
}
DEFAULT_CSV = Path(__file__).resolve().parents[2] / "data" / "veridia_manufacturers.csv"

# Flags that change what a buyer should believe about a result (shown to the buyer).
BUYER_VISIBLE_FLAGS = {
    "ID_COLLISION": "Its ID is shared with a different company in the dataset: confirm the company name before contacting.",
    "LEAD_TIME_MISSING": "No lead time on file.",
    "ON_TIME_INVALID": "Reported on-time % was impossible (>100%); estimated from its A/B/C delivery rating instead.",
}


class DatasetError(Exception):
    pass


@dataclass(frozen=True)
class Manufacturer:
    uid: str                       # unique key (source id, or id~2 for a repeated id)
    source_id: str
    name: str
    city: str
    state: str
    processes: tuple[str, ...]
    materials: tuple[str, ...]
    certifications: tuple[str, ...]
    cert_expiry: date | None       # ONE date in the file for all of a firm's certificates
    last_audit: date | None
    min_qty: int
    max_qty: int
    capacity: int                  # units per month
    lead_weeks: int | None
    on_time: float | None          # effective % used for scoring
    on_time_source: str            # "reported" | "imputed_from_rating" | "unknown"
    rating: str
    flags: tuple[str, ...] = ()
    shares_id_with: tuple[str, ...] = ()


@dataclass
class Dataset:
    manufacturers: list[Manufacturer]
    quarantined: list[dict]
    quality: dict
    sha: str
    newest_audit: date | None
    by_uid: dict = field(default_factory=dict)

    def __post_init__(self):
        self.by_uid = {m.uid: m for m in self.manufacturers}


def _split(raw: str, kind: str, flags: list[str]) -> tuple[str, ...]:
    out: list[str] = []
    for part in (raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        try:
            canon = resolve(kind, part)
        except UnknownTerm:
            flags.append(f"UNKNOWN_{kind.upper()}")
            canon = (part,)
        for c in canon:
            if c not in out:
                out.append(c)
    return tuple(out)


def _date(raw: str) -> date | None:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


def _int(raw: str) -> int | None:
    try:
        return int(float((raw or "").strip()))
    except ValueError:
        return None


def _float(raw: str) -> float | None:
    try:
        v = float((raw or "").strip())
    except ValueError:
        return None
    return v if v == v else None


def load_dataset(path: str | Path = DEFAULT_CSV) -> Dataset:
    path = Path(path)
    if not path.exists():
        raise DatasetError(f"dataset not found: {path}")
    raw_bytes = path.read_bytes()
    sha = hashlib.sha256(raw_bytes).hexdigest()[:12]
    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(text.splitlines())
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
    if missing:
        raise DatasetError(f"dataset is missing required columns: {sorted(missing)}")

    rows = list(reader)
    id_counts = Counter((r.get("manufacturer_id") or "").strip() for r in rows)
    seen: dict[str, int] = defaultdict(int)
    names_by_id: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        names_by_id[(r.get("manufacturer_id") or "").strip()].append((r.get("name") or "").strip())

    out: list[Manufacturer] = []
    quarantined: list[dict] = []
    issue_rows: dict[str, list[str]] = defaultdict(list)

    for line_no, r in enumerate(rows, start=2):
        sid = (r.get("manufacturer_id") or "").strip()
        name = (r.get("name") or "").strip()
        flags: list[str] = []
        reasons: list[str] = []

        if not sid:
            reasons.append("missing manufacturer_id")
        procs = _split(r.get("processes", ""), "process", flags)
        mats = _split(r.get("materials", ""), "material", flags)
        certs = _split(r.get("certifications", ""), "certification", flags)
        if not procs:
            reasons.append("no processes listed")
        if not mats:
            reasons.append("no materials listed")
        min_q, max_q, cap = _int(r.get("min_order_qty", "")), _int(r.get("max_order_qty", "")), _int(r.get("capacity_units_per_month", ""))
        if min_q is None or max_q is None or cap is None or min_q < 0 or max_q < 1 or cap < 1:
            reasons.append("order quantities or capacity missing/invalid")
        elif min_q > max_q:
            reasons.append("min_order_qty greater than max_order_qty")
        if reasons:
            quarantined.append({"line": line_no, "id": sid, "name": name, "reasons": reasons})
            for why in reasons:
                issue_rows[f"QUARANTINED: {why}"].append(sid or f"line {line_no}")
            continue

        # --- keep + flag -------------------------------------------------------
        uid, shares = sid, ()
        if id_counts[sid] > 1:
            seen[sid] += 1
            if seen[sid] > 1:
                uid = f"{sid}~{seen[sid]}"      # second company that reuses the ID gets a unique key
            shares = tuple(n for n in names_by_id[sid] if n != name)
            flags.append("ID_COLLISION")

        lead = _int(r.get("lead_time_weeks", ""))
        if lead is None or lead < 1:
            lead = None
            flags.append("LEAD_TIME_MISSING")

        on_time = _float(r.get("on_time_delivery_pct", ""))
        rating = (r.get("delivery_rating") or "").strip().upper()
        source = "reported"
        if on_time is None or not (0 <= on_time <= 100):
            flags.append("ON_TIME_INVALID")
            if rating in config.RATING_FALLBACK:
                on_time, source = config.RATING_FALLBACK[rating], "imputed_from_rating"
            else:
                on_time, source = None, "unknown"

        if cap < min_q:
            # Cannot even make one minimum order in a month. The engine can never match these (it needs
            # quantity >= MOQ and capacity >= quantity), but the data owner should confirm the figures.
            flags.append("CAPACITY_BELOW_MOQ")

        founded, export = _int(r.get("founded_year", "")), _int(r.get("export_experience_years", ""))
        if founded and export is not None and export > (2026 - founded):
            flags.append("EXPORT_EXCEEDS_AGE")   # recorded, deliberately NOT used in scoring

        expiry = _date(r.get("certification_expiry", ""))
        if certs and expiry is None:
            flags.append("CERT_EXPIRY_MISSING")

        m = Manufacturer(uid, sid, name, (r.get("city") or "").strip(), (r.get("state") or "").strip(),
                         procs, mats, certs, expiry, _date(r.get("last_audit_date", "")),
                         min_q, max_q, cap, lead, on_time, source, rating, tuple(dict.fromkeys(flags)), shares)
        out.append(m)
        for f in m.flags:
            issue_rows[f].append(uid)

    audits = [m.last_audit for m in out if m.last_audit]
    quality = {
        "rows_in_file": len(rows),
        "rows_usable": len(out),
        "rows_quarantined": len(quarantined),
        "issues": {k: {"count": len(v), "examples": v[:5]} for k, v in sorted(issue_rows.items())},
        "assumptions": [
            "certification_expiry is ONE date per manufacturer; we apply it to every certificate that manufacturer holds. Buyers should still ask for the actual certificate before ordering.",
            "capacity_units_per_month is treated as parts per month; the file does not say whether 'units' differ by process.",
            "lead_time_weeks is treated as the quoted time to deliver one order within [min_order_qty, max_order_qty].",
        ],
    }
    return Dataset(out, quarantined, quality, sha, max(audits) if audits else None)
