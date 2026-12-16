import json

import boto3
import pytest

import sessions_api
from common import bank, db, sessions
from conftest import add_bank_question, make_session
from test_pipeline import _machine


@pytest.fixture
def pushed(monkeypatch):
    messages = []
    monkeypatch.setattr(sessions, "push_to_session", lambda sid, message: messages.append(message))
    return messages


def call(method, resource, user="u1", body=None, session_id=None, origin="http://localhost:5173"):
    event = {"httpMethod": method, "resource": resource, "headers": {"origin": origin},
             "requestContext": {"authorizer": {"claims": {"sub": user}}},
             "pathParameters": {"id": session_id} if session_id else None,
             "body": json.dumps(body) if body is not None else None}
    response = sessions_api.handler(event, None)
    return response["statusCode"], json.loads(response["body"]), response["headers"]


SETUP = {"topic": "Strings", "difficulty": "easy", "language": "java", "durationMinutes": 45}


def test_create_with_a_bank_question_starts_at_once(aws, monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:5173,https://d1.cloudfront.net")
    question_id = add_bank_question()
    status, body, headers = call("POST", "/sessions", body=SETUP)
    assert status == 201 and body["status"] == "ACTIVE"
    assert headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
    meta = db.get(f"SESSION#{body['sessionId']}", "META")
    assert meta["questionId"] == question_id and meta["language"] == "java" and meta["hintLimit"] == 3
    assert meta["endsAt"] - meta["startedAt"] == 45 * 60 * 1000
    assert "public class Main" in db.get(f"SESSION#{body['sessionId']}", "QUESTION")["starterCode"]["java"]
    assert bank.pick_unseen("u1", "Strings", "easy") == (None, 0)


def test_unknown_origins_get_no_cors_header(aws, monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:5173")
    add_bank_question()
    _, _, headers = call("POST", "/sessions", body=SETUP, origin="https://evil.example")
    assert "Access-Control-Allow-Origin" not in headers


@pytest.mark.parametrize("change", [{"topic": "Cooking"}, {"difficulty": "extreme"}, {"language": "go"},
                                    {"durationMinutes": 7}])
def test_create_rejects_bad_setups(aws, change):
    status, body, _ = call("POST", "/sessions", body={**SETUP, **change})
    assert status == 400 and body["message"]


def test_empty_pair_generates_and_refills(aws, monkeypatch):
    monkeypatch.setenv("QUESTION_MACHINE_ARN", _machine("question"))
    monkeypatch.setenv("SEED_MACHINE_ARN", _machine("seed"))
    status, body, _ = call("POST", "/sessions", body=SETUP)
    assert status == 201 and body["status"] == "GENERATING"
    states = boto3.client("stepfunctions")
    runs = states.list_executions(stateMachineArn=bank.os.environ["QUESTION_MACHINE_ARN"])["executions"]
    started = json.loads(states.describe_execution(executionArn=runs[0]["executionArn"])["input"])
    assert started == {"topic": "Strings", "difficulty": "easy", "source": "fallback", "sessionId": body["sessionId"]}
    assert len(states.list_executions(stateMachineArn=bank.os.environ["SEED_MACHINE_ARN"])["executions"]) == 1
    assert "endsAt" not in db.get(f"SESSION#{body['sessionId']}", "META")  # the clock waits for the question


def test_empty_pair_without_a_pipeline_is_503(aws):
    status, body, _ = call("POST", "/sessions", body=SETUP)
    assert status == 503 and "Try another" in body["message"]


def test_end_is_idempotent_and_starts_scoring_once(aws, monkeypatch, pushed):
    monkeypatch.setenv("SCORING_MACHINE_ARN", _machine("scoring"))
    make_session(aws, questionId="q1")
    assert call("POST", "/sessions/{id}/end", session_id="s1")[:2] == (200, {"status": "ENDED"})
    assert call("POST", "/sessions/{id}/end", session_id="s1")[:2] == (200, {"status": "ENDED"})
    meta = db.get("SESSION#s1", "META")
    assert meta["status"] == "ENDED" and meta["endReason"] == "finished"
    assert pushed == [{"type": "session_ended", "reason": "finished"}]
    runs = boto3.client("stepfunctions").list_executions(stateMachineArn=bank.os.environ["SCORING_MACHINE_ARN"])
    assert len(runs["executions"]) == 1
    assert call("GET", "/sessions/{id}/report", session_id="s1")[:2] == (200, {"status": "SCORING"})


def test_other_users_cannot_end_or_read_a_session(aws, pushed):
    make_session(aws, questionId="q1")
    assert call("POST", "/sessions/{id}/end", user="u2", session_id="s1")[0] == 404
    assert call("GET", "/sessions/{id}/report", user="u2", session_id="s1")[0] == 404
    assert db.get("SESSION#s1", "META")["status"] == "ACTIVE"


def test_scheduled_end_uses_time_up(aws, pushed):
    make_session(aws, questionId="q1")
    assert sessions_api.handler({"sessionId": "s1", "reason": "time_up"}, None) == {"ended": True}
    assert sessions_api.handler({"sessionId": "s1", "reason": "time_up"}, None) == {"ended": False}
    assert db.get("SESSION#s1", "META")["endReason"] == "time_up"
    assert db.get("SESSION#s1", "REPORT")["status"] == "SCORING"


def test_report_states(aws, pushed):
    make_session(aws, status="ENDED")
    assert call("GET", "/sessions/{id}/report", session_id="s1")[0] == 404  # ended without a question
    make_session(aws, session_id="s2", questionId="q1")
    assert call("GET", "/sessions/{id}/report", session_id="s2")[0] == 409
    aws.put_item(Item={"PK": "SESSION#s2", "SK": "REPORT", "status": "FAILED"})
    assert call("GET", "/sessions/{id}/report", session_id="s2")[0] == 500


def test_ready_report_comes_from_s3(aws, monkeypatch):
    monkeypatch.setenv("REPORTS_BUCKET", "reports")
    boto3.client("s3").create_bucket(Bucket="reports")
    boto3.client("s3").put_object(Bucket="reports", Key="reports/s1.json", Body=b'{"status": "READY", "overall": 80}')
    make_session(aws, status="ENDED", questionId="q1")
    aws.put_item(Item={"PK": "SESSION#s1", "SK": "REPORT", "status": "READY", "reportKey": "reports/s1.json"})
    assert call("GET", "/sessions/{id}/report", session_id="s1")[:2] == (200, {"status": "READY", "overall": 80})


def test_missing_token_and_unknown_routes(aws):
    event = {"httpMethod": "GET", "resource": "/sessions", "requestContext": {}}
    assert sessions_api.handler(event, None)["statusCode"] == 401
    assert call("DELETE", "/sessions")[0] == 404


def test_the_report_status_is_saved_before_session_ended_is_pushed(aws, monkeypatch):
    seen = []
    monkeypatch.setattr(sessions, "push_to_session",
                        lambda sid, message: seen.append((message["type"], db.get("SESSION#s1", "REPORT"))))
    make_session(aws, questionId="q1")
    call("POST", "/sessions/{id}/end", session_id="s1")
    (kind, report), = seen
    assert kind == "session_ended" and report["status"] == "SCORING"


def test_a_session_without_a_question_gets_no_report(aws, pushed):
    make_session(aws, status="GENERATING")
    call("POST", "/sessions/{id}/end", session_id="s1")
    assert db.get("SESSION#s1", "REPORT") is None
