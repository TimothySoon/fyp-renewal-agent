"""Importer: reads the real (anonymised) data file into the database."""
import re

import pytest

from app import db, importer, workflow

pytestmark = pytest.mark.skipif(not importer.data_file().exists(), reason="TEST DATA.xlsx not found")


@pytest.fixture(scope="module")
def report():
    workflow.clear_checkpoints()
    db.wipe()
    db.seed_base()
    return importer.run_import()


def test_row_count(report):
    assert report["ok"], report["error"]
    assert report["rows_read"] == 3624
    assert report["policies_imported"] == 3624
    assert db.one("SELECT COUNT(*) AS n FROM Policy")["n"] == 3624
    assert 2900 <= report["clients_created"] <= 3100
    assert db.one("SELECT COUNT(*) AS n FROM Client")["n"] == report["clients_created"]


def test_internal_ids_are_unique_and_source_number_kept(report):
    row = db.one("SELECT COUNT(DISTINCT id) AS ids, COUNT(DISTINCT source_policy_no) AS nos FROM Policy")
    assert row["ids"] == 3624
    assert row["nos"] < 3624  # duplicates and placeholders share a source number
    assert db.one("SELECT id FROM Policy ORDER BY id LIMIT 1")["id"] == "POL-00001"


def test_flags(report):
    f = report["flags"]
    # 150 placeholders (TMI 65, AGIC 63, HOLD 22) plus 2 rows reading "wrong address"
    assert f["placeholder_policy_no"] == 152
    assert f["duplicate_policy_no"] >= 2
    assert f["bad_end_date"] == 1
    assert f["missing_plan"] == 2
    placeholders = db.q("SELECT source_policy_no, data_flags FROM Policy "
                        "WHERE source_policy_no IN ('TMI','AGIC','HOLD')")
    assert len(placeholders) == 150
    assert all("placeholder_policy_no" in p["data_flags"] for p in placeholders)


def test_bad_date_flagged_and_kept(report):
    bad = db.q("SELECT * FROM Policy WHERE data_flags LIKE '%bad_end_date%'")
    assert len(bad) == 1
    assert bad[0]["end_date"].startswith("2206")


def test_no_forbidden_or_personal_columns(report):
    cols = {r["name"] for r in db.q("PRAGMA table_info(Policy)")}
    for forbidden in ("md_deductible", "endt_no"):
        assert forbidden not in cols
        assert forbidden not in report["used_columns"]
        assert forbidden in report["skipped_columns"]
    for personal in ("contact_person", "email", "contact_no", "ic_no_company_reg_no", "main_insured"):
        assert personal in report["skipped_columns"]
    assert set(report["used_columns"]) == set(importer.COLUMNS)


def test_money_rounded(report):
    for p in db.q("SELECT premium, gross_premium, service_tax, stamp_duty, total_payable FROM Policy"):
        for v in p.values():
            assert v is None or round(v, 2) == v


def test_synthetic_clients(report):
    clients = db.q("SELECT * FROM Client")
    with_email = [c for c in clients if c["email"]]
    assert all(c["email"].endswith("@client.test") for c in with_email)
    assert len({c["email"] for c in with_email}) == len(with_email)
    no_email = len(clients) - len(with_email)
    assert 20 <= no_email <= 40  # about 1%
    live = db.one("SELECT COUNT(*) AS n FROM Policy WHERE end_date BETWEEN ? AND date(?, '+60 day')",
                  (db.today().isoformat(), db.today().isoformat()))["n"]
    if live >= 10:  # the data file's renewals fall in late 2026 / early 2027
        assert 3 <= report["clients_without_email_in_window"] <= 6
    assert all(re.match(r"01\d-\d{3} \d{4}", c["phone"]) for c in clients)
    owners = db.q("SELECT client_id, COUNT(*) AS n FROM Policy GROUP BY client_id")
    assert max(o["n"] for o in owners) == 3
    assert sum(1 for o in owners if o["n"] == 1) > len(owners) * 0.7


def test_import_is_deterministic(report):
    first = [r["name"] for r in db.q("SELECT name FROM Client ORDER BY id LIMIT 25")]
    db.wipe()
    db.seed_base()
    importer.run_import()
    again = [r["name"] for r in db.q("SELECT name FROM Client ORDER BY id LIMIT 25")]
    assert first == again


def test_missing_file_reports_error(tmp_path):
    r = importer.run_import(tmp_path / "nope.xlsx")
    assert r["ok"] is False
    assert "not found" in r["error"]
    assert db.get_json("import_report")["ok"] is False


def test_value_cleaning():
    assert importer.to_date(46174).isoformat() == "2026-06-01"  # Excel serial date
    assert importer.to_date("01/06/2026").isoformat() == "2026-06-01"
    assert importer.money(312.39999999999998) == 312.4
    assert importer.capacity("12.9KWP") == 12.9
    assert importer.is_placeholder("HOLD") and importer.is_placeholder("wrong address")
    assert not importer.is_placeholder("25AKG1234567-00")
