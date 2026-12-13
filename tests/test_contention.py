import itertools
import json

from veridia_match import Requirement, match, match_many
import pytest

A = {"label": "buyer-A", "materials": "aluminium", "processes": "CNC machining", "certifications": "ISO 9001", "quantity": 1000, "max_lead_weeks": 6}
B = {"label": "buyer-B", "materials": "stainless steel", "processes": "sheet metal", "certifications": "ISO 9001", "quantity": 1500, "max_lead_weeks": 6}


def test_buyer_b_has_a_single_option_and_it_is_also_valid_for_buyer_a(ds):
    a = match(Requirement.from_dict(A), ds)
    b = match(Requirement.from_dict(B), ds)
    assert [m["id"] for m in b["matches"]] == ["VM1006"]
    assert any("single-source" in w for w in b["warnings"])
    assert "VM1006" in {m.m.uid for m in __import__("veridia_match").run(Requirement.from_dict({**A, "top_n": 50}), ds).passing}
    assert a["total_matching"] == 33


def test_scarce_manufacturer_is_reserved_for_the_buyer_with_no_alternatives(ds):
    out = match_many([Requirement.from_dict(A), Requirement.from_dict(B)], ds)
    c = out["coordination"][0]
    assert c["manufacturer_id"] == "VM1006" and c["awarded_to"] == ["buyer-B"] and c["deferred"] == ["buyer-A"]
    assert c["combined_demand"] == 2500 and c["capacity_per_month"] == 1500
    assert [m["id"] for m in out["results"]["buyer-B"]["matches"]] == ["VM1006"]


def test_result_does_not_depend_on_arrival_order(ds):
    reqs = [Requirement.from_dict(A), Requirement.from_dict(B)]
    outs = {json.dumps(match_many(list(p), ds), sort_keys=True) for p in itertools.permutations(reqs)}
    assert len(outs) == 1


def test_batch_gives_each_buyer_the_same_answer_as_alone_when_no_conflict(ds):
    solo = match(Requirement.from_dict(A), ds)
    both = match_many([Requirement.from_dict(A), Requirement.from_dict(B)], ds)["results"]["buyer-A"]
    assert [m["id"] for m in solo["matches"]] == [m["id"] for m in both["matches"]]


def test_identical_buyers_sharing_small_factories_are_spread_out_not_double_booked(make_ds):
    d = make_ds(*[dict(manufacturer_id=f"M{i}", capacity_units_per_month="1500", lead_time_weeks=str(2 + i)) for i in range(4)])
    need = {"materials": "aluminium", "processes": "CNC milling", "quantity": 1000, "top_n": 2}
    out = match_many([Requirement.from_dict({**need, "label": "x1"}), Requirement.from_dict({**need, "label": "x2"})], d)
    assert out["coordination"], "2 x 1,000 exceeds a 1,500 capacity"
    for c in out["coordination"]:
        assert len(c["awarded_to"]) == 1                          # never promised to both
    first = [m["id"] for m in out["results"]["x1"]["matches"]]
    second = [m["id"] for m in out["results"]["x2"]["matches"]]
    assert not set(first) & set(second)                           # each buyer's shortlist is disjoint
    assert {w for r in out["results"].values() for m in r["matches"] for w in m["warnings"] if "SHARED DEMAND" in w} == set()


def test_when_nothing_else_is_available_the_contended_one_is_shown_with_a_warning(make_ds):
    d = make_ds(dict(manufacturer_id="ONLY", capacity_units_per_month="1500"))
    need = {"materials": "aluminium", "processes": "CNC milling", "quantity": 1000}
    out = match_many([Requirement.from_dict({**need, "label": "x1"}), Requirement.from_dict({**need, "label": "x2"})], d)
    loser = [lab for lab, r in out["results"].items() if any("SHARED DEMAND" in w for m in r["matches"] for w in m["warnings"])]
    assert len(loser) == 1


def test_duplicate_labels_rejected(ds):
    with pytest.raises(ValueError, match="unique label"):
        match_many([Requirement.from_dict(A), Requirement.from_dict(A)], ds)
