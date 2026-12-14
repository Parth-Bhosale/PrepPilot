import json
import sys
import time
from pathlib import Path

import boto3
import jwt
import pytest
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.asymmetric import rsa
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
import authorizer, connections, messages, run_stream  # noqa: E402
from realtime import push, store  # noqa: E402

ISSUER = "https://issuer.test/pool"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeGateway:
    def __init__(self):
        self.sent, self.gone = [], set()

    def post_to_connection(self, ConnectionId, Data):
        if ConnectionId in self.gone:
            raise ClientError({"Error": {"Code": "GoneException"}}, "PostToConnection")
        self.sent.append((ConnectionId, json.loads(Data)))


@pytest.fixture
def aws(monkeypatch):
    for name, value in {
        "AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test",
        "TEAM_TABLE": "team", "CONNECTIONS_TABLE": "conns", "WS_ENDPOINT": "https://ws.test",
        "COGNITO_ISSUER": ISSUER, "COGNITO_CLIENT_ID": "client",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AGENT_FUNCTION", raising=False)
    with mock_aws():
        db = boto3.client("dynamodb")
        for table, pk, sk in (("team", "PK", "SK"), ("conns", "sessionId", "connectionId")):
            db.create_table(
                TableName=table, BillingMode="PAY_PER_REQUEST",
                KeySchema=[{"AttributeName": pk, "KeyType": "HASH"}, {"AttributeName": sk, "KeyType": "RANGE"}],
                AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in (pk, sk)],
            )
        monkeypatch.setenv("RUN_QUEUE_URL", boto3.client("sqs").create_queue(QueueName="runs")["QueueUrl"])
        team = boto3.resource("dynamodb").Table("team")
        team.put_item(Item={
            "PK": "SESSION#s1", "SK": "META", "userId": "u1", "status": "ACTIVE", "language": "python",
            "questionId": "q1", "endsAt": store.now_ms() + 60_000, "hintLimit": 3,
        })
        team.put_item(Item={
            "PK": "SESSION#s1", "SK": "QUESTION", "questionId": "q1", "title": "Two sum",
            "referenceSolution": "SECRET", "hiddenTests": [{"input": "SECRET"}],
        })
        gateway = FakeGateway()
        monkeypatch.setattr(push, "_client", lambda: gateway)
        yield team, gateway


def send(gateway, **body):
    before = len(gateway.sent)
    messages.handler({
        "requestContext": {"connectionId": "c1", "authorizer": {"userId": "u1", "sessionId": "s1"}},
        "body": json.dumps(body),
    }, None)
    return gateway.sent[-1][1] if len(gateway.sent) > before else None


def code(text="print(1)", at=1000):
    return {"language": "python", "code": text, "clientTime": at}


# --- authorizer ---

def connect_event(monkeypatch, session="s1", key=KEY, protocol="interview.v1", **claims):
    class Keys:
        def get_signing_key_from_jwt(self, _):
            return type("K", (), {"key": KEY.public_key()})
    monkeypatch.setattr(authorizer, "_keys", lambda: Keys())
    token = jwt.encode({"sub": "u1", "aud": "client", "iss": ISSUER, "token_use": "id",
                        "exp": time.time() + 60, **claims}, key, algorithm="RS256")
    return {"methodArn": "arn:x", "headers": {"Sec-WebSocket-Protocol": f"{protocol}, {token}"},
            "queryStringParameters": {"sessionId": session}}


def effect(result):
    return result["policyDocument"]["Statement"][0]["Effect"]


def test_owner_is_allowed(aws, monkeypatch):
    result = authorizer.handler(connect_event(monkeypatch), None)
    assert effect(result) == "Allow"
    assert result["context"] == {"userId": "u1", "sessionId": "s1"}


@pytest.mark.parametrize("change", [{"session": "nope"}, {"sub": "someone-else"}])
def test_other_peoples_sessions_are_denied(aws, monkeypatch, change):
    assert effect(authorizer.handler(connect_event(monkeypatch, **change), None)) == "Deny"


@pytest.mark.parametrize("change", [
    {"exp": 1}, {"aud": "other-app"}, {"iss": "https://evil.test"}, {"token_use": "access"},
    {"protocol": "other"}, {"key": rsa.generate_private_key(public_exponent=65537, key_size=2048)},
])
def test_bad_tokens_are_unauthorized(aws, monkeypatch, change):
    with pytest.raises(Exception, match="^Unauthorized$"):
        authorizer.handler(connect_event(monkeypatch, **change), None)


# --- connections ---

def test_connect_and_disconnect(aws):
    event = {"requestContext": {"connectionId": "c1", "authorizer": {"userId": "u1", "sessionId": "s1"}}}
    assert connections.connect(event, None)["headers"]["Sec-WebSocket-Protocol"] == "interview.v1"
    assert store.connection_ids("s1") == ["c1"]
    connections.disconnect(event, None)
    assert store.connection_ids("s1") == []


