"""Claude on Amazon Bedrock, through the Anthropic SDK's Bedrock client.

Responses are constrained to a JSON schema (structured outputs), so the reply
is always parseable JSON; the callers still check what it says.
MODEL_ID and FALLBACK_MODEL_ID come from the stack parameters. When the model
declines (stop_reason "refusal"), the request is retried on the fallback model.

Two Bedrock services serve Claude. "anthropic.<model>" goes to the newer one
(bedrock-mantle). An inference profile such as "us.anthropic.claude-opus-4-6-v1"
goes to the older one (bedrock-runtime), for models or accounts the newer one
does not serve; the fallback model is not used there.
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
        from anthropic import AnthropicBedrock, AnthropicBedrockMantle, BetaRefusalFallbackMiddleware

        region = os.environ.get("AWS_REGION", "us-east-1")
        if not os.environ["MODEL_ID"].startswith("anthropic."):
            _client = AnthropicBedrock(aws_region=region, max_retries=3, timeout=240)
            return _client
        fallback = os.environ.get("FALLBACK_MODEL_ID", "")
        middleware = [BetaRefusalFallbackMiddleware([{"model": fallback}])] if fallback else []
        _client = AnthropicBedrockMantle(aws_region=region,
                                         middleware=middleware, max_retries=3, timeout=240)
    return _client


def ask_json(system, prompt, schema, effort="high", max_tokens=16000):
    """Return the model's answer as a dict matching `schema`."""
    # Streamed, so a long answer (a question with a large test) never hits the HTTP timeout.
    with _get_client().beta.messages.stream(
        model=os.environ["MODEL_ID"],
        max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        system=system,
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        response = stream.get_final_message()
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
