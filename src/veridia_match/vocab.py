"""Canonical vocabulary and alias resolution.

Buyers do not type "stainless steel"; they type "SS304", "aluminum", "ISO9001".
We map those to the exact strings used in the dataset. We NEVER auto-correct
typos: a wrong guess would silently match the wrong manufacturers. A typo gets a
"did you mean ...?" suggestion instead.
"""
from __future__ import annotations

import difflib
import re
import unicodedata

PROCESSES = ("CNC milling", "CNC turning", "grinding", "welding", "sheet metal",
             "EDM", "forging", "casting", "injection moulding")
MATERIALS = ("aluminium", "copper", "stainless steel", "ABS", "cast iron",
             "mild steel", "titanium", "nylon", "brass")
CERTIFICATIONS = ("ISO 9001", "ISO 13485", "IATF 16949", "AS9100", "ISO 14001")

_CNC = ("CNC milling", "CNC turning")

# key = squashed text (lowercase, letters+digits only). value = canonical term(s).
_RAW_ALIASES = {
    "process": {
        "cnc": _CNC, "cncmachining": _CNC, "machining": _CNC, "machined": _CNC,
        "cncmachined": _CNC, "cncparts": _CNC,
        "milling": ("CNC milling",), "cncmilling": ("CNC milling",),
        "turning": ("CNC turning",), "turned": ("CNC turning",), "milled": ("CNC milling",), "cncturning": ("CNC turning",), "lathe": ("CNC turning",),
        "sheetmetal": ("sheet metal",), "sheetmetalwork": ("sheet metal",),
        "sheetmetalfabrication": ("sheet metal",), "sheetmetalparts": ("sheet metal",),
        "wireedm": ("EDM",), "electricaldischargemachining": ("EDM",),
        "diecasting": ("casting",), "injectionmolding": ("injection moulding",),
        "moulding": ("injection moulding",), "molding": ("injection moulding",),
    },
    "material": {
        "aluminum": ("aluminium",), "alu": ("aluminium",), "aluminiumalloy": ("aluminium",),
        "aluminumalloy": ("aluminium",), "6061": ("aluminium",), "al6061": ("aluminium",),
        "7075": ("aluminium",), "al7075": ("aluminium",), "aluminium6061": ("aluminium",),
        "stainless": ("stainless steel",), "ss": ("stainless steel",), "ss304": ("stainless steel",),
        "ss316": ("stainless steel",), "304": ("stainless steel",), "316": ("stainless steel",),
        "316l": ("stainless steel",), "ss316l": ("stainless steel",), "inox": ("stainless steel",),
        "mildsteel": ("mild steel",), "lowcarbonsteel": ("mild steel",),
        "pa6": ("nylon",), "pa66": ("nylon",), "polyamide": ("nylon",),
        "ti": ("titanium",), "cu": ("copper",),
    },
    "certification": {
        "iso90012015": ("ISO 9001",), "9001": ("ISO 9001",),
        "iso134852016": ("ISO 13485",), "13485": ("ISO 13485",),
        "iatf": ("IATF 16949",), "16949": ("IATF 16949",),
        "as9100d": ("AS9100",), "iso140012015": ("ISO 14001",), "14001": ("ISO 14001",),
    },
}
_CANON = {"process": PROCESSES, "material": MATERIALS, "certification": CERTIFICATIONS}


def squash(text: object) -> str:
    """'ISO 9001:2015' -> 'iso90012015'. Case, spacing and punctuation never matter."""
    t = unicodedata.normalize("NFKC", str(text)).lower()
    return re.sub(r"[^a-z0-9]+", "", t)


def _build_tables() -> dict[str, dict[str, tuple[str, ...]]]:
    tables: dict[str, dict[str, tuple[str, ...]]] = {}
    for kind, canon in _CANON.items():
        t = {squash(c): (c,) for c in canon}
        t.update(_RAW_ALIASES[kind])
        tables[kind] = t
    return tables


TABLES = _build_tables()


class UnknownTerm(ValueError):
    def __init__(self, kind: str, term: str, suggestions: list[str]):
        self.kind, self.term, self.suggestions = kind, term, suggestions
        hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        super().__init__(f"unknown {kind} {term!r}.{hint}")


def resolve(kind: str, term: object) -> tuple[str, ...]:
    """Return canonical term(s) for a buyer's word, or raise UnknownTerm with suggestions."""
    key = squash(term)
    table = TABLES[kind]
    if key and key in table:
        return table[key]
    close = difflib.get_close_matches(key, list(table), n=5, cutoff=0.72) if key else []
    suggestions: list[str] = []
    for k in close:
        for c in table[k]:
            if c not in suggestions:
                suggestions.append(c)
    raise UnknownTerm(kind, str(term)[:60], suggestions[:3])
