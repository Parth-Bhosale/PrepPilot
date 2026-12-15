import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from common import catalog  # noqa: E402


def good_question(**changes):
    question = {
        "title": "Pair with target sum",
        "statement": "Find two indexes.\n\n### Input\nn and target, then n numbers.\n\n### Output\nTwo indexes.",
        "constraints": ["2 <= n <= 10^5"],
        "examples": [{"input": "4 9\n2 7 11 15", "output": "0 1", "explanation": "2 + 7 = 9"}],
        "referenceSolution": "print('0 1')",
        "tests": [{"id": "v1", "input": "4 9\n2 7 11 15", "expected": "0 1", "hidden": False, "category": "example"},
                  {"id": "v2", "input": "2 2\n1 1", "expected": "0 1", "hidden": False, "category": "example"}]
        + [{"id": f"h{i}", "input": f"2 {i}\n0 {i}", "expected": "0 1", "hidden": True, "category": "edge case"}
           for i in range(1, 7)],
    }
    question.update(changes)
    return question


@pytest.fixture
def aws(monkeypatch):
    for name, value in {
        "AWS_DEFAULT_REGION": "us-east-1", "AWS_REGION": "us-east-1",
        "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test",
        "TEAM_TABLE": "team", "MODEL_ID": "anthropic.test-model",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("WS_ENDPOINT", "CONNECTIONS_TABLE", "QUESTION_MACHINE_ARN", "SEED_MACHINE_ARN",
                 "END_FUNCTION_ARN", "SCHEDULER_ROLE_ARN", "SCORING_MACHINE_ARN", "RUN_QUEUE_URL", "REPORTS_BUCKET"):
        monkeypatch.delenv(name, raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="team", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                  {"AttributeName": "SK", "AttributeType": "S"}],
        )
        yield boto3.resource("dynamodb").Table("team")


def add_bank_question(topic="Strings", difficulty="easy", **changes):
    from common import bank
    question = {**good_question(**changes), "topic": topic, "difficulty": difficulty}
    runtimes = {"tests": [{"id": t["id"], "status": "PASS", "runtimeMs": 20, "memoryKb": 9000}
                          for t in question["tests"]]}
    return bank.store_question(question, runtimes, "seed", "anthropic.test-model")


def make_session(table, session_id="s1", user_id="u1", status="ACTIVE", **fields):
    item = {"PK": f"SESSION#{session_id}", "SK": "META", "userId": user_id, "status": status,
            "topic": "Strings", "difficulty": "easy", "language": "python", "durationMinutes": 30,
            "createdAt": 1, "hintsUsed": 0, "hintLimit": catalog.HINT_LIMIT, **fields}
    table.put_item(Item=item)
    return item
