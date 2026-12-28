import logging

import httpx

from repairs_desk.auth.auth import clean_apartment
from repairs_desk.cases.intake_cases import save_cases
from repairs_desk.deadlines.violations import ACT_NOW, categorize, to_date
from repairs_desk.storage.database import cases_for_message, change_status

logger = logging.getLogger(__name__)

NEEDS_A_PERSON = {"lead", "repair_order", "unknown"}
URGENCY = {"A": "NON EMERGENCY", "B": "NON EMERGENCY", "C": "EMERGENCY"}
CERTIFIED = {"NOV CERTIFIED ON TIME", "NOV CERTIFIED LATE"}
VIOLATIONS_URL = "https://data.cityofnewyork.us/resource/wvxf-dwi5.json"


def city_date(violation, name):
    """Find a deadline the city set for a violation.

    If the city gave the landlord more time, the new date is used.

    Args:
        violation: One row from the city's data. Fields may be missing.
        name: "correct" or "certify".

    Returns:
        The deadline as a date, or None if the city gave none.
    """
    new_date = violation.get(f"new{name}bydate")
    if not new_date:
        original_date = violation.get(f"original{name}bydate")
        if not original_date:
            return None
        return to_date(original_date)
    return to_date(new_date)


def plan_notice(violation):
    """Plan the case for one city violation. Nothing is saved.

    The deadlines are the city's own. Our rules only decide what kind of
    violation it is.

    Args:
        violation: One row from the city's data. Fields may be missing.

    Returns:
        A dict with the "case" for create_case, the "next_status" it
        should move to, and the "reason", like the ones make_case returns.
    """
    case = {
        "source": "city",
        "source_id": violation["violationid"],
        "apartment": clean_apartment(violation.get("apartment") or "") or None,
        "description": violation["novdescription"].strip(),
        "correct_by": city_date(violation, "correct"),
        "certify_by": city_date(violation, "certify"),
        "urgency": URGENCY.get(violation["class"]),
    }
    category = categorize(violation["class"], violation.get("ordernumber"))
    if category in ACT_NOW:
        case["urgency"] = "IMMEDIATE EMERGENCY"
        return {
            "case": case,
            "next_status": "approved",
            "reason": "the city says this can't wait, no approval needed",
        }
    elif category in NEEDS_A_PERSON:
        return {
            "case": case,
            "next_status": "needs_review",
            "reason": "this kind of violation needs a person to check the rules",
        }
    return {"case": case, "next_status": "awaiting_approval", "reason": "waiting for the manager"}


def import_notices(connection, violations):
    """Save a case for every city violation we don't have yet.

    Safe to repeat. Violations the landlord has already certified are left
    out, and one that can't be read is logged and skipped.

    Args:
        connection: An open connection from connect, with its tables.
        violations: Rows from the city's data.

    Returns:
        A list of the new cases, as dicts with every column.
    """
    plans = []
    for violation in violations:
        if violation.get("currentstatus") in CERTIFIED:
            continue
        try:
            plan = plan_notice(violation)
        except (ValueError, KeyError, AttributeError):
            logger.exception(
                "Skipped a city notice that could not be read: %s", violation.get("violationid")
            )
            continue
        case = cases_for_message(connection, "city", plan["case"]["source_id"])
        if case and case[0]["status"] != "new":
            continue
        plans.append(plan)
    return save_cases(connection, plans)


def fetch_violations(building_id, since, status="Open"):
    """Fetch one building's open violations from the city's public data.

    Args:
        building_id: The city's number for the building, e.g. "11708".
        since: Leave out violations issued before this date.
        status: "Open" or "Close", the city's own words.

    Returns:
        A list of rows, oldest first. Empty if there are none.

    Raises:
        ValueError: If the building ID isn't a number.
        httpx.HTTPError: If the city can't be reached or refuses.
    """
    if not isinstance(building_id, str) or not building_id.isdigit():
        raise ValueError(f"The building ID must be a number, not {building_id!r}")
    params = {
        "$where": (
            f"buildingid = '{building_id}' AND violationstatus = '{status}' "
            f"AND novissueddate >= '{since.isoformat()}'"
        ),
        "$order": "novissueddate, violationid",
        "$limit": 5000,
    }
    response = httpx.get(VIOLATIONS_URL, params=params, timeout=30)
    response = response.raise_for_status()
    return response.json()


def close_notices(connection, violations):
    """Close our case for every violation the city has closed.

    Safe to repeat. A case with a repair visit booked stays open until
    the visit is over.

    Args:
        connection: An open connection from connect, with its tables.
        violations: Closed rows from the city's data.

    Returns:
        A list of the IDs of the cases that were closed.
    """
    closed_ids = []
    for violation in violations:
        cases = cases_for_message(connection, "city", violation.get("violationid"))
        if not cases:
            continue
        result = change_status(
            connection, cases[0]["case_id"], "closed", "the city closed this violation"
        )
        if result["status"] == "success":
            closed_ids.append(cases[0]["case_id"])
    return closed_ids
