import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from veridia_match import load_dataset  # noqa: E402

COLUMNS = ["manufacturer_id", "name", "country", "city", "state", "processes", "materials", "certifications",
           "certification_expiry", "last_audit_date", "min_order_qty", "max_order_qty", "capacity_units_per_month",
           "lead_time_weeks", "on_time_delivery_pct", "delivery_rating", "founded_year", "export_experience_years"]

DEFAULT_ROW = dict(manufacturer_id="T1", name="Test Co", country="India", city="Pune", state="MH",
                   processes="CNC milling", materials="aluminium", certifications="ISO 9001",
                   certification_expiry="2028-01-01", last_audit_date="2026-06-01", min_order_qty="100",
                   max_order_qty="10000", capacity_units_per_month="5000", lead_time_weeks="4",
                   on_time_delivery_pct="95.0", delivery_rating="A", founded_year="2000", export_experience_years="5")


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({**DEFAULT_ROW, **r})
    return path


@pytest.fixture(scope="session")
def ds():
    return load_dataset()


@pytest.fixture
def make_ds(tmp_path):
    def _make(*rows):
        return load_dataset(write_csv(tmp_path / "d.csv", rows))
    return _make
