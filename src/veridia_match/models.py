"""The buyer's requirement, validated.

Everything a buyer (or an AI model, or a script) sends passes through
`Requirement.from_dict`. It either returns a clean, immutable Requirement or
raises InvalidRequirement listing EVERY problem at once with a hint to fix it,
so a bad input never reaches the matching logic and never produces a silently
wrong answer.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from . import config
from .vocab import UnknownTerm, resolve

KEY_ALIASES = {
    "material": "materials", "process": "processes", "cert": "certifications",
    "certs": "certifications", "certification": "certifications", "qty": "quantity",
    "weeks": "max_lead_weeks", "max_weeks": "max_lead_weeks", "lead_time_weeks": "max_lead_weeks",
    "deadline_weeks": "max_lead_weeks", "id": "label", "name": "label",
}
ALLOWED_KEYS = {"materials", "processes", "certifications", "quantity", "batches_per_month",
                "max_lead_weeks", "horizon_months", "priority", "top_n", "as_of", "label"}


class InvalidRequirement(ValueError):
    """`issues` is a list of {field, problem, hint} dicts."""

    def __init__(self, issues: list[dict]):
        self.issues = issues
        super().__init__("; ".join(f"{i['field']}: {i['problem']}" for i in issues))


def _num(value, name, lo, hi, issues, *, integer=True):
    """Parse a number from int/float/'3,000'/'3k'. Reject bool, NaN, inf, out of range."""
    if isinstance(value, bool) or value is None:
        issues.append({"field": name, "problem": f"expected a number, got {value!r}", "hint": f"use a number between {lo} and {hi}"})
        return None
    if isinstance(value, str):
        s = value.strip().lower().replace(",", "").replace("_", "")
        mult = 1
        if s.endswith("k"):
            s, mult = s[:-1], 1000
        try:
            value = float(s) * mult
        except ValueError:
            issues.append({"field": name, "problem": f"{value!r} is not a number", "hint": "e.g. 3000 or 3k"})
            return None
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        issues.append({"field": name, "problem": "not a finite number", "hint": f"use a number between {lo} and {hi}"})
        return None
    if integer and float(value) != int(value):
        issues.append({"field": name, "problem": f"{value} is not a whole number", "hint": "use a whole number"})
        return None
    v = int(value) if integer else float(value)
    if not (lo <= v <= hi):
        hint = f"must be at least {lo}" if v < lo else "if this is real, split it into smaller requests; otherwise check for a typo"
        issues.append({"field": name, "problem": f"{v} is outside the supported range {lo}-{hi}", "hint": hint})
        return None
    return v


def _as_list(value, name, issues) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        parts = re.split(r"[;,]", value)
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        issues.append({"field": name, "problem": f"expected text or a list, got {type(value).__name__}", "hint": "e.g. 'ISO 9001, AS9100'"})
        return []
    if len(parts) > 10:
        issues.append({"field": name, "problem": "more than 10 items", "hint": "narrow it down"})
        return []
    out = []
    for p in parts:
        if not isinstance(p, str):
            issues.append({"field": name, "problem": f"item {p!r} is not text", "hint": "use plain text"})
            continue
        p = p.strip()
        if len(p) > 80:
            issues.append({"field": name, "problem": "an item is longer than 80 characters", "hint": "use short names"})
            continue
        if p:
            out.append(p)
    return out


def _resolve_all(kind, name, terms, issues) -> tuple[list[str], list[str]]:
    out: list[str] = []
    notes: list[str] = []
    for t in terms:
        try:
            canon = resolve(kind, t)
        except UnknownTerm as e:
            issues.append({"field": name, "problem": f"unrecognised {kind} {t[:60]!r}",
                           "hint": (f"did you mean {', '.join(e.suggestions)}?" if e.suggestions else f"see /vocab for the supported {kind}s")})
            continue
        for c in canon:
            if c not in out:
                out.append(c)
        if len(canon) > 1:
            notes.append(f"'{t}' means any of: {', '.join(canon)}")
        elif canon[0].lower().replace(" ", "") != t.lower().replace(" ", ""):
            notes.append(f"'{t}' read as {canon[0]}")
    return out, notes


@dataclass(frozen=True)
class Requirement:
    materials: tuple[str, ...]            # manufacturer must handle ALL of these
    processes: tuple[str, ...]            # manufacturer must offer AT LEAST ONE of these
    certifications: tuple[str, ...] = ()  # manufacturer must hold ALL of these, valid at delivery
    quantity: int = 1                     # parts per batch
    batches_per_month: float = 1.0        # how often a batch is needed (capacity check)
    max_lead_weeks: int | None = None     # None = no deadline
    horizon_months: int = config.DEFAULT_HORIZON_MONTHS
    priority: str = "balanced"
    top_n: int = config.DEFAULT_TOP_N
    as_of: date = config.DEFAULT_AS_OF
    label: str = "request"
    notes: tuple[str, ...] = field(default=(), compare=False)  # how inputs were interpreted

    @property
    def monthly_need(self) -> float:
        return self.quantity * self.batches_per_month

    def canonical(self) -> dict:
        return {
            "materials": sorted(self.materials), "processes": sorted(self.processes),
            "certifications": sorted(self.certifications), "quantity": self.quantity,
            "batches_per_month": self.batches_per_month, "max_lead_weeks": self.max_lead_weeks,
            "horizon_months": self.horizon_months, "priority": self.priority,
            "top_n": self.top_n, "as_of": self.as_of.isoformat(),
        }

    def fingerprint(self) -> str:
        blob = json.dumps(self.canonical(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()[:12]

    def replace(self, **changes) -> "Requirement":
        """Change part of a requirement mid-conversation. Re-validates everything."""
        base = {k: list(v) if isinstance(v, tuple) else v for k, v in self.canonical().items()}
        base["label"] = self.label
        base.update(changes)
        return Requirement.from_dict(base)

    @classmethod
    def from_dict(cls, raw: object) -> "Requirement":
        issues: list[dict] = []
        if not isinstance(raw, dict):
            raise InvalidRequirement([{"field": "(body)", "problem": "requirement must be a JSON object", "hint": "see examples/german_buyer.json"}])
        data: dict = {}
        for k, v in raw.items():
            key = KEY_ALIASES.get(str(k).lower(), str(k).lower())
            if key not in ALLOWED_KEYS:
                close = difflib.get_close_matches(key, sorted(ALLOWED_KEYS), n=1)
                issues.append({"field": str(k)[:40], "problem": "unknown field",
                               "hint": f"did you mean '{close[0]}'?" if close else f"allowed: {', '.join(sorted(ALLOWED_KEYS))}"})
                continue
            data[key] = v

        notes: list[str] = []
        mats, n1 = _resolve_all("material", "materials", _as_list(data.get("materials"), "materials", issues), issues)
        procs, n2 = _resolve_all("process", "processes", _as_list(data.get("processes"), "processes", issues), issues)
        certs, n3 = _resolve_all("certification", "certifications", _as_list(data.get("certifications"), "certifications", issues), issues)
        notes += n1 + n2 + n3
        if "materials" not in data or (not mats and not any(i["field"] == "materials" for i in issues)):
            issues.append({"field": "materials", "problem": "required", "hint": "e.g. 'aluminium'"})
        if "processes" not in data or (not procs and not any(i["field"] == "processes" for i in issues)):
            issues.append({"field": "processes", "problem": "required", "hint": "e.g. 'CNC machining'"})

        qty = _num(data["quantity"], "quantity", 1, config.MAX_QUANTITY, issues) if "quantity" in data else None
        if "quantity" not in data:
            issues.append({"field": "quantity", "problem": "required", "hint": "parts per batch, e.g. 3000"})
        bpm = _num(data.get("batches_per_month", 1.0), "batches_per_month", 0.1, 30, issues, integer=False)
        weeks = None
        if data.get("max_lead_weeks") is not None:
            weeks = _num(data["max_lead_weeks"], "max_lead_weeks", 1, config.MAX_LEAD_WEEKS, issues)
        horizon = _num(data.get("horizon_months", config.DEFAULT_HORIZON_MONTHS), "horizon_months", 1, 120, issues)
        top_n = _num(data.get("top_n", config.DEFAULT_TOP_N), "top_n", 1, 50, issues)

        priority = data.get("priority", "balanced")
        if not isinstance(priority, str) or priority not in config.WEIGHTS:   # str check first: lists/dicts are unhashable
            issues.append({"field": "priority", "problem": f"{str(priority)[:30]!r} is not a priority", "hint": f"use one of {', '.join(config.WEIGHTS)}"})

        as_of = data.get("as_of", config.DEFAULT_AS_OF)
        if isinstance(as_of, datetime):
            as_of = as_of.date()
        if isinstance(as_of, str):
            try:
                as_of = date.fromisoformat(as_of.strip())
            except ValueError:
                issues.append({"field": "as_of", "problem": f"{as_of[:20]!r} is not a date", "hint": "use YYYY-MM-DD"})
                as_of = config.DEFAULT_AS_OF
        if not isinstance(as_of, date) or not (2000 <= as_of.year <= 2100):
            issues.append({"field": "as_of", "problem": "date out of range", "hint": "use a date between 2000 and 2100"})
            as_of = config.DEFAULT_AS_OF

        label = str(data.get("label", "request"))
        label = re.sub(r"[^A-Za-z0-9 _.\-]", "", label)[:64].strip() or "request"

        if issues:
            raise InvalidRequirement(issues)
        return cls(tuple(mats), tuple(procs), tuple(certs), qty, float(bpm), weeks, horizon,
                   priority, top_n, as_of, label, tuple(notes))
