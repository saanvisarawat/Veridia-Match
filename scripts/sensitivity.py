"""How much do the ranking WEIGHTS matter? Run: python scripts/sensitivity.py

The weights in config.py are judgement, not truth. This perturbs every weight by a random factor
between 0.5x and 1.5x (seeded, so the result is repeatable), re-ranks, and reports how stable the
shortlist is. A stable top 5 means the recommendation does not hinge on one arbitrary number.
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from veridia_match import Requirement, load_dataset, run  # noqa: E402
from veridia_match import config  # noqa: E402

BUYERS = {
    "German buyer (3000/month, 8 wks)": {"materials": "aluminium", "processes": "CNC machining", "certifications": "ISO 9001", "quantity": 3000, "max_lead_weeks": 8},
    "Buyer A (1000, 6 wks)": {"materials": "aluminium", "processes": "CNC machining", "certifications": "ISO 9001", "quantity": 1000, "max_lead_weeks": 6},
    "Buyer A, no deadline": {"materials": "aluminium", "processes": "CNC machining", "certifications": "ISO 9001", "quantity": 1000},
}
TRIALS = 300


def top(req, ds, n=5):
    return [m.m.uid for m in run(req, ds).passing[:n]]


def main():
    ds = load_dataset()
    base_weights = dict(config.WEIGHTS["balanced"])
    rng = random.Random(2026)
    print(f"Dataset {ds.sha}, {TRIALS} random weight perturbations (x0.5 .. x1.5 per weight), seed 2026\n")
    for name, raw in BUYERS.items():
        base = top(Requirement.from_dict({**raw, "top_n": 5}), ds)
        same_top1, overlaps, appear = 0, [], {}
        for _ in range(TRIALS):
            w = {k: v * rng.uniform(0.5, 1.5) for k, v in base_weights.items()}
            tot = sum(w.values())
            config.WEIGHTS["perturbed"] = {k: v / tot for k, v in w.items()}
            got = top(Requirement.from_dict({**raw, "priority": "perturbed", "top_n": 5}), ds)
            same_top1 += got[0] == base[0]
            overlaps.append(len(set(got) & set(base)) / 5)
            for u in got:
                appear[u] = appear.get(u, 0) + 1
        config.WEIGHTS.pop("perturbed", None)
        pool = len(run(Requirement.from_dict({**raw, "top_n": 50}), ds).passing)
        print(f"{name}: {pool} qualify")
        print(f"   baseline top 5: {', '.join(base)}")
        print(f"   same #1 pick in {100 * same_top1 / TRIALS:.0f}% of trials; average top-5 overlap {100 * sum(overlaps) / TRIALS:.0f}%")
        steady = [u for u, c in sorted(appear.items(), key=lambda t: -t[1]) if c / TRIALS >= 0.9]
        print(f"   in the top 5 in >=90% of trials: {', '.join(steady) or 'none'}")
        for preset in ("speed", "reliability"):
            alt = top(Requirement.from_dict({**raw, "priority": preset, "top_n": 5}), ds)
            print(f"   preset '{preset}': overlap with balanced {len(set(alt) & set(base))}/5, #1 = {alt[0]}")
        print()


if __name__ == "__main__":
    main()
