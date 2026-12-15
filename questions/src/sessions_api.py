"""Session Manager: the REST API (contracts/api.md, "REST") and the scheduled end.

POST /sessions                 create, with a bank question or a generated one
POST /sessions/{id}/end        end (safe to call twice) and start Scoring
GET  /sessions/{id}/report     SCORING, or the READY report from S3
An event without httpMethod is the EventBridge Scheduler end: {sessionId, reason}.
"""
import json
import os
import uuid

import boto3
from botocore.exceptions import ClientError

from common import bank, catalog, db, sessions
from common.log import log


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def _cors(event):
    allowed = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    origin = (event.get("headers") or {}).get("origin") or (event.get("headers") or {}).get("Origin")
    if origin and origin in allowed:
        return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
    return {}


def _reply(event, status, body):
    return {"statusCode": status, "headers": {"Content-Type": "application/json", **_cors(event)},
            "body": json.dumps(body)}


def _user(event):
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
    if not claims.get("sub"):
        raise HttpError(401, "Sign in again.")
    return claims["sub"]


def _own_session(session_id, user_id):
    meta = db.get(db.session_pk(session_id), "META") if session_id else None
    if not meta or meta.get("userId") != user_id:
        raise HttpError(404, "Session not found.")
    return meta


def create(event, user_id):
    try:
        body = json.loads(event.get("body") or "{}")
    except ValueError:
        raise HttpError(400, "The body must be JSON.")
    topic, difficulty = body.get("topic"), body.get("difficulty")
    language, duration = body.get("language"), body.get("durationMinutes")
    if topic not in catalog.TOPICS:
        raise HttpError(400, f"Unknown topic. Choose one of: {', '.join(catalog.TOPICS)}.")
    if difficulty not in catalog.DIFFICULTIES:
        raise HttpError(400, "difficulty must be easy, medium or hard.")
    if language not in catalog.LANGUAGES:
        raise HttpError(400, "language must be python, java or cpp.")
    if duration not in catalog.DURATIONS:
        raise HttpError(400, "durationMinutes must be 20, 30, 45 or 60.")

    question_id, left = bank.pick_unseen(user_id, topic, difficulty)
    if question_id is None and not os.environ.get("QUESTION_MACHINE_ARN"):
        raise HttpError(503, "No question is ready for this topic and difficulty yet. Try another one.")
    session_id = str(uuid.uuid4())
    meta = {"PK": db.session_pk(session_id), "SK": "META", "userId": user_id, "status": "GENERATING",
            "topic": topic, "difficulty": difficulty, "language": language, "durationMinutes": duration,
            "createdAt": db.now_ms(), "hintsUsed": 0, "hintLimit": catalog.HINT_LIMIT}
    db.table().put_item(Item=meta)

    status = "GENERATING"
    if question_id and sessions.start_question(session_id, meta, question_id, "GENERATING"):
        status = "ACTIVE"
    else:
        bank.start_generation(topic, difficulty, "fallback", session_id)
    if left < catalog.LOW_WATER:
        bank.request_refill(topic, difficulty)
    log("INFO", "session created", sessionId=session_id, status=status, topic=topic, difficulty=difficulty,
        unseenLeft=left)
    return 201, {"sessionId": session_id, "status": status}


def finish(session_id, reason):
    """End the session and start Scoring. Returns True if this call ended it."""
    old = sessions.end_session(session_id, reason)
    if old is None:
        return False
    _delete_schedule(session_id)
    if old.get("questionId"):
        db.table().put_item(Item={"PK": db.session_pk(session_id), "SK": "REPORT", "status": "SCORING",
                                  "updatedAt": db.now_ms()})
        arn = os.environ.get("SCORING_MACHINE_ARN")
        if arn:
            boto3.client("stepfunctions").start_execution(
                stateMachineArn=arn, name=f"score-{session_id}", input=json.dumps({"sessionId": session_id}))
        else:
            log("WARN", "scoring not configured", sessionId=session_id)
    return True


def _delete_schedule(session_id):
    if not os.environ.get("END_FUNCTION_ARN"):
        return
    try:
        boto3.client("scheduler").delete_schedule(Name=f"end-{session_id}",
                                                  GroupName=os.environ.get("SCHEDULE_GROUP", "default"))
    except ClientError as error:
        if error.response["Error"]["Code"] != "ResourceNotFoundException":
            log("WARN", "could not delete end schedule", sessionId=session_id, error=str(error))


def end(session_id, user_id):
    _own_session(session_id, user_id)
    finish(session_id, "finished")
    return 200, {"status": "ENDED"}


def report(session_id, user_id):
    meta = _own_session(session_id, user_id)
    item = db.get(db.session_pk(session_id), "REPORT")
    if not item:
        if meta.get("status") == "ENDED":
            raise HttpError(404, "This session ended before its question was ready, so it has no report.")
        raise HttpError(409, "The session has not ended yet.")
    if item["status"] == "SCORING":
        return 200, {"status": "SCORING"}
    if item["status"] != "READY":
        raise HttpError(500, "Scoring failed for this session.")
    body = boto3.client("s3").get_object(Bucket=os.environ["REPORTS_BUCKET"], Key=item["reportKey"])["Body"]
    return 200, json.loads(body.read())


def handler(event, _context):
    if "httpMethod" not in event:  # EventBridge Scheduler, at endsAt
        ended = finish(event["sessionId"], event.get("reason", "time_up"))
        return {"ended": ended}
    try:
        user_id = _user(event)
        route = (event["httpMethod"], event.get("resource"))
        session_id = (event.get("pathParameters") or {}).get("id")
        if route == ("POST", "/sessions"):
            status, body = create(event, user_id)
        elif route == ("POST", "/sessions/{id}/end"):
            status, body = end(session_id, user_id)
        elif route == ("GET", "/sessions/{id}/report"):
            status, body = report(session_id, user_id)
        else:
            raise HttpError(404, "Not found.")
    except HttpError as error:
        status, body = error.status, {"message": error.message}
    except Exception as error:
        log("ERROR", "request failed", resource=event.get("resource"), error=type(error).__name__)
        status, body = 500, {"message": "Something went wrong. Try again."}
    return _reply(event, status, body)
