"""All DynamoDB access for the realtime layer.

The key layout of the team table is Pragya's contract. It is only spelled out
here, so if the schema changes this is the one file to edit.

  PK = SESSION#<sessionId>
  SK = META            userId, status, language, questionId, endsAt, hintsUsed, hintLimit
       QUESTION        browser-safe copy of the question
       CODE            latest editor contents (read by get_current_code)
       SNAPSHOT#<ms>   history for the replay page
       CHAT#<ms>#<id>  role, text, createdAt
       RUN#<runId>     status, tests, source
"""
import os
import time
import uuid

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

CONNECTION_TTL_SECONDS = 2 * 60 * 60 + 600  # API Gateway closes sockets at 2 hours


def now_ms():
    return int(time.time() * 1000)


def _table():
    return boto3.resource("dynamodb").Table(os.environ["TEAM_TABLE"])


def _connections():
    return boto3.resource("dynamodb").Table(os.environ["CONNECTIONS_TABLE"])


def _pk(session_id):
    return f"SESSION#{session_id}"


def get_session(session_id):
    key = {"PK": _pk(session_id), "SK": "META"}
    return _table().get_item(Key=key, ConsistentRead=True).get("Item")


def get_item(session_id, sk):
    key = {"PK": _pk(session_id), "SK": sk}
    return _table().get_item(Key=key, ConsistentRead=True).get("Item")


def list_items(session_id, prefix, newest_first=False, limit=None):
    args = {
        "KeyConditionExpression": Key("PK").eq(_pk(session_id)) & Key("SK").begins_with(prefix),
        "ScanIndexForward": not newest_first,
        "ConsistentRead": True,
    }
    if limit:
        return _table().query(Limit=limit, **args)["Items"]
    items = []
    while True:
        page = _table().query(**args)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return items
        args["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def save_code(session_id, language, code, client_time):
    """Save the latest code plus one replay entry.

    Lambdas for two quick snapshots can finish out of order, so an older
    snapshot must never replace a newer one.
    """
    item = {"language": language, "code": code, "clientTime": client_time, "savedAt": now_ms()}
    table = _table()
    table.put_item(Item={"PK": _pk(session_id), "SK": f"SNAPSHOT#{client_time:013d}", **item})
    try:
        table.put_item(
            Item={"PK": _pk(session_id), "SK": "CODE", **item},
            ConditionExpression="attribute_not_exists(PK) OR clientTime <= :t",
            ExpressionAttributeValues={":t": client_time},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


def add_chat(session_id, role, text, message_id):
    created_at = now_ms()
    item = {"messageId": message_id, "role": role, "text": text, "createdAt": created_at}
    _table().put_item(
        Item={"PK": _pk(session_id), "SK": f"CHAT#{created_at:013d}#{message_id}", **item}
    )
    return item


def create_run(session_id, language, code, test_set):
    run_id = f"{now_ms():013d}-{uuid.uuid4().hex[:8]}"
    _table().put_item(
        Item={
            "PK": _pk(session_id),
            "SK": f"RUN#{run_id}",
            "runId": run_id,
            "status": "QUEUED",
            "source": "candidate",
            "language": language,
            "code": code,
            "testSet": test_set,
            "createdAt": now_ms(),
        }
    )
    return run_id


def delete_run(session_id, run_id):
    _table().delete_item(Key={"PK": _pk(session_id), "SK": f"RUN#{run_id}"})


def add_connection(session_id, connection_id, user_id):
    _connections().put_item(
        Item={
            "sessionId": session_id,
            "connectionId": connection_id,
            "userId": user_id,
            "expiresAt": int(time.time()) + CONNECTION_TTL_SECONDS,
        }
    )


def remove_connection(session_id, connection_id):
    _connections().delete_item(Key={"sessionId": session_id, "connectionId": connection_id})


def connection_ids(session_id):
    result = _connections().query(
        KeyConditionExpression=Key("sessionId").eq(session_id), ConsistentRead=True
    )
    return [item["connectionId"] for item in result["Items"]]
