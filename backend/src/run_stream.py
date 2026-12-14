"""DynamoDB stream -> run_result push.

Fargate workers sit in private subnets and only write results to DynamoDB.
This function forwards each finished run to the browser, for both the Run
button and the agent's run_tests tool.
"""
from boto3.dynamodb.types import TypeDeserializer

from realtime import public
from realtime.push import push_to_session

FINISHED = {"COMPLETE", "FAILED"}
_deserializer = TypeDeserializer()


def _item(image):
    return {k: _deserializer.deserialize(v) for k, v in (image or {}).items()}


def handler(event, _context):
    for record in event["Records"]:
        new = _item(record["dynamodb"].get("NewImage"))
        old = _item(record["dynamodb"].get("OldImage"))
        if not new.get("SK", "").startswith("RUN#"):
            continue
        if new.get("status") not in FINISHED or old.get("status") in FINISHED:
            continue
        push_to_session(new["PK"].removeprefix("SESSION#"), public.run_result(new))
