import json

import boto3
import pytest

import scoring
from common import db, llm
from conftest import add_bank_question, make_session

GRADE = {"codeQuality": {"score": 80, "reason": "clear"}, "communication": {"score": 60, "reason": "brief"},
         "summary": "Solid.", "strengths": ["Clear names", ""], "improvements": ["Explain complexity"]}


def run(tests, status="COMPLETE"):
    return {"status": status, "tests": tests}


def test_correctness_counts_every_test():
    tests = [{"id": "v1", "status": "PASS"}, {"id": "h1", "status": "FAIL"}, {"id": "h2", "status": "PASS"},
             {"id": "h3", "status": "TIMEOUT"}]
    assert scoring.correctness(run(tests)) == 50
    assert scoring.correctness(run([], "FAILED")) == 0
    assert scoring.correctness(None) == 0


def test_efficiency_compares_with_the_reference():
    reference = {"a": 100, "b": 100, "c": 100}
    fast = [{"id": "a", "status": "PASS", "runtimeMs": 120}]
    assert scoring.efficiency(run(fast), reference, "python") == 100
    slow = [{"id": "a", "status": "PASS", "runtimeMs": 1500}]
    assert scoring.efficiency(run(slow), reference, "python") == 0
    middle = scoring.efficiency(run([{"id": "a", "status": "PASS", "runtimeMs": 400}]), reference, "python")
    assert 0 < middle < 100
    timed_out = fast + [{"id": "b", "status": "TIMEOUT", "runtimeMs": 2000}, {"id": "c", "status": "FAIL"}]
    assert scoring.efficiency(run(timed_out), reference, "python") == 50
    assert scoring.efficiency(run([{"id": "a", "status": "PASS", "runtimeMs": 400}]), reference, "java") == 100


def test_hint_usage_weighs_levels():
    assert scoring.hint_usage({"hintsUsed": 0}, []) == 100
    assert scoring.hint_usage({"hintsUsed": 2}, []) == 50
    assert scoring.hint_usage({"hintsUsed": 2}, [{"level": "nudge"}, {"level": "approach"}]) == 50
    assert scoring.hint_usage({}, [{"level": "approach"}] * 3) == 0


@pytest.fixture
def scored_session(aws, monkeypatch):
    monkeypatch.setenv("REPORTS_BUCKET", "reports")
    boto3.client("s3").create_bucket(Bucket="reports")
    question_id = add_bank_question()
    meta = make_session(aws, questionId=question_id, startedAt=1000, endedAt=9000, status="ENDED", hintsUsed=1)
    pk = "SESSION#s1"
    aws.put_item(Item={"PK": pk, "SK": "QUESTION", "questionId": question_id, "title": "Pair", "statement": "S"})
    aws.put_item(Item={"PK": pk, "SK": "CODE", "language": "python", "code": "print(1)", "clientTime": 5000})
    aws.put_item(Item={"PK": pk, "SK": "SNAPSHOT#0000000002000", "code": "pass", "clientTime": 2000})
    aws.put_item(Item={"PK": pk, "SK": "SNAPSHOT#0000000005000", "code": "print(1)", "clientTime": 5000})
    aws.put_item(Item={"PK": pk, "SK": "CHAT#0000000003000#m1", "messageId": "m1", "role": "candidate",
                       "text": "I will use a hash map", "createdAt": 3000})
    aws.put_item(Item={"PK": pk, "SK": "HINT#0000000004000#x", "level": "nudge", "createdAt": 4000})
    return meta


def test_score_writes_the_report(scored_session, aws, monkeypatch):
    prompts = []

    def fake_ask(system, prompt, schema, **_):
        prompts.append(prompt)
        return GRADE

    monkeypatch.setattr(llm, "ask_json", fake_ask)
    tests = [{"id": "v1", "hidden": False, "status": "PASS", "runtimeMs": 20},
             {"id": "h1", "hidden": True, "status": "FAIL", "category": "edge case", "runtimeMs": 20}]
    aws.put_item(Item={"PK": "SESSION#s1", "SK": "RUN#0000000006000-aaaaaaaa", "runId": "0000000006000-aaaaaaaa",
                       "status": "COMPLETE", "testSet": "all", "source": "final", "tests": tests})
    assert scoring.score({"sessionId": "s1", "runId": "0000000006000-aaaaaaaa"}, None) == {"overall": 69}

    report = json.loads(boto3.client("s3").get_object(Bucket="reports", Key="reports/s1.json")["Body"].read())
    assert report["scores"] == {"correctness": 50, "efficiency": 100, "hintUsage": 85,
                                "codeQuality": 80, "communication": 60}
    assert report["strengths"] == ["Clear names"] and report["startedAt"] == 1000
    assert report["snapshots"] == [{"at": 2000, "code": "pass"}, {"at": 5000, "code": "print(1)"}]
    assert report["chat"][0]["text"] == "I will use a hash map"
    assert report["question"]["title"] == "Pair" and "referenceSolution" not in report["question"]
    item = db.get("SESSION#s1", "REPORT")
    assert item["status"] == "READY" and item["reportKey"] == "reports/s1.json"
    assert db.query("USER#u1", "SCORE#")[0]["overall"] == 69
    code = boto3.client("s3").get_object(Bucket="reports", Key="code/s1/final.py")["Body"].read()
    assert code == b"print(1)"
    assert "edge case" in prompts[0] and "I will use a hash map" in prompts[0]
    assert "0 1" not in prompts[0].split("## Test results")[1]  # no hidden test data reaches the model


def test_score_without_any_run_gives_zero_correctness(scored_session, monkeypatch):
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: GRADE)
    scoring.score({"sessionId": "s1", "runId": None}, None)
    assert db.get("SESSION#s1", "REPORT")["scores"]["correctness"] == 0


def test_final_run_is_queued_with_all_tests(scored_session, aws, monkeypatch):
    queue = boto3.client("sqs").create_queue(QueueName="runs")["QueueUrl"]
    monkeypatch.setenv("RUN_QUEUE_URL", queue)
    result = scoring.start_final_run({"sessionId": "s1"}, None)
    item = db.get("SESSION#s1", f"RUN#{result['runId']}")
    assert item["source"] == "final" and item["testSet"] == "all" and item["status"] == "QUEUED"
    body = json.loads(boto3.client("sqs").receive_message(QueueUrl=queue)["Messages"][0]["Body"])
    assert body["questionId"] == scored_session["questionId"] and body["code"] == "print(1)"
    assert scoring.check_run(result, None) == {"done": False}
    aws.update_item(Key={"PK": "SESSION#s1", "SK": f"RUN#{result['runId']}"},
                    UpdateExpression="SET #s = :c", ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues={":c": "COMPLETE"})
    assert scoring.check_run(result, None) == {"done": True}


def test_no_code_means_no_final_run(aws, monkeypatch):
    monkeypatch.setenv("RUN_QUEUE_URL", "https://sqs.test/q")
    make_session(aws, questionId="q1")
    assert scoring.start_final_run({"sessionId": "s1"}, None) == {"sessionId": "s1", "runId": None}


def test_mark_failed(aws):
    scoring.mark_failed({"sessionId": "s1"}, None)
    assert db.get("SESSION#s1", "REPORT")["status"] == "FAILED"
