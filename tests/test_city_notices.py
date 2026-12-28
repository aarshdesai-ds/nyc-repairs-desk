"""Tests for turning city violation notices into cases."""

from contextlib import closing
from datetime import date

import httpx
import pytest

from repairs_desk.cases.intake_cases import save_cases
from repairs_desk.deadlines.city_notices import (
    VIOLATIONS_URL,
    city_date,
    close_notices,
    fetch_violations,
    import_notices,
    plan_notice,
)
from repairs_desk.storage.database import (
    change_status,
    connect,
    create_case,
    create_tables,
    find_cases,
    get_history,
)


def notice(**changes):
    """One row like the city's. Pass a field as None to leave it out."""
    row = {
        "violationid": "19500001",
        "class": "B",
        "ordernumber": "501",
        "apartment": "3B",
        "novdescription": "REPAIR THE BROKEN PLASTER",
        "originalcorrectbydate": "2027-01-28T00:00:00.000",
        "originalcertifybydate": "2027-02-11T00:00:00.000",
        **changes,
    }
    return {field: value for field, value in row.items() if value is not None}


@pytest.fixture
def connection(tmp_path):
    with closing(connect(tmp_path / "test.db")) as connection:
        create_tables(connection)
        yield connection


# ---------- city_date ----------


@pytest.mark.parametrize(
    "name, expected", [("correct", date(2027, 1, 28)), ("certify", date(2027, 2, 11))]
)
def test_the_original_date_is_used(name, expected):
    assert city_date(notice(), name) == expected


@pytest.mark.parametrize("name", ["correct", "certify"])
def test_a_new_date_wins(name):
    row = notice(**{f"new{name}bydate": "2027-03-01T00:00:00.000"})
    assert city_date(row, name) == date(2027, 3, 1)


def test_a_blank_new_date_is_ignored():
    assert city_date(notice(newcorrectbydate=""), "correct") == date(2027, 1, 28)


@pytest.mark.parametrize("value", [None, ""])
def test_no_date_at_all_gives_none(value):
    assert city_date(notice(originalcorrectbydate=value), "correct") is None


# ---------- plan_notice ----------


def test_the_case_holds_the_citys_facts():
    plan = plan_notice(notice(apartment=" 3b ", novdescription="  BROKEN PLASTER \n"))
    assert plan["case"] == {
        "source": "city",
        "source_id": "19500001",
        "apartment": "3B",
        "description": "BROKEN PLASTER",
        "correct_by": date(2027, 1, 28),
        "certify_by": date(2027, 2, 11),
        "urgency": "NON EMERGENCY",
    }


@pytest.mark.parametrize("apartment", [None, "", "  "])
def test_a_shared_area_has_no_apartment(apartment):
    assert plan_notice(notice(apartment=apartment))["case"]["apartment"] is None


def test_the_citys_date_is_used_even_when_our_rule_says_later():
    # Our own rule would give class B 35 days.
    row = notice(
        novissueddate="2026-12-24T00:00:00.000", originalcorrectbydate="2026-12-26T00:00:00.000"
    )
    assert plan_notice(row)["case"]["correct_by"] == date(2026, 12, 26)


@pytest.mark.parametrize(
    "violation_class, order, urgency, status",
    [
        ("A", "501", "NON EMERGENCY", "awaiting_approval"),
        ("B", "501", "NON EMERGENCY", "awaiting_approval"),
        ("C", "501", "EMERGENCY", "awaiting_approval"),
        ("C", "567", "EMERGENCY", "awaiting_approval"),  # pests
        ("C", "670", "IMMEDIATE EMERGENCY", "approved"),  # no heat
        ("C", "1499", "IMMEDIATE EMERGENCY", "approved"),  # fire guard
        ("C", "616", "EMERGENCY", "needs_review"),  # lead
        ("I", "501", None, "needs_review"),  # repair order
        ("Z", "501", None, "needs_review"),  # not a class we know
    ],
)
def test_what_happens_to_each_kind(violation_class, order, urgency, status, connection):
    plan = plan_notice(notice(**{"class": violation_class, "ordernumber": order}))
    assert set(plan) == {"case", "next_status", "reason"}
    assert plan["reason"].strip()
    assert (plan["case"]["urgency"], plan["next_status"]) == (urgency, status)

    # The database must accept it too, and end on the same status.
    [saved] = save_cases(connection, [plan])
    assert (saved["source"], saved["urgency"], saved["status"]) == ("city", urgency, status)
    assert (saved["correct_by"], saved["certify_by"]) == ("2027-01-28", "2027-02-11")


