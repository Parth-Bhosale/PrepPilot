"""Send messages to the browser.

Riddhi (agent_message, hint_used) and Pragya (question_ready, session_ended)
can import push_to_session instead of writing their own @connections code.
Needs WS_ENDPOINT and CONNECTIONS_TABLE in the environment, plus
execute-api:ManageConnections and access to the connections table.
"""
import json
import os
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

from realtime import store


def _plain(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Cannot serialise {type(value)}")


def _client():
    return boto3.client("apigatewaymanagementapi", endpoint_url=os.environ["WS_ENDPOINT"])


def push_to_connection(session_id, connection_id, message):
    """Return True if delivered. Connections that have gone away are cleaned up."""
    try:
        _client().post_to_connection(
            ConnectionId=connection_id, Data=json.dumps(message, default=_plain).encode()
        )
        return True
    except ClientError as error:
        if error.response["Error"]["Code"] != "GoneException":
            raise
        store.remove_connection(session_id, connection_id)
        return False


def push_to_session(session_id, message):
    """Send to every open tab of the session. Returns how many received it."""
    return sum(push_to_connection(session_id, c, message) for c in store.connection_ids(session_id))
