"""Lambda tasks of the question and seeding state machines (questions/statemachines)."""
import os

from common import bank, sessions
from common.log import log


def store(event, _context):
    """Store state. Input: the execution state, {topic, difficulty, source, sessionId?, gen, validation}."""
    question = {**event["gen"]["question"], "topic": event["topic"], "difficulty": event["difficulty"]}
    question["tests"] = take_reference_answers(question["tests"], event.get("validation"))
    question_id = bank.store_question(question, event.get("validation"), event.get("source", "seed"),
                                      os.environ.get("MODEL_ID", ""))
    delivered = False
    if event.get("sessionId"):
        delivered = sessions.deliver_generated(event["sessionId"], question_id)
    return {"questionId": question_id, "delivered": delivered}


def take_reference_answers(tests, validation):
    """Hidden tests keep the reference solution's answer where it differs from the model's hand-worked one.

    The runner returns `output` only for hidden tests, and only after every visible test (the statement's worked
    examples) passed, so the reference solution has been checked against the examples the model explained.
    """
    outputs = {t["id"]: t["output"] for t in (validation or {}).get("tests", []) if "output" in t}
    if not outputs:
        return tests
    fixed = []
    for test in tests:
        if test["id"] in outputs and test.get("hidden"):
            test = {**test, "expected": outputs[test["id"]].rstrip()}
        fixed.append(test)
    log("INFO", "hidden answers taken from the reference solution", tests=sorted(outputs))
    return fixed


def generation_failed(event, _context):
    """All attempts failed. A waiting session ends, so the page is not left on "generating"."""
    log("ERROR", "question generation failed", topic=event.get("topic"), difficulty=event.get("difficulty"),
        source=event.get("source"), attempts=(event.get("retry") or {}).get("count"))
    if event.get("sessionId"):
        sessions.end_session(event["sessionId"], "generation_failed")
    return {"failed": True}


def plan_seed(event, _context):
    return bank.plan_seed(event)
