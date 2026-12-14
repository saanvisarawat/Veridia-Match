import json
import random

import pytest

from veridia_match import Requirement, diff, match, run
from conftest import write_csv

BUYER_A = {"materials": "aluminium", "processes": "CNC machining", "certifications": "ISO 9001", "quantity": 1000, "max_lead_weeks": 6}


def ids(res):
    return [m["id"] for m in res["matches"]]


def test_same_request_same_answer_every_time(ds):
    r = Requirement.from_dict(BUYER_A)
    first = json.dumps(match(r, ds), sort_keys=True)
    assert all(json.dumps(match(r, ds), sort_keys=True) == first for _ in range(5))


def test_hard_rules_match_an_independent_oracle(ds):
    """Re-derive the qualifying set straight from the raw CSV with different code."""
    import csv
    from datetime import date, timedelta
    from conftest import sys  # noqa: F401
    from veridia_match.data import DEFAULT_CSV
    as_of = date(2026, 12, 12)
    expect = set()
    seen = {}
    for row in csv.DictReader(open(DEFAULT_CSV, encoding="utf-8")):
        sid = row["manufacturer_id"]; seen[sid] = seen.get(sid, 0) + 1
        uid = sid if seen[sid] == 1 else f"{sid}~{seen[sid]}"
        if not row["lead_time_weeks"]:
            continue
        lead = int(row["lead_time_weeks"])
        ok = ("aluminium" in row["materials"].split(";") and {"CNC milling", "CNC turning"} & set(row["processes"].split(";"))
              and "ISO 9001" in row["certifications"].split(";") and lead <= 6
              and date.fromisoformat(row["certification_expiry"]) >= as_of + timedelta(weeks=lead)
              and int(row["min_order_qty"]) <= 1000 <= int(row["max_order_qty"]) and int(row["capacity_units_per_month"]) >= 1000)
        if ok:
            expect.add(uid)
    out = run(Requirement.from_dict({**BUYER_A, "top_n": 50}), ds)
    assert {m.m.uid for m in out.passing} == expect and len(expect) == 33


def test_every_result_actually_satisfies_every_rule(ds):
    r = Requirement.from_dict({**BUYER_A, "top_n": 50})
    for mt in run(r, ds).passing:
        m = mt.m
        assert "aluminium" in m.materials and "ISO 9001" in m.certifications
        assert m.lead_weeks <= 6 and m.min_qty <= 1000 <= m.max_qty and m.capacity >= 1000
        assert m.cert_expiry >= mt.delivery


def test_as_of_date_changes_validity_and_is_echoed(ds):
    now = match(Requirement.from_dict({**BUYER_A, "top_n": 50}), ds)
    later = match(Requirement.from_dict({**BUYER_A, "top_n": 50, "as_of": "2028-06-15"}), ds)
    assert later["provenance"]["as_of"] == "2028-06-15"
    assert later["total_matching"] < now["total_matching"]          # certificates expiring 2028-06-30 no longer cover delivery


def test_certificate_boundary(make_ds):
    d = make_ds(dict(manufacturer_id="E", certification_expiry="2026-12-12", lead_time_weeks="1"),   # expires before delivery
                dict(manufacturer_id="F", certification_expiry="2026-12-19", lead_time_weeks="1"),   # expires on delivery day: ok
                dict(manufacturer_id="G", certification_expiry="2026-12-01", lead_time_weeks="1"))   # already expired
    res = match(Requirement.from_dict({"materials": "aluminium", "processes": "CNC milling", "certifications": "ISO 9001", "quantity": 100}), d)
    assert ids(res) == ["F"]
    assert {n["id"] for n in res["near_misses"]} == {"E", "G"}


def test_no_certificate_requested_ignores_expiry(make_ds):
    d = make_ds(dict(manufacturer_id="X", certification_expiry="2020-01-01"))
    res = match(Requirement.from_dict({"materials": "aluminium", "processes": "CNC milling", "quantity": 100}), d)
    assert ids(res) == ["X"]


