"""Lambda entry points.

answer  invoked asynchronously by the realtime stack for every chat message: {sessionId, messageId}
greet   the team table's stream, when a session gets its question: says hello and introduces the problem
"""
import time

import interviewer
import policy
from common import store
from common.log import log
from common.push import push_to_session

MAX_REJECTED_TEXT = 4000


def _push(session_id, message):
    try:
        push_to_session(session_id, message)
    except Exception as error:  # already saved, so the page gets it from session_state
        log("WARN", "push failed", sessionId=session_id, type=message["type"], error=type(error).__name__)


def _chat_until(session_id, message_id):
    """The chat up to the message to answer, or None if it is not there."""
    chat = store.list_items(session_id, "CHAT#")
    for index, item in enumerate(chat):
        if item["messageId"] == message_id and item["role"] == "candidate":
            return chat[:index + 1]
    return None


def answer(event, _context):
    session_id, message_id = event["sessionId"], event["messageId"]
    if not store.claim_turn(session_id, message_id):
        log("INFO", "message already handled", sessionId=session_id)
        return
    started = time.monotonic()
    meta = store.get_item(session_id, "META")
    question = store.get_item(session_id, "QUESTION")
    chat = _chat_until(session_id, message_id)
    if not meta or meta.get("status") != "ACTIVE" or not question or not chat:
        store.finish_turn(session_id, message_id, outcome="skipped")
        log("WARN", "nothing to answer", sessionId=session_id)
        return

    try:
        reply = interviewer.reply(session_id, meta, question, chat, store.blocked_messages(session_id), store)
    except Exception as error:
        # The type and status are enough to find the cause; error text could repeat the chat.
        log("ERROR", "reply failed", sessionId=session_id, error=type(error).__name__,
            status=getattr(error, "status_code", None), requestId=getattr(error, "request_id", None))
        reply = interviewer.Reply(policy.TROUBLE, "error")

    # Save before pushing (contracts/api.md): a missed push is recovered by sync.
    try:
        message = store.save_reply(session_id, reply.text, reply.hint, reply.final)
    except store.HintConflict:
        # Two messages at once asked for the same hint, or the session ended. The hint was not charged, so do not send it.
        log("WARN", "hint not charged", sessionId=session_id)
        reply.text, reply.outcome, reply.hint = policy.canned(len(chat)), "canned", None
        message = store.save_reply(session_id, reply.text)
    _push(session_id, {"type": "agent_message", **message})
    if reply.hint:
        _push(session_id, {"type": "hint_used", "used": reply.hint["used"] + 1, "limit": int(meta["hintLimit"]),
                           "level": reply.hint["level"]})
    ms = int((time.monotonic() - started) * 1000)
    record = {"outcome": reply.outcome, "tools": reply.tools, "rejections": reply.rejections, "ms": ms,
              "hintLevel": reply.hint["level"] if reply.hint else None}
    # Kept with the session, not in the logs, so a check that stops fair replies can be found.
    rejected = [{"layer": layer, "text": text[:MAX_REJECTED_TEXT]}
                for layer, text in zip(reply.rejections, reply.drafts)]
    store.finish_turn(session_id, message_id, **record, **({"rejectedDrafts": rejected} if rejected else {}))
    log("INFO", "message answered", sessionId=session_id, **record)


def greet(event, _context):
    for record in event["Records"]:
        image = record["dynamodb"].get("NewImage") or {}
        pk, sk = image.get("PK", {}).get("S", ""), image.get("SK", {}).get("S")
        if record.get("eventName") != "INSERT" or sk != "QUESTION" or not pk.startswith("SESSION#"):
            continue
        session_id = pk.removeprefix("SESSION#")
        created_at = int(float(record["dynamodb"]["ApproximateCreationDateTime"]) * 1000)
        text = policy.greeting({"title": image.get("title", {}).get("S")})
        _push(session_id, {"type": "agent_message", **store.save_greeting(session_id, text, created_at)})
        log("INFO", "candidate greeted", sessionId=session_id)
