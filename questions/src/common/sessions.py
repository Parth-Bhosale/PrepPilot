"""Session state changes shared by the Session Manager and the question pipeline."""
import json
import os
from datetime import datetime, timezone

import boto3

from common import bank, db
from common.log import log
from common.push import push_to_session

END_GRACE_MS = 30 * 1000


def start_question(session_id, meta, question_id, from_status):
    """Put the question on the session and start the clock. False if the session moved on meanwhile."""
    question = db.get(db.question_pk(question_id), "META")
    public = bank.public_question(question)
    started = db.now_ms()
    ends = started + int(meta["durationMinutes"]) * 60 * 1000
    client = db.table().meta.client
    try:
        client.transact_write_items(TransactItems=[
            {"Update": {
                "TableName": db.table().name,
                "Key": {"PK": db.session_pk(session_id), "SK": "META"},
                "UpdateExpression": "SET #status = :active, questionId = :q, startedAt = :s, endsAt = :e",
                "ConditionExpression": "#status = :from",
                "ExpressionAttributeNames": {"#status": "status"},
                "ExpressionAttributeValues": {":active": "ACTIVE", ":q": question_id, ":s": started,
                                              ":e": ends, ":from": from_status},
            }},
            {"Put": {"TableName": db.table().name,
                     "Item": {"PK": db.session_pk(session_id), "SK": "QUESTION", **public}}},
            {"Put": {"TableName": db.table().name,
                     "Item": {"PK": db.user_pk(meta["userId"]), "SK": f"SEEN#{question_id}",
                              "sessionId": session_id, "seenAt": started}}},
        ])
    except Exception as error:
        if db.is_conditional_failure(error):
            log("WARN", "session moved on before its question was ready", sessionId=session_id)
            return None
        raise
    schedule_end(session_id, ends)
    log("INFO", "question started", sessionId=session_id, questionId=question_id)
    return {"question": public, "startedAt": started, "endsAt": ends}


def deliver_generated(session_id, question_id):
    """The pipeline made a question for a GENERATING session: start it and tell the page."""
    meta = db.get(db.session_pk(session_id), "META")
    if not meta or meta.get("status") != "GENERATING":
        return False
    started = start_question(session_id, meta, question_id, "GENERATING")
    if not started:
        return False
    try:
        push_to_session(session_id, {"type": "question_ready", "question": started["question"],
                                     "endsAt": started["endsAt"]})
    except Exception as error:  # the page also gets it from session_state on sync
        log("WARN", "question_ready push failed", sessionId=session_id, error=str(error))
    return True


def end_session(session_id, reason, with_report=False):
    """Mark the session ENDED. Returns the META before the change, or None if it had already ended.

    with_report: a session that had a question also gets REPORT {status: SCORING}, written before session_ended
    is pushed, so the report page the browser opens next never finds the report missing.
    """
    try:
        result = db.table().update_item(
            Key={"PK": db.session_pk(session_id), "SK": "META"},
            UpdateExpression="SET #status = :ended, endedAt = :now, endReason = :reason",
            ConditionExpression="attribute_exists(PK) AND #status <> :ended",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":ended": "ENDED", ":now": db.now_ms(), ":reason": reason},
            ReturnValues="ALL_OLD",
        )
    except Exception as error:
        if db.is_conditional_failure(error):
            return None
        raise
    log("INFO", "session ended", sessionId=session_id, reason=reason)
    old = result["Attributes"]
    if with_report and old.get("questionId"):
        db.table().put_item(Item={"PK": db.session_pk(session_id), "SK": "REPORT", "status": "SCORING",
                                  "updatedAt": db.now_ms()})
    try:
        push_to_session(session_id, {"type": "session_ended", "reason": reason})
    except Exception as error:
        log("WARN", "session_ended push failed", sessionId=session_id, error=str(error))
    return old


def schedule_end(session_id, ends_at):
    """End the session at endsAt even if the page was closed (EventBridge Scheduler, one time)."""
    target, role = os.environ.get("END_FUNCTION_ARN"), os.environ.get("SCHEDULER_ROLE_ARN")
    if not target or not role:
        return
    at = datetime.fromtimestamp((ends_at + END_GRACE_MS) / 1000, tz=timezone.utc)
    boto3.client("scheduler").create_schedule(
        Name=f"end-{session_id}",
        GroupName=os.environ.get("SCHEDULE_GROUP", "default"),
        ScheduleExpression=f"at({at.strftime('%Y-%m-%dT%H:%M:%S')})",
        ScheduleExpressionTimezone="UTC",
        FlexibleTimeWindow={"Mode": "OFF"},
        ActionAfterCompletion="DELETE",
        Target={"Arn": target, "RoleArn": role,
                "Input": json.dumps({"sessionId": session_id, "reason": "time_up"})},
    )