def test_a_missing_order_number_still_makes_a_case():
    assert plan_notice(notice(**{"class": "C", "ordernumber": None}))["next_status"] == (
        "awaiting_approval"
    )


# ---------- import_notices ----------


def test_every_new_notice_becomes_a_case(connection):
    new = import_notices(
        connection,
        [notice(violationid="1"), notice(violationid="2", **{"class": "C", "ordernumber": "670"})],
    )
    assert [(case["source_id"], case["status"]) for case in new] == [
        ("1", "awaiting_approval"),
        ("2", "approved"),
    ]
    assert len(find_cases(connection)) == 2


def test_no_notices_is_fine(connection):
    assert import_notices(connection, []) == []


def test_a_second_run_only_returns_what_is_new(connection):
    import_notices(connection, [notice(violationid="1")])
    new = import_notices(connection, [notice(violationid="1"), notice(violationid="2")])
    assert [case["source_id"] for case in new] == ["2"]
    assert len(find_cases(connection)) == 2


def test_a_case_that_moved_on_is_left_alone(connection):
    [case] = import_notices(connection, [notice()])
    change_status(connection, case["case_id"], "approved", "approved by manager 1")
    assert import_notices(connection, [notice()]) == []
    assert find_cases(connection)[0]["status"] == "approved"


def test_a_case_stuck_as_new_is_finished(connection):
    create_case(connection, plan_notice(notice())["case"])
    [case] = import_notices(connection, [notice()])
    assert case["status"] == "awaiting_approval"
    assert len(find_cases(connection)) == 1


@pytest.mark.parametrize("status", ["NOV CERTIFIED ON TIME", "NOV CERTIFIED LATE"])
def test_a_certified_violation_is_left_out(status, connection):
    assert import_notices(connection, [notice(currentstatus=status)]) == []


@pytest.mark.parametrize("status", ["NOV SENT OUT", "INVALID CERTIFICATION", "FALSE CERTIFICATION"])
def test_other_statuses_still_need_a_repair(status, connection):
    assert len(import_notices(connection, [notice(currentstatus=status)])) == 1


@pytest.mark.parametrize(
    "broken",
    [
        {"novdescription": None},  # missing
        {"originalcorrectbydate": "soon"},  # not a date
        {"apartment": 3},  # not text
    ],
)
def test_one_bad_notice_does_not_stop_the_rest(broken, connection, caplog):
    new = import_notices(
        connection, [notice(violationid="bad", **broken), notice(violationid="good")]
    )
    assert [case["source_id"] for case in new] == ["good"]
    assert "bad" in caplog.text


def test_a_tenant_case_with_the_same_id_is_not_mixed_up(connection):
    create_case(connection, {"source": "tenant", "source_id": "7", "description": "mice"})
    assert len(import_notices(connection, [notice(violationid="7")])) == 1


# ---------- fetch_violations ----------


@pytest.fixture
def city(monkeypatch):
    """A pretend city website. Nothing here uses the internet."""

    class City:
        status = 200
        rows = []
        error = None
        requests = []
        timeout = None

    pretend = City()
    pretend.requests = []

    def answer(request):
        pretend.requests.append(request)
        if pretend.error:
            raise pretend.error
        return httpx.Response(pretend.status, json=pretend.rows)

    def get(url, params=None, timeout=None):
        pretend.timeout = timeout
        with httpx.Client(transport=httpx.MockTransport(answer)) as client:
            return client.get(url, params=params)

    monkeypatch.setattr(httpx, "get", get)
    return pretend


