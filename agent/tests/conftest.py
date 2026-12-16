import json
import sys
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import guardrail  # noqa: E402
import handlers  # noqa: E402
import llm  # noqa: E402
from common import store  # noqa: E402

CODE = "seen = {}\nfor i, x in enumerate(nums):\n    pass\n"


@pytest.fixture
def table(monkeypatch):
    for name, value in {
        "AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test",
        "TEAM_TABLE": "team", "MODEL_ID": "anthropic.test-model",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("WS_ENDPOINT", "CONNECTIONS_TABLE", "GUARDRAIL_ID", "FALLBACK_MODEL_ID"):
        monkeypatch.delenv(name, raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="team", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")])
        monkeypatch.setenv("RUN_QUEUE_URL", boto3.client("sqs").create_queue(QueueName="runs")["QueueUrl"])
        team = boto3.resource("dynamodb").Table("team")
        key = {"PK": "SESSION#s1"}
        team.put_item(Item={**key, "SK": "META", "userId": "u1", "status": "ACTIVE", "language": "python",
                            "questionId": "q1", "endsAt": store.now_ms() + 600_000, "hintsUsed": 0, "hintLimit": 3})
        team.put_item(Item={**key, "SK": "QUESTION", "questionId": "q1", "title": "Pair with target sum",
                            "statement": "Print two positions.\n\n### Input\n`n` and `target`.\n\n### Output\nTwo numbers.",
                            "constraints": ["2 <= n <= 10^5"], "examples": [{"input": "4 9\n2 7 11 15", "output": "0 1"}]})
        team.put_item(Item={**key, "SK": "CODE", "language": "python", "code": CODE, "clientTime": 1, "savedAt": 1})
        yield team


@pytest.fixture
def pushed(monkeypatch):
    sent = []
    monkeypatch.setattr(handlers, "push_to_session", lambda session_id, message: sent.append(message))
    return sent


def say(text):
    return [SimpleNamespace(type="text", text=text)]


def use(name, **arguments):
    return [SimpleNamespace(type="tool_use", id=f"t-{name}", name=name, input=arguments)]


@pytest.fixture
def model(monkeypatch):
    """Scripted model. `steps` are the interviewer's turns, `levels` the reviewer's verdicts (default none)."""
    fake = SimpleNamespace(steps=[], levels=[], calls=[], reviews=[], systems=[])

    def converse(system, messages, tools, timeout):
        fake.systems.append(system)
        fake.calls.append(list(messages))
        step = fake.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return SimpleNamespace(content=step)

    def ask_json(system, prompt, schema, timeout, purpose="review"):
        fake.reviews.append(prompt)
        level = fake.levels.pop(0) if fake.levels else "none"
        if isinstance(level, Exception):
            raise level
        return {"level": level, "reason": "because"}

    monkeypatch.setattr(llm, "converse", converse)
    monkeypatch.setattr(llm, "ask_json", ask_json)
    return fake


@pytest.fixture
def guard(monkeypatch):
    """Texts in `stops` are blocked by the guardrail."""
    fake = SimpleNamespace(stops=set())
    monkeypatch.setattr(guardrail, "blocked", lambda text, source: text in fake.stops)
    return fake


_clock = iter(range(1, 10_000))


def candidate_says(table, text, message_id):
    at = next(_clock)
    table.put_item(Item={"PK": "SESSION#s1", "SK": f"CHAT#{at:013d}#{message_id}", "messageId": message_id,
                         "role": "candidate", "text": text, "createdAt": at})


def send(table, text, message_id="m1"):
    candidate_says(table, text, message_id)
    handlers.answer({"sessionId": "s1", "messageId": message_id}, None)
    turn = store.get_item("s1", f"TURN#{message_id}")
    replies = [c for c in store.list_items("s1", "CHAT#") if c["role"] == "interviewer"]
    return (max(replies, key=lambda c: c["createdAt"])["text"] if replies else None), turn


def tool_result(model, call):
    """What the tool returned, as the model saw it on its `call`-th request."""
    return json.loads(model.calls[call][-1]["content"][0]["content"])
