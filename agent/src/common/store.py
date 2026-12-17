"""Team table and run queue access for the interviewer agent.

Only SESSION# items are used, and the agent's role can read nothing else
(infra/agent.yaml). The hidden tests and the reference solution live under
QUESTION#, so they cannot reach the model. Keys are in contracts/api.md.
"""
import json
import os
import time
import uuid
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

FINISHED = ("COMPLETE", "FAILED")


class HintConflict(Exception):
    """The hint could not be charged: another message used it, or the session ended."""


def now_ms():
    return int(time.time() * 1000)


def plain(value):
    """DynamoDB numbers come back as Decimal; turn a whole item into JSON-ready values."""
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _table():
    return boto3.resource("dynamodb").Table(os.environ["TEAM_TABLE"])


def _pk(session_id):
    return f"SESSION#{session_id}"


def _conditional_failure(error):
    return error.response["Error"]["Code"] in ("ConditionalCheckFailedException", "TransactionCanceledException")


def get_item(session_id, sk):
    item = _table().get_item(Key={"PK": _pk(session_id), "SK": sk}, ConsistentRead=True).get("Item")
    return plain(item) if item else None


def list_items(session_id, prefix):
    args = {"KeyConditionExpression": Key("PK").eq(_pk(session_id)) & Key("SK").begins_with(prefix),
            "ConsistentRead": True}
    items = []
    while True:
        page = _table().query(**args)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return plain(items)
        args["ExclusiveStartKey"] = page["LastEvaluatedKey"]


# --- turns: one per candidate message, so a repeated event never answers twice ---

def claim_turn(session_id, message_id):
    """False if this message is already being answered."""
    try:
        _table().put_item(
            Item={"PK": _pk(session_id), "SK": f"TURN#{message_id}", "messageId": message_id,
                  "outcome": "started", "createdAt": now_ms()},
            ConditionExpression="attribute_not_exists(PK)",
        )
        return True
    except ClientError as error:
        if _conditional_failure(error):
            return False
        raise


def finish_turn(session_id, message_id, **fields):
    _table().put_item(Item={"PK": _pk(session_id), "SK": f"TURN#{message_id}", "messageId": message_id,
                            "createdAt": now_ms(), **fields})


def blocked_messages(session_id):
    """Ids of candidate messages the guardrail stopped. They are kept out of later prompts."""
    return {t["messageId"] for t in list_items(session_id, "TURN#") if t.get("outcome") == "input_blocked"}


# --- replies and hints ---

def save_reply(session_id, text, hint=None, final=False):
    """Save the interviewer's message. `hint` is {level, used}, where `used` is the count it was granted at.
    `final` marks the goodbye: the page ends the interview after it.

    The message, the hint count and the hint log are written together or not at
    all. Raises HintConflict if the count moved on, the cap is reached or the session ended.
    """
    created_at, message_id = now_ms(), uuid.uuid4().hex
    chat = {"messageId": message_id, "role": "interviewer", "text": text, "createdAt": created_at,
            **({"final": True} if final else {})}
    item = {"PK": _pk(session_id), "SK": f"CHAT#{created_at:013d}#{message_id}", **chat}
    table = _table()
    if not hint:
        table.put_item(Item=item)
        return chat
    hint_id = uuid.uuid4().hex
    try:
        table.meta.client.transact_write_items(TransactItems=[
            {"Update": {
                "TableName": table.name, "Key": {"PK": _pk(session_id), "SK": "META"},
                "UpdateExpression": "SET hintsUsed = :next",
                "ConditionExpression": "#status = :active AND hintsUsed = :used AND hintLimit > :used",
                "ExpressionAttributeNames": {"#status": "status"},
                "ExpressionAttributeValues": {":active": "ACTIVE", ":used": hint["used"], ":next": hint["used"] + 1},
            }},
            {"Put": {"TableName": table.name, "Item": {
                "PK": _pk(session_id), "SK": f"HINT#{created_at:013d}#{hint_id}", "hintId": hint_id,
                "level": hint["level"], "createdAt": created_at}}},
            {"Put": {"TableName": table.name, "Item": item}},
        ])
    except ClientError as error:
        if _conditional_failure(error):
            raise HintConflict() from error
        raise
    return chat


def save_greeting(session_id, text, created_at):
    """Keyed by the moment the question arrived, so a retried stream event writes the same item."""
    message_id = f"greeting-{session_id}"
    chat = {"messageId": message_id, "role": "interviewer", "text": text, "createdAt": created_at}
    _table().put_item(Item={"PK": _pk(session_id), "SK": f"CHAT#{created_at:013d}#{message_id}", **chat})
    return chat


# --- code and runs, used by the tools ---

def get_code(session_id):
    return get_item(session_id, "CODE")


def finished_runs(session_id):
    """Newest first. Hidden tests in these items never had their inputs stored (contracts/api.md)."""
    return [r for r in reversed(list_items(session_id, "RUN#")) if r.get("status") in FINISHED]


def get_run(session_id, run_id):
    return get_item(session_id, f"RUN#{run_id}")


def can_run():
    return bool(os.environ.get("RUN_QUEUE_URL"))


def start_run(session_id, question_id, language, code):
    """Queue the candidate's code against every test, as the Run button does."""
    run_id = f"{now_ms():013d}-{uuid.uuid4().hex[:8]}"
    key = {"PK": _pk(session_id), "SK": f"RUN#{run_id}"}
    request = {"runId": run_id, "language": language, "code": code, "testSet": "all", "source": "agent"}
    _table().put_item(Item={**key, **request, "status": "QUEUED", "createdAt": now_ms()})
    try:
        boto3.client("sqs").send_message(
            QueueUrl=os.environ["RUN_QUEUE_URL"],
            MessageBody=json.dumps({**request, "sessionId": session_id, "questionId": question_id}))
    except Exception:
        _table().delete_item(Key=key)  # otherwise the page would wait for it forever
        raise
    return run_id
