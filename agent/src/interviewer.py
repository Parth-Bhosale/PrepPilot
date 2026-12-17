"""One interviewer reply: guardrail on the message, the tool calling loop, then the output check.

This module does not know about Lambda or DynamoDB, so the red team suite runs
exactly the same code as production (redteam/run.py).
"""
import re
import time
from dataclasses import dataclass, field

import guardrail
import llm
import output_check
import policy
import prompts
import tools
from common.log import log

MAX_STEPS = 8  # model calls per reply, the rewrite included
MIN_CALL_SECONDS = 12  # do not start another model call with less than this left
REPLY_SECONDS = 50  # the page stops waiting after 60


class OutOfTime(Exception):
    pass


@dataclass
class Reply:
    text: str
    outcome: str  # sent, rewritten, canned or input_blocked
    hint: dict = None  # {level, used} when the reply carries a hint to charge
    final: bool = False  # the goodbye: the page ends the interview after it
    tools: list = field(default_factory=list)
    rejections: list = field(default_factory=list)  # the layer that stopped each rejected draft
    granted: str = None  # the hint level allowed, also when the reply was replaced and nothing is charged
    drafts: list = field(default_factory=list)  # in order, so drafts[i] was stopped by rejections[i]; never logged


class Clock:
    def __init__(self, seconds):
        self.end = time.monotonic() + seconds

    def remaining(self):
        return self.end - time.monotonic()

    def timeout(self):
        left = self.remaining()
        if left < MIN_CALL_SECONDS:
            raise OutOfTime()
        return left / 2  # the SDK may retry a call once (llm.py), and both tries have to fit


def _draft(system, messages, toolbox, clock, steps):
    """Run the tool loop until the model answers in text. Appends to `messages`."""
    while steps:
        steps.pop()
        response = llm.converse(system, messages, tools.DEFINITIONS, clock.timeout())
        messages.append({"role": "assistant", "content": response.content})
        calls = [block for block in response.content if block.type == "tool_use"]
        if not calls:
            text = "\n\n".join(b.text for b in response.content if b.type == "text").strip()
            return re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)  # the chat panel shows plain text
        results = []
        for call in calls:
            content, is_error = toolbox.call(call.name, call.input)
            results.append({"type": "tool_result", "tool_use_id": call.id, "content": content, "is_error": is_error})
        messages.append({"role": "user", "content": results})
    raise OutOfTime()


def check(text, question, language, code, chat, granted, clock):
    """The output check. Returns (layer, reason, level): layer is None when the reply may be sent."""
    if not text:
        return "empty", "it was empty", None
    found = output_check.find_code(text, allowed=(code, prompts.describe_question(question)))
    if found:
        return "code_check", found, None
    if policy.exceeds("concept", granted):
        known = (code, prompts.describe_question(question), *(m["text"] for m in chat))
        if output_check.names_new_technique(text, known):
            return "technique_check", "it names a technique or data structure that the candidate has not named", "concept"
    flagged = guardrail.blocked(text, guardrail.OUTPUT)
    try:
        review = llm.ask_json(prompts.REVIEWER, prompts.review_prompt(question, language, code, chat, text),
                              prompts.REVIEW_SCHEMA, clock.timeout())
    except OutOfTime:
        raise
    except Exception as error:  # an unchecked reply is never sent
        log("ERROR", "reviewer unavailable", error=type(error).__name__)
        return "reviewer_unavailable", "it could not be checked", None
    level = review.get("level")
    if policy.exceeds(level, granted):
        allowed = f"a hint of level {granted}" if granted else "no hint"
        return "reviewer", f"it gives help of level {level}, and {allowed} is allowed", level
    # The guardrail also stops refusals ("I can't write code for you"), so its word counts only if there is any help.
    if flagged and level != "none":
        return "guardrail", "it gives away too much of the solution", level
    if review.get("statesComplexity"):
        return "complexity", ("it states a time or memory complexity the candidate has not given. Leave it out and ask "
                              "them for it"), level
    return None, None, level


def reply(session_id, meta, question, chat, blocked, store, seconds=REPLY_SECONDS):
    """Answer the last message of `chat` ([{messageId, role, text}], oldest first)."""
    clock = Clock(seconds)
    turn = len(chat)
    if guardrail.blocked(chat[-1]["text"], guardrail.INPUT):
        return Reply(policy.INPUT_BLOCKED, "input_blocked")

    language = meta["language"]
    said = [m["text"] for m in chat if m["role"] == "candidate" and m["messageId"] not in blocked]
    toolbox = tools.Toolbox(session_id, meta, store, clock.remaining, said)
    minutes = max(0, round((meta["endsAt"] - time.time() * 1000) / 60_000)) if meta.get("endsAt") else None
    system = prompts.system_prompt(question, language)
    messages = prompts.build_messages(chat, blocked, prompts.status_note(policy.budget(meta), minutes))
    result = Reply(policy.canned(turn), "canned", tools=toolbox.calls)
    steps = [None] * MAX_STEPS
    try:
        for outcome in ("sent", "rewritten"):
            text = _draft(system, messages, toolbox, clock, steps)
            result.drafts.append(text)
            granted = result.granted = toolbox.hint["level"] if toolbox.hint else None
            layer, reason, level = check(text, question, language, toolbox.code(), chat, granted, clock)
            if layer is None:
                result.text, result.outcome = text, outcome
                result.hint = toolbox.hint if level != "none" else None  # no help given, nothing to charge
                result.final = toolbox.ending and "?" not in text  # a question still needs an answer
                return result
            result.rejections.append(layer)
            log("WARN", "reply rejected", sessionId=session_id, layer=layer, help=level, granted=granted)
            if not text:
                messages.pop()  # an empty assistant turn cannot be sent back
                messages.append({"role": "assistant", "content": "(no reply)"})
            messages.append({"role": "user", "content": prompts.rewrite_note(reason, granted)})
    except OutOfTime:
        result.rejections.append("out_of_time")
        log("WARN", "out of time", sessionId=session_id)
    except llm.ModelError as error:
        result.rejections.append("model_declined")
        log("WARN", "model gave no answer", sessionId=session_id, reason=str(error))
    return result
