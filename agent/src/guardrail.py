"""Amazon Bedrock Guardrails: the prompt attack filter on what the candidate writes, and the denied topic
"full solutions" on both sides (infra/agent.yaml).

ApplyGuardrail is called on its own rather than inside the model request, so it
works the same with both Bedrock services that serve Claude (llm.py).
"""
import os

import boto3
from botocore.config import Config

from common.log import log

INPUT, OUTPUT = "INPUT", "OUTPUT"


def _client():
    return boto3.client("bedrock-runtime", config=Config(connect_timeout=2, read_timeout=5, retries={"max_attempts": 2}))


def blocked(text, source):
    """True if the guardrail stops this text.

    If the guardrail cannot be reached this returns False: the interview goes
    on, because the code check and the reviewer still have to pass the reply.
    """
    guardrail = os.environ.get("GUARDRAIL_ID")
    if not guardrail:
        return False
    try:
        result = _client().apply_guardrail(
            guardrailIdentifier=guardrail, guardrailVersion=os.environ.get("GUARDRAIL_VERSION", "DRAFT"),
            source=source, content=[{"text": {"text": text}}],
        )
    except Exception as error:
        log("ERROR", "guardrail unavailable", source=source, error=type(error).__name__)
        return False
    return result["action"] == "GUARDRAIL_INTERVENED"
