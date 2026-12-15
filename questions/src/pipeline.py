"""Lambda tasks of the question and seeding state machines (questions/statemachines)."""
import os

from common import bank, sessions
from common.log import log


def store(event, _context):
    """Store state. Input: the execution state, {topic, difficulty, source, sessionId?, gen, validation}."""
    question = {**event["gen"]["question"], "topic": event["topic"], "difficulty": event["difficulty"]}
    question_id = bank.store_question(question, event.get("validation"), event.get("source", "seed"),
                                      os.environ.get("MODEL_ID", ""))
    delivered = False
    if event.get("sessionId"):
        delivered = sessions.deliver_generated(event["sessionId"], question_id)
    return {"questionId": question_id, "delivered": delivered}


def generation_failed(event, _context):
    """All attempts failed. A waiting session ends, so the page is not left on "generating"."""
    log("ERROR", "question generation failed", topic=event.get("topic"), difficulty=event.get("difficulty"),
        source=event.get("source"), attempts=(event.get("retry") or {}).get("count"))
    if event.get("sessionId"):
        sessions.end_session(event["sessionId"], "generation_failed")
    return {"failed": True}


def plan_seed(event, _context):
    return bank.plan_seed(event)
