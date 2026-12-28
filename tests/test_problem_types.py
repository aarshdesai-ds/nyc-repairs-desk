"""Tests for problem_types.py, the catalog of problems a tenant can report."""

import json

import pytest

from repairs_desk.cases import problem_types as pt


def row(major="PLUMBING", minor="TOILET", code="NO WATER", urgency="EMERGENCY"):
    return {"major_category": major, "minor_category": minor, "problem_code": code, "type": urgency}


TOILET = "PLUMBING | TOILET | NO WATER"


def test_label_joins_the_three_parts():
    assert pt.label(row()) == TOILET


def test_catalog_maps_each_type_to_its_urgency():
    assert pt.build_catalog([row()])[TOILET] == "EMERGENCY"


@pytest.mark.parametrize(
    "urgencies",
    [
        ["NON EMERGENCY", "IMMEDIATE EMERGENCY", "EMERGENCY"],
        ["IMMEDIATE EMERGENCY", "EMERGENCY", "NON EMERGENCY"],
        ["EMERGENCY", "NON EMERGENCY", "IMMEDIATE EMERGENCY"],
    ],
)
def test_the_most_serious_urgency_wins_in_any_order(urgencies):
    catalog = pt.build_catalog([row(urgency=u) for u in urgencies])
    assert catalog[TOILET] == "IMMEDIATE EMERGENCY"


def test_types_not_for_tenants_are_left_out():
    rows = [row(*name.split(" | ")) for name in pt.NOT_FOR_TENANTS]
    assert not pt.NOT_FOR_TENANTS & set(pt.build_catalog(rows + [row()]))


def test_extra_types_are_always_there():
    assert pt.build_catalog([]) == pt.EXTRA_TYPES


def test_a_row_can_raise_an_extra_type_without_changing_the_constant():
    name = "ELECTRIC | WIRING | FRAYED"
    before = dict(pt.EXTRA_TYPES)
    catalog = pt.build_catalog([row(*name.split(" | "), "IMMEDIATE EMERGENCY")])
    assert catalog[name] == "IMMEDIATE EMERGENCY"
    assert pt.EXTRA_TYPES == before


def test_main_saves_a_sorted_catalog_that_load_catalog_can_read(tmp_path, monkeypatch, capsys):
    source, target = tmp_path / "rows.json", tmp_path / "catalog.json"
    source.write_text(json.dumps([row()]), encoding="utf-8")
    monkeypatch.setattr(pt, "COMPLAINTS_FILE", source)
    monkeypatch.setattr(pt, "CATALOG_FILE", target)
    pt.main()
    catalog = pt.load_catalog(target)
    assert catalog == {**pt.EXTRA_TYPES, TOILET: "EMERGENCY"}
    assert list(catalog) == sorted(catalog)
    assert f"Saved {len(catalog)} problem types to catalog.json" in capsys.readouterr().out


def test_the_saved_catalog_is_up_to_date():
    """Fails if problem_types.py changed but wasn't run again."""
    rows = json.loads(pt.COMPLAINTS_FILE.read_text(encoding="utf-8"))
    assert pt.load_catalog(pt.CATALOG_FILE) == pt.build_catalog(rows)


def test_the_saved_catalog_only_uses_known_urgencies():
    assert set(pt.load_catalog(pt.CATALOG_FILE).values()) == set(pt.URGENCY_ORDER)
