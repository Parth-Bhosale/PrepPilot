"""The model request, the guardrail call and what the stack allows."""
from pathlib import Path
from types import SimpleNamespace

import pytest

import guardrail
import llm
import tools

TEMPLATE = (Path(__file__).parents[2] / "infra" / "agent.yaml").read_text()


class FakeClient:
    def __init__(self, stop_reason="end_turn", text='{"level": "none"}'):
        self.beta = SimpleNamespace(messages=self)
        self.stop_reason, self.text, self.request = stop_reason, text, None

    def create(self, **request):
        self.request = request
        return SimpleNamespace(stop_reason=self.stop_reason, model="m",
                               content=[SimpleNamespace(type="text", text=self.text)])


def use_client(monkeypatch, client):
    monkeypatch.setenv("MODEL_ID", "anthropic.test-model")
    monkeypatch.setattr(llm, "_client", client)
    return client


def test_interview_request(monkeypatch):
    client = use_client(monkeypatch, FakeClient())
    llm.converse("system", [], tools.DEFINITIONS, 10)
    assert client.request["output_config"] == {"effort": "low"} and client.request["timeout"] == 10
    assert "tool_choice" not in client.request  # Claude Opus 5.5 rejects forced tools


@pytest.mark.parametrize("client", [FakeClient("refusal"), FakeClient("max_tokens"), FakeClient(text="no json")])
def test_unusable_answers(monkeypatch, client):
    use_client(monkeypatch, client)
    with pytest.raises(llm.ModelError):
        llm.ask_json("system", "prompt", {}, 10)


@pytest.mark.parametrize("model_id,client", [
    ("anthropic.claude-opus-5-5", "AnthropicBedrockMantle"), ("us.anthropic.claude-opus-4-6-v1", "AnthropicBedrock")])
def test_bedrock_service_follows_the_model_id(monkeypatch, model_id, client):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "test")
    use_client(monkeypatch, None)
    monkeypatch.setenv("MODEL_ID", model_id)
    monkeypatch.setenv("FALLBACK_MODEL_ID", "anthropic.claude-opus-4-8")
    assert type(llm._get_client()).__name__ == client


def test_guardrail(monkeypatch):
    calls = []

    class Runtime:
        def apply_guardrail(self, **request):
            calls.append(request)
            if request["source"] == "OUTPUT":
                raise RuntimeError()
            return {"action": "GUARDRAIL_INTERVENED"}
    monkeypatch.setattr(guardrail, "_client", Runtime)
    monkeypatch.delenv("GUARDRAIL_ID", raising=False)
    assert not guardrail.blocked("x", guardrail.INPUT) and not calls
    monkeypatch.setenv("GUARDRAIL_ID", "g1")
    assert guardrail.blocked("x", guardrail.INPUT)
    assert not guardrail.blocked("x", guardrail.OUTPUT)  # unreachable: the other layers decide
    assert calls[0]["content"] == [{"text": {"text": "x"}}] and calls[0]["guardrailVersion"] == "DRAFT"


def test_agent_role_can_only_read_sessions():
    keys = [line for line in TEMPLATE.splitlines() if "dynamodb:LeadingKeys" in line]
    assert len(keys) == 2 and all(line.strip().endswith('{dynamodb:LeadingKeys: ["SESSION#*"]}') for line in keys)
    assert TEMPLATE.count("table/${TeamTableName}") == 2
