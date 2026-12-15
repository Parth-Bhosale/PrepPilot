"""The prepared question bank: store, pick, and refill.

A question is stored as QUESTION#<id> META (private, with the reference
solution) and TESTS (hidden tests), plus an index item BANK#<pair> Q#<id>.
A user's SEEN# items keep them from getting the same question twice.
"""
import json
import os
import random
import time

import boto3

from common import catalog, db
from common.log import log

PUBLIC_FIELDS = ("questionId", "title", "statement", "constraints", "examples", "topic", "difficulty", "starterCode")
REFILL_LOCK_SECONDS = 15 * 60
REFILL_COUNT = 3


def store_question(question, validation, source, model=""):
    """Save a validated question to the bank. Returns its id."""
    question_id = db.new_question_id(question["topic"], question["difficulty"])
    now = db.now_ms()
    runtimes = {t["id"]: int(t.get("runtimeMs") or 0) for t in (validation or {}).get("tests", [])}
    meta = {
        "PK": db.question_pk(question_id), "SK": "META", "questionId": question_id,
        "title": question["title"], "statement": question["statement"],
        "constraints": question["constraints"], "examples": question["examples"],
        "topic": question["topic"], "difficulty": question["difficulty"],
        "starterCode": dict(catalog.STARTER_CODE),
        "referenceSolution": question["referenceSolution"], "referenceRuntimes": runtimes,
        "source": source, "model": model, "createdAt": now,
    }
    tests = {"PK": db.question_pk(question_id), "SK": "TESTS", "tests": question["tests"]}
    index = {"PK": db.bank_pk(question["topic"], question["difficulty"]), "SK": f"Q#{question_id}",
             "questionId": question_id, "createdAt": now}
    client = db.table().meta.client
    client.transact_write_items(TransactItems=[
        {"Put": {"TableName": db.table().name, "Item": item, "ConditionExpression": "attribute_not_exists(PK)"}}
        for item in (meta, tests, index)
    ])
    log("INFO", "question stored", questionId=question_id, source=source, tests=len(question["tests"]))
    return question_id


def public_question(meta):
    """The browser-safe copy: no solution, no tests, no runtimes."""
    return {k: meta[k] for k in PUBLIC_FIELDS if k in meta}


def bank_ids(topic, difficulty):
    return [item["questionId"] for item in db.query(db.bank_pk(topic, difficulty), "Q#")]


def seen_ids(user_id):
    return {item["SK"][len("SEEN#"):] for item in db.query(db.user_pk(user_id), "SEEN#")}


def pick_unseen(user_id, topic, difficulty):
    """Return (questionId or None, how many unseen questions are left after this one)."""
    seen = seen_ids(user_id)
    unseen = [q for q in bank_ids(topic, difficulty) if q not in seen]
    if not unseen:
        return None, 0
    return random.choice(unseen), len(unseen) - 1


def mark_seen(user_id, question_id, session_id):
    db.table().put_item(Item={"PK": db.user_pk(user_id), "SK": f"SEEN#{question_id}",
                              "sessionId": session_id, "seenAt": db.now_ms()})


def _states():
    return boto3.client("stepfunctions")


def start_generation(topic, difficulty, source, session_id=None):
    """Start one question pipeline run. With a session, the question goes to it."""
    arn = os.environ.get("QUESTION_MACHINE_ARN")
    if not arn:
        log("WARN", "question pipeline not configured", topic=topic, difficulty=difficulty)
        return None
    payload = {"topic": topic, "difficulty": difficulty, "source": source}
    if session_id:
        payload["sessionId"] = session_id
    execution = _states().start_execution(stateMachineArn=arn, input=json.dumps(payload))
    log("INFO", "generation started", topic=topic, difficulty=difficulty, source=source, sessionId=session_id)
    return execution["executionArn"]


def request_refill(topic, difficulty):
    """Add REFILL_COUNT questions to a pair, unless a refill for it already runs."""
    arn = os.environ.get("SEED_MACHINE_ARN")
    if not arn:
        return False
    now = int(time.time())
    try:
        db.table().put_item(
            Item={"PK": db.bank_pk(topic, difficulty), "SK": "REFILL", "expiresAt": now + REFILL_LOCK_SECONDS},
            ConditionExpression="attribute_not_exists(PK) OR expiresAt < :now",
            ExpressionAttributeValues={":now": now},
        )
    except Exception as error:
        if db.is_conditional_failure(error):
            return False
        raise
    _states().start_execution(stateMachineArn=arn, input=json.dumps(
        {"pairs": [{"topic": topic, "difficulty": difficulty}], "add": REFILL_COUNT, "source": "refill"}))
    log("INFO", "refill started", topic=topic, difficulty=difficulty)
    return True


def plan_seed(event):
    """Items for the seeding Map state: one {topic, difficulty, source} per question to generate.

    {}                                   fill every pair up to SEED_PER_PAIR
    {"perPair": 2}                       fill every pair up to 2
    {"pairs": [...], "add": 3}           add 3 to each listed pair (refill)
    """
    source = event.get("source", "seed")
    if event.get("pairs"):
        pairs = [(p["topic"], p["difficulty"]) for p in event["pairs"]]
    else:
        pairs = catalog.pairs()
    items = []
    for topic, difficulty in pairs:
        if topic not in catalog.TOPICS or difficulty not in catalog.DIFFICULTIES:
            raise ValueError(f"Unknown pair {topic!r} / {difficulty!r}")
        if "add" in event:
            need = int(event["add"])
        else:
            need = int(event.get("perPair", catalog.SEED_PER_PAIR)) - len(bank_ids(topic, difficulty))
        items += [{"topic": topic, "difficulty": difficulty, "source": source}] * max(0, need)
    log("INFO", "seed planned", questions=len(items), source=source)
    return {"items": items}