def test_unknown_lead_time_is_never_silently_matched_to_a_deadline(make_ds):
    d = make_ds(dict(manufacturer_id="K", lead_time_weeks="4"), dict(manufacturer_id="U", lead_time_weeks=""))
    r = {"materials": "aluminium", "processes": "CNC milling", "quantity": 100}
    res = match(Requirement.from_dict({**r, "max_lead_weeks": 6}), d)
    assert ids(res) == ["K"]
    assert [n["id"] for n in res["needs_confirmation"]] == ["U"]
    # with no deadline the unknown is allowed, with a visible warning and a speed score of zero
    res2 = match(Requirement.from_dict(r), d)
    assert ids(res2) == ["K", "U"]
    assert any("No lead time" in w for w in res2["matches"][1]["warnings"])


def test_real_data_unknown_lead_times_surface_for_confirmation(ds):
    res = match(Requirement.from_dict({"materials": "titanium", "processes": "welding", "certifications": "ISO 9001", "quantity": 500, "max_lead_weeks": 52}), ds)
    flagged = [n for n in res["needs_confirmation"] if any("lead time" in u for u in n["unverified"])]
    assert [n["id"] for n in flagged] == ["VM1726"] and "VM1726" not in ids(res)


def test_relaxing_a_limit_never_removes_matches(ds):
    counts = [match(Requirement.from_dict({**BUYER_A, "max_lead_weeks": w}), ds)["total_matching"] for w in (3, 6, 9, 14)]
    assert counts == sorted(counts)


def test_adding_a_requirement_never_adds_matches(ds):
    base = {"materials": "aluminium", "processes": "CNC machining", "quantity": 1000}
    a = match(Requirement.from_dict(base), ds)["total_matching"]
    b = match(Requirement.from_dict({**base, "certifications": "ISO 9001"}), ds)["total_matching"]
    c = match(Requirement.from_dict({**base, "certifications": "ISO 9001, AS9100"}), ds)["total_matching"]
    assert a >= b >= c


def test_scores_are_bounded_and_ranked_descending(ds):
    res = match(Requirement.from_dict({**BUYER_A, "top_n": 50}), ds)
    scores = [m["score"] for m in res["matches"]]
    assert scores == sorted(scores, reverse=True) and all(0 <= s <= 100 for s in scores)
    for m in res["matches"]:
        assert abs(sum(f["points"] for f in m["score_breakdown"]) - m["score"]) < 0.05


def test_priority_changes_order_in_the_expected_direction(ds):
    fast = match(Requirement.from_dict({**BUYER_A, "priority": "speed", "top_n": 1}), ds)["matches"][0]
    rel = match(Requirement.from_dict({**BUYER_A, "priority": "reliability", "top_n": 1}), ds)["matches"][0]
    assert fast["lead_weeks"] <= rel["lead_weeks"] and rel["on_time_pct"] >= fast["on_time_pct"]


def test_zero_results_explains_itself(ds):
    res = match(Requirement.from_dict({"materials": "titanium", "processes": "forging", "certifications": "AS9100, ISO 13485, ISO 9001", "quantity": 50000, "max_lead_weeks": 2}), ds)
    assert res["matches"] == [] and "No manufacturer" in res["summary"] and res["funnel"]


def test_input_order_in_file_does_not_change_ranking(make_ds, tmp_path):
    rows = [dict(manufacturer_id=f"M{i}", lead_time_weeks=str(2 + i % 5), on_time_delivery_pct=str(80 + i)) for i in range(20)]
    from veridia_match import load_dataset
    r = Requirement.from_dict({"materials": "aluminium", "processes": "CNC milling", "quantity": 100, "top_n": 20})
    a = ids(match(r, make_ds(*rows)))
    random.Random(1).shuffle(rows)
    assert ids(match(r, load_dataset(write_csv(tmp_path / "s.csv", rows)))) == a


def test_diff_after_changing_requirement(ds):
    a = Requirement.from_dict({**BUYER_A, "top_n": 10})
    b = a.replace(max_lead_weeks=8)
    d = diff(match(a, ds), match(b, ds))
    assert d["requirement_changes"] == {"max_lead_weeks": [6, 8]}
    assert d["total_matching"][1] > d["total_matching"][0]


