"""Team table access for the question pipeline, Session Manager and Scoring.

The key layout is in contracts/api.md, "Team table".
"""
import os
import time
import uuid
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from common import catalog


def now_ms():
    return int(time.time() * 1000)


def table():
    return boto3.resource("dynamodb").Table(os.environ["TEAM_TABLE"])


def session_pk(session_id):
    return f"SESSION#{session_id}"


def question_pk(question_id):
    return f"QUESTION#{question_id}"


def bank_pk(topic, difficulty):
    return f"BANK#{catalog.slug(topic)}#{difficulty}"


def user_pk(user_id):
    return f"USER#{user_id}"


def new_question_id(topic, difficulty):
    return f"{catalog.slug(topic)}-{difficulty}-{uuid.uuid4().hex[:8]}"


def is_conditional_failure(error):
    return isinstance(error, ClientError) and error.response["Error"]["Code"] in (
        "ConditionalCheckFailedException", "TransactionCanceledException")


def get(pk, sk):
    return table().get_item(Key={"PK": pk, "SK": sk}, ConsistentRead=True).get("Item")


def query(pk, prefix="", newest_first=False):
    condition = Key("PK").eq(pk)
    if prefix:
        condition = condition & Key("SK").begins_with(prefix)
    args = {"KeyConditionExpression": condition, "ScanIndexForward": not newest_first, "ConsistentRead": True}
    items = []
    while True:
        page = table().query(**args)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return items
        args["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def plain(value):
    """DynamoDB numbers come back as Decimal; turn a whole item into JSON-ready values."""
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value
