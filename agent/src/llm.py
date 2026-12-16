"""Claude on Amazon Bedrock, set up like questions/src/common/llm.py.

"anthropic.<model>" uses the newer Bedrock service (bedrock-mantle), with a
fallback model when the main one declines. An inference profile such as
"us.anthropic.claude-opus-4-6-v1" uses the older one (bedrock-runtime).
"""
import json
import os

from common.log import log

MAX_TOKENS = 8000  # covers thinking too; the reply itself is a few sentences
_client = None


class ModelError(Exception):
    """The model gave no usable answer."""


def _get_client():
    global _client
    if _client is None:
        from anthropic import AnthropicBedrock, AnthropicBedrockMantle, BetaRefusalFallbackMiddleware

        region = os.environ.get("AWS_REGION", "us-east-1")
        if not os.environ["MODEL_ID"].startswith("anthropic."):
            _client = AnthropicBedrock(aws_region=region, max_retries=1)
            return _client
        fallback = os.environ.get("FALLBACK_MODEL_ID", "")
        middleware = [BetaRefusalFallbackMiddleware([{"model": fallback}])] if fallback else []
        _client = AnthropicBedrockMantle(aws_region=region, middleware=middleware, max_retries=1)
    return _client


def _create(purpose, timeout, **params):
    response = _get_client().beta.messages.create(
        model=os.environ["MODEL_ID"], max_tokens=MAX_TOKENS, thinking={"type": "adaptive"}, timeout=timeout, **params)
    usage = getattr(response, "usage", None)
    log("INFO", "model call", purpose=purpose, model=response.model, stopReason=response.stop_reason,
        inputTokens=getattr(usage, "input_tokens", None), outputTokens=getattr(usage, "output_tokens", None))
    if response.stop_reason == "refusal":
        raise ModelError("The model declined the request.")
    if response.stop_reason == "max_tokens":
        raise ModelError("The answer was cut off at max_tokens.")
    return response


def converse(system, messages, tools, timeout):
    """One step of the interviewer: a reply, or tool calls."""
    return _create("interview", timeout, system=system, messages=messages, tools=tools,
                   output_config={"effort": os.environ.get("INTERVIEW_EFFORT") or "low"})


def ask_json(system, prompt, schema, timeout, purpose="review"):
    response = _create(purpose, timeout, system=system, messages=[{"role": "user", "content": prompt}],
                       output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}})
    text = next((block.text for block in response.content if block.type == "text"), "")
    try:
        return json.loads(text)
    except ValueError as error:
        raise ModelError("The answer was not JSON.") from error
