import math

import pytest

from veridia_match import InvalidRequirement, Requirement

OK = {"materials": "aluminium", "processes": "CNC milling", "quantity": 1000}


def fields(exc):
    return {i["field"] for i in exc.value.issues}


def test_minimal_valid():
    r = Requirement.from_dict(OK)
    assert r.certifications == () and r.max_lead_weeks is None and r.top_n == 5


def test_aliases_and_synonyms_resolve():
    r = Requirement.from_dict({"material": "Aluminum", "process": "CNC machining", "certs": "ISO9001, AS 9100D", "qty": "3k", "weeks": "6"})
    assert r.materials == ("aluminium",) and set(r.processes) == {"CNC milling", "CNC turning"}
    assert r.certifications == ("ISO 9001", "AS9100") and r.quantity == 3000 and r.max_lead_weeks == 6
    assert any("any of" in n for n in r.notes)


@pytest.mark.parametrize("qty", [0, -5, "abc", 1e12, float("nan"), float("inf"), True, None, 10.5, [1], {"a": 1}])
def test_bad_quantities_are_rejected_with_a_message(qty):
    with pytest.raises(InvalidRequirement) as e:
        Requirement.from_dict({**OK, "quantity": qty})
    assert "quantity" in fields(e)


@pytest.mark.parametrize("weeks", [0, -1, 500, "soon", 2.5, True])
def test_bad_weeks_rejected(weeks):
    with pytest.raises(InvalidRequirement) as e:
        Requirement.from_dict({**OK, "max_lead_weeks": weeks})
    assert "max_lead_weeks" in fields(e)


def test_typo_gets_suggestion_not_a_silent_guess():
    with pytest.raises(InvalidRequirement) as e:
        Requirement.from_dict({**OK, "materials": "alumnium"})
    assert "aluminium" in e.value.issues[0]["hint"]


def test_all_problems_reported_at_once():
    with pytest.raises(InvalidRequirement) as e:
        Requirement.from_dict({"materials": "unobtainium", "quantity": -1, "bogus": 1, "as_of": "yesterday"})
    assert {"materials", "processes", "quantity", "bogus", "as_of"} <= fields(e)


@pytest.mark.parametrize("raw", [None, [], "text", 5])
def test_non_object_body(raw):
    with pytest.raises(InvalidRequirement):
        Requirement.from_dict(raw)


def test_unknown_field_suggests_close_name():
    with pytest.raises(InvalidRequirement) as e:
        Requirement.from_dict({**OK, "max_lead_week": 3})
    assert "max_lead_weeks" in e.value.issues[0]["hint"]


def test_hostile_strings_do_not_break_or_leak():
    with pytest.raises(InvalidRequirement):
        Requirement.from_dict({**OK, "materials": "x" * 10000})
    r = Requirement.from_dict({**OK, "label": "<script>alert(1)</script>"})
    assert "<" not in r.label and ">" not in r.label


def test_fingerprint_is_stable_and_order_independent():
    a = Requirement.from_dict({**OK, "certifications": "ISO 9001, AS9100"})
    b = Requirement.from_dict({**OK, "certifications": ["AS9100", "iso9001"]})
    assert a.fingerprint() == b.fingerprint()
    assert a.fingerprint() != a.replace(quantity=1001).fingerprint()


def test_replace_revalidates():
    r = Requirement.from_dict(OK)
    assert r.replace(max_lead_weeks=8).max_lead_weeks == 8
    with pytest.raises(InvalidRequirement):
        r.replace(quantity=-1)
    assert not math.isnan(r.monthly_need)


@pytest.mark.parametrize("bad", [[], {}, [1], {"a": 1}, None, 5, True, "fastest", ""])
def test_priority_of_any_type_gives_a_validation_error_not_a_crash(bad):
    with pytest.raises(InvalidRequirement) as e:
        Requirement.from_dict({**OK, "priority": bad})
    assert "priority" in fields(e)


WEIRD = [None, True, False, 0, -1, 1e308, float("nan"), "", "x" * 500, [], {}, [[]], {"a": 1}, [None], ["aluminium", 5], 2 ** 80]


@pytest.mark.parametrize("field", ["materials", "processes", "certifications", "quantity", "batches_per_month", "max_lead_weeks",
                                   "horizon_months", "priority", "top_n", "as_of", "label"])
def test_no_field_can_make_validation_raise_anything_but_invalidrequirement(field):
    """Fuzz: every field x 16 odd values. Valid or InvalidRequirement; never TypeError, ValueError, OverflowError..."""
    for v in WEIRD:
        try:
            Requirement.from_dict({**OK, field: v})
        except InvalidRequirement:
            pass
