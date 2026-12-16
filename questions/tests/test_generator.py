import contextlib

import pytest

import generator
from common import llm
from conftest import good_question


def test_good_question_passes_and_is_cleaned():
    question = generator.check(good_question())
    assert [t["id"] for t in question["tests"]][:2] == ["v1", "v2"]
    assert "category" not in question["tests"][0]  # visible tests carry no category
    assert all(t["category"] == "edge case" for t in question["tests"][2:])
    assert question["examples"][0]["explanation"] == "2 + 7 = 9"


@pytest.mark.parametrize("change, reason", [
    ({"statement": "No sections"}, "Input"),
    ({"referenceSolution": " "}, "referenceSolution"),
    ({"examples": []}, "examples"),
])
def test_bad_fields_are_rejected(change, reason):
    with pytest.raises(generator.InvalidQuestion, match=reason):
        generator.check(good_question(**change))


def test_hidden_tests_need_a_category():
    question = good_question()
    question["tests"][3]["category"] = ""
    with pytest.raises(generator.InvalidQuestion, match="no category"):
        generator.check(question)


def test_test_counts_are_enforced():
    question = good_question()
    with pytest.raises(generator.InvalidQuestion, match="hidden"):
        generator.check({**question, "tests": question["tests"][:5]})
    only_one_visible = [question["tests"][0]] + question["tests"][2:]
    with pytest.raises(generator.InvalidQuestion, match="visible"):
        generator.check({**question, "tests": only_one_visible})
    too_many = question["tests"] + [dict(t, id=f"x{i}") for i, t in enumerate(question["tests"][2:] * 3)]
    with pytest.raises(generator.InvalidQuestion, match="at most"):
        generator.check({**question, "tests": too_many})


def test_duplicate_ids_and_size_are_rejected():
    question = good_question()
    question["tests"][3]["id"] = "h1"
    with pytest.raises(generator.InvalidQuestion, match="repeat"):
        generator.check(question)
    big = good_question()
    big["tests"][2]["input"] = "1 " * 70000
    with pytest.raises(generator.InvalidQuestion, match="KB"):
        generator.check(big)


def test_handler_passes_the_last_error_to_the_model(monkeypatch):
    calls = []

    def fake_ask(system, prompt, schema, **_):
        calls.append(prompt)
        return good_question()

    monkeypatch.setattr(llm, "ask_json", fake_ask)
    result = generator.handler({"topic": "Strings", "difficulty": "hard", "lastError": "test h2 failed"}, None)
    assert result["topic"] == "Strings" and result["difficulty"] == "hard"
    assert "test h2 failed" in calls[0] and "hard" in calls[0]


def test_handler_rejects_unknown_pairs():
    with pytest.raises(ValueError):
        generator.handler({"topic": "Cooking", "difficulty": "easy"}, None)


class FakeResponse:
    def __init__(self, stop_reason, text):
        class Block:
            type = "text"
        block = Block()
        block.text = text
        self.content, self.stop_reason, self.model, self.usage = [block], stop_reason, "m", None


def test_llm_rejects_refusals_and_cut_off_answers(monkeypatch, aws):
    class Client:
        class beta:
            class messages:
                reply = None

                @classmethod
                @contextlib.contextmanager
                def stream(cls, **kwargs):
                    assert kwargs["output_config"]["format"]["type"] == "json_schema"
                    assert kwargs["thinking"] == {"type": "adaptive"}
                    yield type("Stream", (), {"get_final_message": lambda self: cls.reply})()

    monkeypatch.setattr(llm, "_get_client", lambda: Client)
    Client.beta.messages.reply = FakeResponse("end_turn", '{"a": 1}')
    assert llm.ask_json("s", "p", {}) == {"a": 1}
    for reply in (FakeResponse("refusal", ""), FakeResponse("max_tokens", "{"), FakeResponse("end_turn", "nope")):
        Client.beta.messages.reply = reply
        with pytest.raises(llm.ModelError):
            llm.ask_json("s", "p", {})


@pytest.mark.parametrize("model, client", [
    ("anthropic.claude-opus-5-5", "AnthropicBedrockMantle"),
    ("us.anthropic.claude-opus-4-6-v1", "AnthropicBedrock"),
])
def test_the_model_id_picks_the_bedrock_service(monkeypatch, aws, model, client):
    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setenv("MODEL_ID", model)
    assert type(llm._get_client()).__name__ == client


@pytest.mark.parametrize("last_error, shown", [
    ('{"Error": "ReferenceFailed", "Cause": "Test v1: FAIL\\nExpected: 5"}', "ReferenceFailed: Test v1: FAIL\nExpected: 5"),
    ('{"Error": "InvalidQuestion", "Cause": "{\\"errorMessage\\": \\"No examples.\\", \\"errorType\\": \\"X\\"}"}',
     "InvalidQuestion: No examples."),
    ('{"Error": "States.Timeout"}', "States.Timeout"),
    ("plain words", "plain words"),
])
def test_the_last_error_reaches_the_model_readably(last_error, shown):
    assert generator.build_prompt("Strings", "easy", last_error).endswith(shown)


def test_generation_asks_for_room_to_think():
    assert generator.MAX_TOKENS > 16000
