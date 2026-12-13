"""Two buyers arrive at the same time. What happens next?

Matching one buyer is a pure function, so two buyers can never corrupt each
other's answers. The real risk is on the SUPPLY side: both buyers' best
manufacturer can be the same factory, and that factory cannot serve both.
`match_many` therefore:
  1. matches every buyer independently (so results never depend on arrival order),
  2. finds manufacturers shortlisted by 2+ buyers whose combined monthly demand
     exceeds their monthly capacity,
  3. gives each contested manufacturer to the buyer who would lose most from
     missing out (fewest alternatives; then higher score; then label), and
  4. moves it below the uncontended options for the others, with a visible note.
Nothing is reserved or locked: it is advice until a buyer sends an enquiry.
"""
from __future__ import annotations

from . import config
from .data import Dataset
from .engine import Match, Outcome, _card, render, run
from .models import Requirement


def _shortlist(out: Outcome, demoted: set[str]) -> list[Match]:
    """Top N with contended manufacturers placed after the uncontended ones."""
    good = [x for x in out.passing if x.m.uid not in demoted]
    bad = [x for x in out.passing if x.m.uid in demoted]
    return (good + bad)[: out.req.top_n]


def match_many(reqs: list[Requirement], ds: Dataset) -> dict:
    # Arrival order must not matter, so sort by something intrinsic to the request.
    ordered = sorted(reqs, key=lambda r: (r.label, r.fingerprint()))
    labels = [r.label for r in ordered]
    if len(set(labels)) != len(labels):
        raise ValueError("each request in a batch needs a unique label")
    outs = {r.label: run(r, ds) for r in ordered}
    demoted: dict[str, set[str]] = {lab: set() for lab in labels}
    conflicts: dict[str, dict] = {}

    for _ in range(config.MAX_COORDINATION_PASSES):
        lists = {lab: _shortlist(outs[lab], demoted[lab]) for lab in labels}
        shown = {lab: {mt.m.uid for mt in lst} for lab, lst in lists.items()}
        # Contention is judged over EVERY qualifying manufacturer, not just the visible top N:
        # a manufacturer that is buyer B's only option must be protected even if buyer A
        # happens not to have it in the top 5 today.
        wanted: dict[str, list[str]] = {}
        for lab in labels:
            for mt in outs[lab].passing:
                wanted.setdefault(mt.m.uid, []).append(lab)
        changed = False
        won = {lab: 0 for lab in labels}
        for uid, buyers in sorted(wanted.items()):
            if len(buyers) < 2:
                continue
            cap = ds.by_uid[uid].capacity
            total = sum(outs[b].req.monthly_need for b in buyers)
            if total <= cap:
                continue

            def priority(b: str):
                score = next(x.score for x in outs[b].passing if x.m.uid == uid)
                # fewest alternatives first; then whoever has won fewer so far (spreads ties); then score; then label
                return (len(outs[b].passing), won[b], -score, b)

            awarded: list[str] = []
            used = 0.0
            for b in sorted(buyers, key=priority):
                need = outs[b].req.monthly_need
                if used + need <= cap:
                    awarded.append(b)
                    used += need
            deferred = [b for b in buyers if b not in awarded]
            for b in awarded:
                won[b] += 1
            starved = any(len(outs[b].passing) <= outs[b].req.top_n for b in awarded)
            visible = any(uid in shown[b] for b in buyers)
            if not (starved or visible):
                continue   # real overlap but nobody is affected: do not add noise
            for b in deferred:
                if uid not in demoted[b]:
                    demoted[b].add(uid)
                    changed = True
            conflicts[uid] = {
                "manufacturer_id": uid, "name": ds.by_uid[uid].name, "capacity_per_month": cap,
                "demand_per_month": {b: outs[b].req.monthly_need for b in sorted(buyers)},
                "combined_demand": total, "awarded_to": awarded, "deferred": deferred,
                "reason": (f"Combined demand {total:,.0f}/month exceeds capacity {cap:,}/month. Reserved for "
                           f"{', '.join(awarded) or 'nobody'} (fewest alternatives: "
                           f"{', '.join(f'{b} has {len(outs[b].passing)}' for b in sorted(buyers))}); "
                           f"for {', '.join(deferred)} it is ranked below their other options."),
            }
        if not changed:
            break

    results = {}
    for r in ordered:
        out = outs[r.label]
        res = render(out)
        shown = _shortlist(out, demoted[r.label])
        for i, mt in enumerate(shown, 1):
            mt.rank = i
            if mt.m.uid in demoted[r.label]:
                c = conflicts[mt.m.uid]
                mt.notes.append("SHARED DEMAND: another active request also needs this manufacturer; "
                                f"combined {c['combined_demand']:,.0f}/month exceeds its {c['capacity_per_month']:,}/month. "
                                "Treat as a backup, not a first choice.")
        res["matches"] = [_card(x) for x in shown]
        results[r.label] = res
    return {"results": results, "coordination": [conflicts[k] for k in sorted(conflicts)]}
