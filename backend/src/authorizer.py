"""$connect Lambda authorizer.

Browsers cannot set an Authorization header on a WebSocket. The client sends
the Cognito ID token as a WebSocket subprotocol ("interview.v1, <token>")
instead of in the URL, because URLs end up in access logs.
"""
import os
from functools import lru_cache

import jwt

from realtime import store

PROTOCOL = "interview.v1"


@lru_cache(maxsize=1)
def _keys():
    return jwt.PyJWKClient(f"{os.environ['COGNITO_ISSUER']}/.well-known/jwks.json")


def verify(token):
    claims = jwt.decode(
        token,
        _keys().get_signing_key_from_jwt(token).key,
        algorithms=["RS256"],
        audience=os.environ["COGNITO_CLIENT_ID"],
        issuer=os.environ["COGNITO_ISSUER"],
        options={"require": ["exp", "aud", "iss", "sub"]},
    )
    if claims.get("token_use") != "id":
        raise jwt.InvalidTokenError("Expected an ID token")
    return claims


def _token(event):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    offered = [p.strip() for p in headers.get("sec-websocket-protocol", "").split(",")]
    if len(offered) != 2 or offered[0] != PROTOCOL:
        raise jwt.InvalidTokenError("Missing token subprotocol")
    return offered[1]


def _policy(event, effect, user_id, session_id=""):
    return {
        "principalId": user_id,
        "policyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {"Action": "execute-api:Invoke", "Effect": effect, "Resource": event["methodArn"]}
            ],
        },
        # Available as requestContext.authorizer on every later message.
        "context": {"userId": user_id, "sessionId": session_id},
    }


def handler(event, _context):
    try:
        user_id = verify(_token(event))["sub"]
    except jwt.PyJWKClientConnectionError:
        raise  # Cognito unreachable is our fault: a 500, not a 401
    except jwt.PyJWTError as error:
        print(f"Rejected token: {error}")
        raise Exception("Unauthorized")  # API Gateway turns this exact text into a 401

    session_id = (event.get("queryStringParameters") or {}).get("sessionId", "")
    session = store.get_session(session_id) if session_id else None
    if not session or session.get("userId") != user_id:
        return _policy(event, "Deny", user_id)
    return _policy(event, "Allow", user_id, session_id)
