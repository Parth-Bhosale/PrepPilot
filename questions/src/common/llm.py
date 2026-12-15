"""Claude on Amazon Bedrock, through the Anthropic SDK's Bedrock client.

Responses are constrained to a JSON schema (structured outputs), so the reply
is always parseable JSON; the callers still check what it says.
MODEL_ID and FALLBACK_MODEL_ID come from the stack parameters. When the model
declines (stop_reason "refusal"), the request is retried on the fallback model.
"""
import json
import os

from common.log import log


class ModelError(Exception):
    """The model gave no usable answer. Step Functions retries the state."""


_client = None


def _get_client():
    global _client
    if _client is None:
        from anthropic import AnthropicBedrockMantle, BetaRefusalFallbackMiddleware

        fallback = os.environ.get("FALLBACK_MODEL_ID", "")
        middleware = [BetaRefusalFallbackMiddleware([{"model": fallback}])] if fallback else []
        _client = AnthropicBedrockMantle(aws_region=os.environ.get("AWS_REGION", "us-east-1"),
                                         middleware=middleware, max_retries=3, timeout=240)
    return _client


def ask_json(system, prompt, schema, effort="high", max_tokens=16000):
    """Return the model's answer as a dict matching `schema`."""
    response = _get_client().beta.messages.create(
        model=os.environ["MODEL_ID"],
        max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    usage = getattr(response, "usage", None)
    log("INFO", "model call", model=response.model, stopReason=response.stop_reason,
        inputTokens=getattr(usage, "input_tokens", None), outputTokens=getattr(usage, "output_tokens", None))
    if response.stop_reason == "refusal":
        raise ModelError("The model declined the request.")
    if response.stop_reason == "max_tokens":
        raise ModelError("The answer was cut off at max_tokens.")
    text = next((block.text for block in response.content if block.type == "text"), None)
    if text is None:
        raise ModelError("The answer had no text.")
    try:
        return json.loads(text)
    except ValueError as error:
        raise ModelError(f"The answer was not JSON: {error}")
