"""Push a message to every open tab of a session.

The same logic as backend/src/realtime/push.py, which owns the connections table
layout (PK sessionId, SK connectionId). It is repeated here so this stack's
Lambdas do not package the realtime code. Without WS_ENDPOINT it does nothing,
so the stack also works before the realtime stack is wired in.
"""
import json
import os

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from common.store import plain
from common.log import log


def push_to_session(session_id, message):
    endpoint, connections = os.environ.get("WS_ENDPOINT"), os.environ.get("CONNECTIONS_TABLE")
    if not endpoint or not connections:
        log("WARN", "push skipped, realtime not configured", type=message.get("type"))
        return 0
    table = boto3.resource("dynamodb").Table(connections)
    client = boto3.client("apigatewaymanagementapi", endpoint_url=endpoint)
    items = table.query(KeyConditionExpression=Key("sessionId").eq(session_id), ConsistentRead=True)["Items"]
    sent = 0
    for item in items:
        try:
            client.post_to_connection(ConnectionId=item["connectionId"],
                                      Data=json.dumps(plain(message)).encode())
            sent += 1
        except ClientError as error:
            if error.response["Error"]["Code"] != "GoneException":
                raise
            table.delete_item(Key={"sessionId": session_id, "connectionId": item["connectionId"]})
    return sent