def test_the_rows_come_back_as_the_city_sent_them(city):
    city.rows = [notice(violationid="1"), notice(violationid="2")]
    assert fetch_violations("11708", date(2026, 1, 1)) == city.rows


def test_no_violations_gives_an_empty_list(city):
    assert fetch_violations("11708", date(2026, 1, 1)) == []


def test_the_city_is_asked_for_the_right_rows(city):
    fetch_violations("11708", date(2026, 1, 5))
    [request] = city.requests
    assert str(request.url).split("?")[0] == VIOLATIONS_URL
    query = request.url.params
    assert query["$where"] == (
        "buildingid = '11708' AND violationstatus = 'Open' AND novissueddate >= '2026-01-05'"
    )
    assert query["$order"] == "novissueddate, violationid"
    assert int(query["$limit"]) >= 5000  # the city sends only 1,000 without a limit
    assert city.timeout


@pytest.mark.parametrize("building_id", ["", "abc", "11708'", "1 OR 1=1", " 11708", None, 11708])
def test_a_bad_building_id_never_reaches_the_city(building_id, city):
    with pytest.raises(ValueError, match="must be a number"):
        fetch_violations(building_id, date(2026, 1, 1))
    assert city.requests == []


@pytest.mark.parametrize("status", [400, 404, 429, 500, 503])
def test_an_error_page_is_never_taken_for_data(status, city):
    city.status = status
    with pytest.raises(httpx.HTTPError):
        fetch_violations("11708", date(2026, 1, 1))


def test_no_connection_is_an_error_not_an_empty_list(city):
    city.error = httpx.ConnectError("offline")
    with pytest.raises(httpx.HTTPError):
        fetch_violations("11708", date(2026, 1, 1))


def test_closed_violations_can_be_asked_for_too(city):
    fetch_violations("11708", date(2026, 1, 5), "Close")
    assert city.requests[0].url.params["$where"] == (
        "buildingid = '11708' AND violationstatus = 'Close' AND novissueddate >= '2026-01-05'"
    )


# ---------- close_notices ----------


def add_city_case(connection, *statuses):
    """Import one notice, then move its case along."""
    [case] = import_notices(connection, [notice()])
    for status in statuses:
        assert change_status(connection, case["case_id"], status, "test")["status"] == "success"
    return case["case_id"]


@pytest.mark.parametrize("statuses", [[], ["approved"], ["approved", "scheduled", "fixed"]])
def test_our_case_closes_when_the_city_closes_the_violation(statuses, connection):
    case_id = add_city_case(connection, *statuses)
    assert close_notices(connection, [notice()]) == [case_id]
    last = get_history(connection, case_id)[-1]
    assert (last["new_status"], last["reason"]) == ("closed", "the city closed this violation")


def test_closing_twice_changes_nothing(connection):
    case_id = add_city_case(connection)
    close_notices(connection, [notice()])
    before = get_history(connection, case_id)
    assert close_notices(connection, [notice()]) == []
    assert get_history(connection, case_id) == before


def test_a_booked_visit_keeps_the_case_open_until_it_is_over(connection):
    case_id = add_city_case(connection, "approved", "scheduled")
    assert close_notices(connection, [notice()]) == []
    assert find_cases(connection)[0]["status"] == "scheduled"
    change_status(connection, case_id, "fixed", "test")
    assert close_notices(connection, [notice()]) == [case_id]


def test_only_the_violations_the_city_closed_are_closed(connection):
    import_notices(connection, [notice(violationid="1"), notice(violationid="2")])
    create_case(connection, {"source": "tenant", "source_id": "2", "description": "mice"})
    rows = [notice(violationid="never seen"), notice(violationid=None), notice(violationid="2")]
    assert len(close_notices(connection, rows)) == 1
    assert [(c["source"], c["source_id"], c["status"]) for c in find_cases(connection)] == [
        ("city", "1", "awaiting_approval"),
        ("city", "2", "closed"),
        ("tenant", "2", "new"),
    ]
