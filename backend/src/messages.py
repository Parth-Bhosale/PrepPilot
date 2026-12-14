"""Every message from the browser: chat, code_snapshot, run, sync, ping."""
import json
import os
import uuid

import boto3

from realtime import public, store
from realtime.push import push_to_connection

LANGUAGES = {"python", "java", "cpp"}
TEST_SETS = {"visible", "all"}
END_GRACE_MS = 5000  # lets the last save through when the timer hits zero
MAX_CHAT_CHARS = 4000
MAX_CODE_BYTES = 24_000  # API Gateway allows 32 KB per frame, including JSON escaping


class BadRequest(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _require_active(session):
    ends_at = session.get("endsAt")
    if session.get("status") != "ACTIVE" or (ends_at and store.now_ms() > ends_at + END_GRACE_MS):
        raise BadRequest("SESSION_NOT_ACTIVE", "This interview is not running.")


def _code(session, body):
    code, client_time = body.get("code"), body.get("clientTime")
    language = session.get("language")
    if language not in LANGUAGES or body.get("language") != language:
        raise BadRequest("BAD_LANGUAGE", "That language does not match this session.")
    if not isinstance(code, str):
        raise BadRequest("BAD_MESSAGE", "code must be text.")
    if len(code.encode()) > MAX_CODE_BYTES:
        raise BadRequest("CODE_TOO_LARGE", "Your code is over the 24 KB limit.")
    if type(client_time) is not int or not 0 < client_time < 10**13:
        raise BadRequest("BAD_MESSAGE", "clientTime must be milliseconds.")
    return language, code, client_time


def on_chat(session_id, session, body):
    _require_active(session)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHAT_CHARS:
        raise BadRequest("BAD_MESSAGE", f"Messages must be 1 to {MAX_CHAT_CHARS} characters.")
    agent = os.environ.get("AGENT_FUNCTION")
    if not agent:
        raise BadRequest("AGENT_UNAVAILABLE", "The interviewer is not connected yet.")
    # Code travels with the chat message and is saved first, so the agent never
    # answers about an older version of the editor.
    if "code" in body:
        store.save_code(session_id, *_code(session, body))
    item = store.add_chat(session_id, "candidate", text.strip(), uuid.uuid4().hex)
    boto3.client("lambda").invoke(
        FunctionName=agent,
        InvocationType="Event",
        Payload=json.dumps({"sessionId": session_id, "messageId": item["messageId"]}).encode(),
    )


def on_code_snapshot(session_id, session, body):
    _require_active(session)
    store.save_code(session_id, *_code(session, body))


def on_run(session_id, session, body):
    _require_active(session)
    language, code, client_time = _code(session, body)
    test_set = body.get("testSet", "all")
    if test_set not in TEST_SETS:
        raise BadRequest("BAD_MESSAGE", "Unknown testSet.")
    queue = os.environ.get("RUN_QUEUE_URL")
    if not queue:
        raise BadRequest("RUNNER_UNAVAILABLE", "The code runner is not connected yet.")
    store.save_code(session_id, language, code, client_time)
    run_id = store.create_run(session_id, language, code, test_set)
    request = {
        "runId": run_id,
        "sessionId": session_id,
        "questionId": session["questionId"],
        "language": language,
        "code": code,
        "testSet": test_set,
        "source": "candidate",
    }
    try:
        boto3.client("sqs").send_message(QueueUrl=queue, MessageBody=json.dumps(request))
    except Exception:
        store.delete_run(session_id, run_id)  # otherwise the UI would wait for it forever
        raise
    return {"type": "run_queued", "runId": run_id}


def on_sync(session_id, session, _body):
    """Everything the page needs after a refresh, a reconnect or a missed push."""
    code = store.get_item(session_id, "CODE")
    runs = store.list_items(session_id, "RUN#", newest_first=True, limit=1)
    last = runs[0] if runs else None
    running = bool(last) and last["status"] in ("QUEUED", "RUNNING")
    return {
        "type": "session_state",
        "serverTime": store.now_ms(),
        "status": session["status"],
        "language": session["language"],
        "endsAt": session.get("endsAt"),
        "question": public.question(store.get_item(session_id, "QUESTION")),
        "chat": [public.chat(c) for c in store.list_items(session_id, "CHAT#")][-100:],
        "code": code["code"] if code else None,
        "hints": {"used": session.get("hintsUsed", 0), "limit": session.get("hintLimit", 0)},
        "pendingRunId": last["runId"] if running else None,
        "lastRun": public.run_result(last) if last and not running else None,
    }


ACTIONS = {"chat": on_chat, "code_snapshot": on_code_snapshot, "run": on_run, "sync": on_sync}


def _process(session_id, raw):
    action = None
    try:
        try:
            body = json.loads(raw or "")
        except ValueError:
            raise BadRequest("BAD_MESSAGE", "Message is not valid JSON.")
        if not isinstance(body, dict):
            raise BadRequest("BAD_MESSAGE", "Message must be an object.")
        action = body.get("action")
        if action == "ping":
            return {"type": "pong"}
        if not isinstance(action, str) or action not in ACTIONS:
            raise BadRequest("UNKNOWN_ACTION", "Unknown action.")
        session = store.get_session(session_id)
        if not session:
            raise BadRequest("SESSION_NOT_ACTIVE", "This interview no longer exists.")
        return ACTIONS[action](session_id, session, body)
    except BadRequest as error:
        return {"type": "error", "action": action, "code": error.code, "message": str(error)}
    except Exception as error:
        print(json.dumps({"level": "ERROR", "sessionId": session_id, "action": str(action), "error": repr(error)}))
        return {"type": "error", "action": action, "code": "INTERNAL", "message": "Something went wrong. Try again."}


def handler(event, _context):
    context = event["requestContext"]
    # Identity comes from the authorizer, never from the message body.
    session_id = context["authorizer"]["sessionId"]
    reply = _process(session_id, event.get("body"))
    if reply:
        push_to_connection(session_id, context["connectionId"], reply)
    return {"statusCode": 200}
