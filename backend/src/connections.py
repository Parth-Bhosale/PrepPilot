"""$connect and $disconnect."""
from authorizer import PROTOCOL
from realtime import store


def connect(event, _context):
    context = event["requestContext"]
    who = context["authorizer"]
    store.add_connection(who["sessionId"], context["connectionId"], who["userId"])
    # The browser drops the socket unless one of its subprotocols is echoed.
    return {"statusCode": 200, "headers": {"Sec-WebSocket-Protocol": PROTOCOL}}


def disconnect(event, _context):
    context = event["requestContext"]
    store.remove_connection(context["authorizer"]["sessionId"], context["connectionId"])
    return {"statusCode": 200}
