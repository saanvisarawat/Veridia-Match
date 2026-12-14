import pytest

from veridia_match import DatasetError, load_dataset
from conftest import write_csv


def test_real_file_loads_every_row(ds):
    assert ds.quality["rows_in_file"] == 1000
    assert ds.quality["rows_usable"] == 1000 and not ds.quarantined


def test_reused_ids_are_kept_but_made_unique_and_flagged(ds):
    issues = ds.quality["issues"]
    assert issues["ID_COLLISION"]["count"] == 20            # 10 ids, 2 companies each
    assert len({m.uid for m in ds.manufacturers}) == 1000    # internal keys are unique
    second = ds.by_uid["VM1092~2"]
    assert second.source_id == "VM1092" and second.name == "Deccan Crest Castings Pvt Ltd"
    assert "Narmada Titan Machine Works" in second.shares_id_with


def test_missing_lead_time_is_unknown_not_zero(ds):
    m = ds.by_uid["VM1150"]
    assert m.lead_weeks is None and "LEAD_TIME_MISSING" in m.flags


def test_impossible_on_time_pct_is_replaced_by_conservative_rating_floor(ds):
    m = ds.by_uid["VM1429"]                                  # reported 142.6, rating A
    assert m.on_time == 95.0 and m.on_time_source == "imputed_from_rating"
    assert all(x.on_time <= 100 for x in ds.manufacturers)


def test_export_years_exceeding_company_age_is_recorded_but_not_scored(ds):
    assert ds.quality["issues"]["EXPORT_EXCEEDS_AGE"]["count"] == 172


def test_quarantine_unusable_rows(tmp_path):
    p = write_csv(tmp_path / "x.csv", [
        dict(manufacturer_id="A"), dict(manufacturer_id="B", processes=""),
        dict(manufacturer_id="C", min_order_qty="500", max_order_qty="100"),
        dict(manufacturer_id="D", capacity_units_per_month="abc")])
    d = load_dataset(p)
    assert [m.source_id for m in d.manufacturers] == ["A"]
    assert {q["id"] for q in d.quarantined} == {"B", "C", "D"}


def test_vocab_variants_in_file_are_normalised(tmp_path):
    d = load_dataset(write_csv(tmp_path / "x.csv", [dict(materials="Aluminum; SS304", certifications="iso9001")]))
    m = d.manufacturers[0]
    assert m.materials == ("aluminium", "stainless steel") and m.certifications == ("ISO 9001",)


def test_unparseable_expiry_is_unknown(tmp_path):
    d = load_dataset(write_csv(tmp_path / "x.csv", [dict(certification_expiry="31/02/2028")]))
    assert d.manufacturers[0].cert_expiry is None and "CERT_EXPIRY_MISSING" in d.manufacturers[0].flags


def test_missing_columns_and_file_give_clear_errors(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("manufacturer_id,name\nX,Y\n")
    with pytest.raises(DatasetError, match="missing required columns"):
        load_dataset(bad)
    with pytest.raises(DatasetError, match="not found"):
        load_dataset(tmp_path / "nope.csv")


def test_capacity_below_minimum_order_is_flagged_and_can_never_match(ds):
    flagged = [m for m in ds.manufacturers if "CAPACITY_BELOW_MOQ" in m.flags]
    assert len(flagged) == 13 and ds.quality["issues"]["CAPACITY_BELOW_MOQ"]["count"] == 13
    from veridia_match import Requirement, run
    for q in (100, 1500, 2000, 3000):
        out = run(Requirement.from_dict({"materials": "aluminium", "processes": "CNC machining", "quantity": q, "top_n": 50}), ds)
        assert not {x.m.uid for x in out.passing} & {m.uid for m in flagged}