def test_buyer_sees_warning_when_cert_expires_inside_supply_horizon(make_ds):
    d = make_ds(dict(manufacturer_id="S", certification_expiry="2027-03-01"))
    res = match(Requirement.from_dict({"materials": "aluminium", "processes": "CNC milling", "certifications": "ISO 9001", "quantity": 100}), d)
    assert any("supply horizon" in w for w in res["matches"][0]["warnings"])


def test_stale_dataset_warning(make_ds):
    d = make_ds(dict(manufacturer_id="S", last_audit_date="2026-01-01"))
    res = match(Requirement.from_dict({"materials": "aluminium", "processes": "CNC milling", "quantity": 100}), d)
    assert any("verify before ordering" in w for w in res["warnings"])


def test_capacity_rule_uses_quantity_times_batches_per_month(make_ds):
    d = make_ds(dict(manufacturer_id="SMALL", capacity_units_per_month="2500"), dict(manufacturer_id="BIG", capacity_units_per_month="9000"))
    base = {"materials": "aluminium", "processes": "CNC milling", "quantity": 3000}
    assert ids(match(Requirement.from_dict(base), d)) == ["BIG"]                                   # 3000 > 2500
    assert set(ids(match(Requirement.from_dict({**base, "quantity": 2000}), d))) == {"BIG", "SMALL"}
    two_a_month = match(Requirement.from_dict({**base, "quantity": 2000, "batches_per_month": 2}), d)
    assert ids(two_a_month) == ["BIG"]                                                              # 4000/month > 2500
    assert {n["id"] for n in two_a_month["near_misses"]} == {"SMALL"}


def test_exact_ties_are_broken_by_id_not_by_file_order(make_ds, tmp_path):
    from veridia_match import load_dataset
    rows = [dict(manufacturer_id=i) for i in ("T3", "T1", "T2")]       # identical in every scored respect
    r = Requirement.from_dict({"materials": "aluminium", "processes": "CNC milling", "quantity": 100})
    assert ids(match(r, make_ds(*rows))) == ["T1", "T2", "T3"]
    assert ids(match(r, load_dataset(write_csv(tmp_path / "rev.csv", rows[::-1])))) == ["T1", "T2", "T3"]


# ---------------------------------------------------------------- unknown lead time + certificate (review finding)
def test_unknown_lead_time_with_required_certificate_is_not_a_confirmed_match(make_ds):
    """Certificate valid until 20 Dec, lead time unknown, NO deadline: must not be reported as valid at 'delivery today'."""
    d = make_ds(dict(manufacturer_id="U", certification_expiry="2026-12-20", lead_time_weeks=""),
                dict(manufacturer_id="K", certification_expiry="2028-01-01", lead_time_weeks="4"))
    r = Requirement.from_dict({"materials": "aluminium", "processes": "CNC milling", "certifications": "ISO 9001", "quantity": 100})
    res = match(r, d)
    assert ids(res) == ["K"]
    assert [n["id"] for n in res["needs_confirmation"]] == ["U"]
    assert "cannot confirm it covers delivery" in res["needs_confirmation"][0]["unverified"][0]


def test_unknown_lead_time_and_already_expired_certificate_is_a_certain_failure(make_ds):
    d = make_ds(dict(manufacturer_id="X", certification_expiry="2026-12-01", lead_time_weeks=""))
    res = match(Requirement.from_dict({"materials": "aluminium", "processes": "CNC milling", "certifications": "ISO 9001", "quantity": 100}), d)
    assert ids(res) == [] and res["needs_confirmation"] == [] and [n["id"] for n in res["near_misses"]] == ["X"]


def test_unknown_lead_time_without_certificate_requirement_is_listed_with_no_invented_delivery_date(make_ds):
    d = make_ds(dict(manufacturer_id="U", lead_time_weeks=""))
    res = match(Requirement.from_dict({"materials": "aluminium", "processes": "CNC milling", "quantity": 100}), d)
    assert ids(res) == ["U"] and res["matches"][0]["delivery_by"] is None
