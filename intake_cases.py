from database import get_case, create_case, change_status

def start_case(message, issue_number):
    """Fill in the fields every case from a tenant message starts with."""
    case = {"source": "tenant", "source_id": message['source_id'],
                "apartment": message['apartment'], "issue_number": issue_number,
                "description": message['text']}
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
        return {"case": case, "next_status": "needs_review", "reason": "the problem type is not on the city's list"}
    parts = problem.split(" | ")
    case['major_category'] = parts[0]
    case['minor_category'] = parts[1]
    case['problem_code'] = parts[2]
    case['urgency'] = urgency
    if urgency == "IMMEDIATE EMERGENCY":
        return {"case": case, "next_status": "approved", "reason": "immediate emergency, no approval needed"}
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
    for problem in result['problems']:
        if problem in seen:
            continue
        seen.add(problem)
        plans.append(make_case(message = message, issue_number = len(plans) + 1, problem=problem, catalog=catalog))
    if result['special'] == "danger_not_listed":
        case = start_case(message = message, issue_number=len(plans) + 1)
        case['urgency'] = "IMMEDIATE EMERGENCY"
        plans.append({"case": case, "next_status": "needs_review", "reason": "possible gas leak, fire or carbon monoxide"})
    if result['needs_details']:
        case = start_case(message=message, issue_number=len(plans) + 1)
        plans.append({"case": case, "next_status": "needs_details", "reason": "the tenant needs to say what is wrong"})
    if not plans and result['special'] != "not_a_repair":
        case = start_case(message=message, issue_number= len(plans) + 1)
        plans.append({"case": case, "next_status": "needs_review", "reason": "the agent found nothing to act on"})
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
        result = create_case(connection, plan['case'])
        case_id = result['case_id']
        case = get_case(connection, case_id)
        if case['status'] == "new":
            change_status(connection, case_id, plan['next_status'], plan['reason'])
        case = get_case(connection, case_id)
        saved.append(case)
    return saved