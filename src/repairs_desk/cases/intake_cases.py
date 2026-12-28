from repairs_desk.storage.database import change_status, create_case, get_case

# These name equipment, not danger, so they are ignored.
SAFE_PHRASES = ("smoke detector", "smoke alarm", "carbon monoxide detector", "fire escape")
DANGER_WORDS = (
    "smoke",
    "smoking",
    "burning",
    "on fire",
    "flames",
    "sparks",
    "sparking",
    "smell gas",
    "smells like gas",
    "gas smell",
    "smell of gas",
    "gas leak",
    "rotten egg",
    "carbon monoxide",
    "going off",
)
DANGER_REASON = "the message mentions a possible danger, so a person must read it"


def start_case(message, issue_number):
    """Fill in the fields every case from a tenant message starts with."""
    case = {
        "source": "tenant",
        "source_id": message["source_id"],
        "apartment": message["apartment"],
        "issue_number": issue_number,
        "description": message["text"],
    }
    return case


def make_case(message, issue_number, problem, catalog):
    """Plan one case from a problem the Intake agent found.

    Nothing is saved. The urgency comes from the catalog, never from the
    agent.

    Args:
        message: A dict with the tenant message's "source_id",
            "apartment" and "text".
        issue_number: The problem's place in the message, starting at 1.
        problem: A problem label from the agent. It may not be real.
        catalog: The dict returned by load_catalog.

    Returns:
        A dict with the "case" for create_case, the "next_status" it
        should move to, and the "reason".
    """
    urgency = catalog.get(problem)
    case = start_case(message, issue_number)
    if urgency is None:
        return {
            "case": case,
            "next_status": "needs_review",
            "reason": "the problem type is not on the city's list",
        }
    parts = problem.split(" | ")
    case["major_category"] = parts[0]
    case["minor_category"] = parts[1]
    case["problem_code"] = parts[2]
    case["urgency"] = urgency
    if urgency == "IMMEDIATE EMERGENCY":
        return {
            "case": case,
            "next_status": "approved",
            "reason": "immediate emergency, no approval needed",
        }
    return {"case": case, "next_status": "awaiting_approval", "reason": "waiting for the manager"}


def plan_cases(message, result, catalog):
    """Plan every case that one tenant message needs.

    Nothing is saved. A message that isn't about a repair needs no cases.

    Args:
        message: A dict with the tenant message's "source_id",
            "apartment" and "text".
        result: The Intake agent's answer, as a dict.
        catalog: The dict returned by load_catalog.

    Returns:
        A list of dicts like the ones make_case returns, numbered from 1.
    """
    plans = []
    seen = set()
    for problem in result["problems"]:
        if problem in seen:
            continue
        seen.add(problem)
        plans.append(
            make_case(
                message=message, issue_number=len(plans) + 1, problem=problem, catalog=catalog
            )
        )
    if result["special"] == "danger_not_listed":
        case = start_case(message=message, issue_number=len(plans) + 1)
        case["urgency"] = "IMMEDIATE EMERGENCY"
        plans.append(
            {
                "case": case,
                "next_status": "needs_review",
                "reason": "possible gas leak, fire or carbon monoxide",
            }
        )
    if result["needs_details"]:
        case = start_case(message=message, issue_number=len(plans) + 1)
        plans.append(
            {
                "case": case,
                "next_status": "needs_details",
                "reason": "the tenant needs to say what is wrong",
            }
        )
    if not plans and result["special"] != "not_a_repair":
        case = start_case(message=message, issue_number=len(plans) + 1)
        plans.append(
            {
                "case": case,
                "next_status": "needs_review",
                "reason": "the agent found nothing to act on",
            }
        )
    if result["special"] != "danger_not_listed" and mentions_danger(message["text"]):
        if not plans:
            plans.append(
                {
                    "case": start_case(message, 1),
                    "next_status": "needs_review",
                    "reason": DANGER_REASON,
                }
            )
        for plan in plans:
            if plan["next_status"] != "approved":
                plan["next_status"] = "needs_review"
                plan["reason"] = DANGER_REASON
    return plans


def save_cases(connection, plans):
    """Save planned cases and move each one to its first status.

    Safe to repeat: nothing is saved twice, and a case that has already
    moved on is left alone.

    Args:
        connection: An open connection from connect.
        plans: The list returned by plan_cases.

    Returns:
        A list of the saved cases, as dicts with every column.
    """
    saved = []
    for plan in plans:
        result = create_case(connection, plan["case"])
        case_id = result["case_id"]
        case = get_case(connection, case_id)
        if case["status"] == "new":
            change_status(connection, case_id, plan["next_status"], plan["reason"])
        case = get_case(connection, case_id)
        saved.append(case)
    return saved


def mentions_danger(text):
    """Check whether a message contains a word that suggests danger.

    This is a safety net for when the Intake agent misses something. It
    is cautious, so it is sometimes wrong about harmless messages.

    Args:
        text: The tenant's message, exactly as written.

    Returns:
        True if it mentions a danger word, else False.
    """
    cleaned = " ".join(text.lower().split())
    for phrase in SAFE_PHRASES:
        cleaned = cleaned.replace(phrase, "")
    return any(word in cleaned for word in DANGER_WORDS)