# --- messages ---

def test_ping(aws):
    assert send(aws[1], action="ping") == {"type": "pong"}


def test_old_snapshot_does_not_replace_newer(aws):
    send(aws[1], action="code_snapshot", **code("new", 2000))
    send(aws[1], action="code_snapshot", **code("old", 1000))
    assert store.get_item("s1", "CODE")["code"] == "new"
    assert [s["code"] for s in store.list_items("s1", "SNAPSHOT#")] == ["old", "new"]


def test_run_is_queued(aws):
    reply = send(aws[1], action="run", **code())
    assert reply["type"] == "run_queued"
    import os
    queued = boto3.client("sqs").receive_message(QueueUrl=os.environ["RUN_QUEUE_URL"])["Messages"][0]
    body = json.loads(queued["Body"])
    assert body["runId"] == reply["runId"] and body["questionId"] == "q1" and body["testSet"] == "all"
    assert send(aws[1], action="sync")["pendingRunId"] == reply["runId"]


def test_chat_saves_code_then_invokes_agent(aws, monkeypatch):
    monkeypatch.setenv("AGENT_FUNCTION", "agent")
    calls, real = [], boto3.client

    class Lambda:
        def invoke(self, **kwargs):
            calls.append((kwargs, store.get_item("s1", "CODE")["code"]))
    monkeypatch.setattr(messages.boto3, "client", lambda n, **k: Lambda() if n == "lambda" else real(n, **k))
    assert send(aws[1], action="chat", text=" hi ", **code("latest")) is None
    kwargs, code_seen = calls[0]
    assert kwargs["InvocationType"] == "Event" and code_seen == "latest"
    assert store.list_items("s1", "CHAT#")[0]["text"] == "hi"


@pytest.mark.parametrize("body,expected", [
    ({"action": "run", **code(), "language": "ruby"}, "BAD_LANGUAGE"),
    ({"action": "run", **code("é" * 12_001)}, "CODE_TOO_LARGE"),
    ({"action": "run", **code(at=True)}, "BAD_MESSAGE"),
    ({"action": "chat", "text": "hello"}, "AGENT_UNAVAILABLE"),
    ({"action": "chat", "text": "  "}, "BAD_MESSAGE"),
    ({"action": ["run"]}, "UNKNOWN_ACTION"),
    ({}, "UNKNOWN_ACTION"),
])
def test_bad_messages(aws, body, expected):
    assert send(aws[1], **body)["code"] == expected


def test_expired_session_is_rejected(aws):
    aws[0].update_item(Key={"PK": "SESSION#s1", "SK": "META"}, UpdateExpression="SET endsAt = :t",
                       ExpressionAttributeValues={":t": 1})
    assert send(aws[1], action="run", **code())["code"] == "SESSION_NOT_ACTIVE"


def test_sync_never_contains_secrets(aws):
    state = send(aws[1], action="sync")
    assert state["question"] == {"questionId": "q1", "title": "Two sum"}
    assert "SECRET" not in json.dumps(state)


# --- run results ---

def test_finished_run_is_pushed_once_without_hidden_details(aws):
    from boto3.dynamodb.types import TypeSerializer
    ser = TypeSerializer()
    image = lambda d: {k: ser.serialize(v) for k, v in d.items()}
    run = {"PK": "SESSION#s1", "SK": "RUN#r1", "runId": "r1", "status": "COMPLETE", "tests": [
        {"id": "1", "hidden": False, "status": "PASS", "input": "1 2", "runtimeMs": 12},
        {"id": "2", "hidden": True, "status": "FAIL", "category": "empty input", "input": "SECRET", "stderr": "SECRET"},
        {"id": "3", "status": "FAIL", "expected": "SECRET"},
    ]}
    store.add_connection("s1", "c1", "u1")
    store.add_connection("s1", "dead", "u1")
    gateway = aws[1]
    gateway.gone.add("dead")
    done, queued = image(run), image({**run, "status": "QUEUED"})
    run_stream.handler({"Records": [
        {"dynamodb": {"NewImage": queued}},
        {"dynamodb": {"NewImage": done, "OldImage": queued}},
        {"dynamodb": {"NewImage": done, "OldImage": done}},
        {"dynamodb": {"OldImage": done}},
    ]}, None)
    assert len(gateway.sent) == 1
    message = gateway.sent[0][1]
    assert message["tests"][0]["input"] == "1 2"
    assert message["tests"][1] == {"id": "2", "hidden": True, "status": "FAIL", "category": "empty input"}
    assert "SECRET" not in json.dumps(message)
    assert store.connection_ids("s1") == ["c1"]
