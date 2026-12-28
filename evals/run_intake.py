import asyncio
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from sample_complaints import PILOT_FILE
from validate_golden import load_cases

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))
load_dotenv(PROJECT_DIR / ".env")

from google.adk.runners import InMemoryRunner
from google.genai import types

from repairs_desk.agents.intake_agent import intake_agent

APP_NAME = "intake_eval"
USER_ID = "eval"
RESULTS_DIR = PROJECT_DIR / "evals" / "results"


async def ask_agent(runner, message):
    """Send one tenant message to the Intake agent.

    Every message gets its own session, so cases can't affect each other.

    Args:
        runner: An InMemoryRunner for the Intake agent.
        message: The tenant's message, exactly as written.

    Returns:
        A dict with a "status" of "success" and the agent's "result", or
        "failed" and the "reason".
    """
    session = await runner.session_service.create_session(app_name=APP_NAME, user_id=USER_ID)
    content = types.Content(role="user", parts=[types.Part(text=message)])
    try:
        async for event in runner.run_async(
            user_id=USER_ID, session_id=session.id, new_message=content
        ):
            pass
    except Exception as e:
        return {"status": "failed", "reason": f"{type(e).__name__}: {e}"}

    session = await runner.session_service.get_session(
        app_name=APP_NAME, user_id=USER_ID, session_id=session.id
    )
    answer = session.state.get("intake")
    if answer is None:
        return {"status": "failed", "reason": "the agent gave no answer"}
    return {"status": "success", "result": answer}


async def main(version, cases_file):
    """Ask the agent about every golden case and save its answers.

    Writes one JSON line per case to evals/results. Nothing is scored
    here. A version that was already run is never overwritten.

    Args:
        version: A short name for this run, e.g. "v1".
        cases_file: Path to the golden dataset, e.g. evals/hard.jsonl.
    """
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{version}.jsonl"
    if path.exists():
        print(
            f"{path.name} already exists, so nothing was run. Choose a new version name, such as v2."
        )
        return
    cases = load_cases(cases_file)
    runner = InMemoryRunner(agent=intake_agent, app_name=APP_NAME)
    with open(path, "w", encoding="utf-8") as f:
        for case in cases:
            answer = await ask_agent(runner=runner, message=case["message"])
            record = {"case_id": case["case_id"], **answer}
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            print(f"{case['case_id']}: {answer['status']}")
    print(f"Saved {len(cases)} answers to {path.name}.")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        cases_file = PILOT_FILE.parent / f"{sys.argv[2]}.jsonl"
    else:
        cases_file = PILOT_FILE
    asyncio.run(main(sys.argv[1], cases_file))
