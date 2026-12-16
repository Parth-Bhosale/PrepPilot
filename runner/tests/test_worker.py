import json

import pytest

boto3 = pytest.importorskip("boto3")
moto = pytest.importorskip("moto")
from botocore.exceptions import ClientError  # noqa: E402

from runner import worker as worker_module  # noqa: E402
from runner.put_tests import check  # noqa: E402
from runner.tests.conftest import example_tests, solution  # noqa: E402
from runner.worker import GAVE_UP, Worker  # noqa: E402

TABLE = "team"
SESSION = "s1"
SECRET_TESTS = example_tests() + [
    {"id": "h9", "hidden": True, "category": "large input", "input": "2 SECRET", "expected": "SECRET-OUT"}]


class FakeStepFunctions:
    def __init__(self, error_code=None):
        self.calls, self.error_code = [], error_code

    def _call(self, name, **kw):
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code, "Message": "gone"}}, name)
        self.calls.append((name, kw))

    def send_task_success(self, **kw):
        self._call("success", **kw)

    def send_task_failure(self, **kw):
        self._call("failure", **kw)


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.setattr(worker_module, "RUN_WAIT_SECONDS", 0)
    monkeypatch.setattr(worker_module, "VALIDATION_WAIT_SECONDS", 0)
    monkeypatch.setattr(worker_module, "RETRY_AFTER_SECONDS", 0)
    with moto.mock_aws():
        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                  {"AttributeName": "SK", "AttributeType": "S"}],
        )
        sqs = boto3.client("sqs")
        runs = sqs.create_queue(QueueName="runs")["QueueUrl"]
        checks = sqs.create_queue(QueueName="validation")["QueueUrl"]
        yield {"table": table, "sqs": sqs, "runs": runs, "checks": checks, "dynamodb": dynamodb}


def make_worker(aws, sandbox, sfn=None):
    return Worker(aws["runs"], aws["checks"], TABLE, sandbox=sandbox,
                  sqs=aws["sqs"], sfn=sfn or FakeStepFunctions(), dynamodb=aws["dynamodb"])


def queue_run(aws, run_id="r1", code=None, question="q1", status="QUEUED", language="python"):
    aws["table"].put_item(Item={"PK": f"SESSION#{SESSION}", "SK": f"RUN#{run_id}", "runId": run_id,
                                "status": status, "source": "candidate", "createdAt": 1})
    body = {"runId": run_id, "sessionId": SESSION, "questionId": question, "language": language,
            "code": solution(language) if code is None else code, "testSet": "all", "source": "candidate"}
    aws["sqs"].send_message(QueueUrl=aws["runs"], MessageBody=json.dumps(body))


def put_tests(aws, tests=None, question="q1"):
    aws["table"].put_item(Item={"PK": f"QUESTION#{question}", "SK": "TESTS", "tests": tests or SECRET_TESTS})


def run_item(aws, run_id="r1"):
    return aws["table"].get_item(Key={"PK": f"SESSION#{SESSION}", "SK": f"RUN#{run_id}"})["Item"]


def waiting(aws, queue="runs"):
    attrs = aws["sqs"].get_queue_attributes(
        QueueUrl=aws[queue], AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])
    return sum(int(v) for v in attrs["Attributes"].values())


def test_run_completes_and_hidden_tests_keep_no_data(aws, sandbox):
    put_tests(aws)
    queue_run(aws)
    assert make_worker(aws, sandbox).poll_once() is True
    item = run_item(aws)
    assert item["status"] == "COMPLETE"
    assert [t["status"] for t in item["tests"]][:4] == ["PASS"] * 4
    assert item["startedAt"] <= item["finishedAt"]
    assert "SECRET" not in repr(item)
    assert waiting(aws) == 0


def test_run_that_is_not_waiting_is_dropped(aws, sandbox):
    put_tests(aws)
    queue_run(aws, status="COMPLETE")
    make_worker(aws, sandbox).poll_once()
    assert run_item(aws)["status"] == "COMPLETE"
    assert "tests" not in run_item(aws)
    assert waiting(aws) == 0


def test_question_without_tests_fails_the_run(aws, sandbox):
    queue_run(aws, question="unknown")
    make_worker(aws, sandbox).poll_once()
    item = run_item(aws)
    assert item["status"] == "FAILED" and "no tests" in item["error"]


def test_build_error_fails_the_run(aws, sandbox):
    put_tests(aws)
    queue_run(aws, code="print(1 +")
    make_worker(aws, sandbox).poll_once()
    item = run_item(aws)
    assert item["status"] == "FAILED" and "SyntaxError" in item["compileError"]


def test_crashes_retry_then_give_up(aws, sandbox, monkeypatch):
    put_tests(aws)
    queue_run(aws)
    monkeypatch.setattr(worker_module, "run_job", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk")))
    w = make_worker(aws, sandbox)
    w.poll_once()
    assert run_item(aws)["status"] == "RUNNING"  # attempt 1 failed; message comes back
    w.poll_once()
    assert waiting(aws) == 1
    w.poll_once()  # attempt 3: give up cleanly
    item = run_item(aws)
    assert item["status"] == "FAILED" and item["error"] == GAVE_UP
    assert waiting(aws) == 0


def test_runs_go_before_validation(aws, sandbox):
    put_tests(aws)
    aws["sqs"].send_message(QueueUrl=aws["checks"], MessageBody=json.dumps(
        {"kind": "validate", "taskToken": "t", "language": "python", "code": "print(1)", "tests": example_tests()}))
    queue_run(aws)
    w = make_worker(aws, sandbox)
    w.poll_once()
    assert run_item(aws)["status"] == "COMPLETE"
    assert waiting(aws, "checks") == 1
    w.poll_once()
    assert waiting(aws, "checks") == 0


@pytest.mark.parametrize("code,expected", [
    (None, ("success", None)),
    ("print('0 0')", ("failure", "ReferenceFailed")),
    ("print(1 +", ("failure", "BuildFailed")),
])
def test_validation_replies_to_step_functions(aws, sandbox, code, expected):
    sfn = FakeStepFunctions()
    aws["sqs"].send_message(QueueUrl=aws["checks"], MessageBody=json.dumps(
        {"kind": "validate", "taskToken": "token-1", "language": "python",
         "code": solution("python") if code is None else code, "tests": example_tests()}))
    make_worker(aws, sandbox, sfn).poll_once()
    (name, kw), = sfn.calls
    assert kw["taskToken"] == "token-1"
    assert (name, kw.get("error")) == expected
    if name == "success":
        output = json.loads(kw["output"])
        assert output["passed"] is True and len(output["tests"]) == 4


def test_validation_with_fill_returns_the_reference_answers(aws, sandbox):
    sfn = FakeStepFunctions()
    tests = example_tests()
    hidden = next(t for t in tests if t.get("hidden") is not False)
    hidden["expected"] = "wrong"
    aws["sqs"].send_message(QueueUrl=aws["checks"], MessageBody=json.dumps(
        {"kind": "validate", "taskToken": "token-2", "language": "python", "fill": True,
         "code": solution("python"), "tests": tests}))
    make_worker(aws, sandbox, sfn).poll_once()
    (name, kw), = sfn.calls
    assert name == "success"
    filled = [t for t in json.loads(kw["output"])["tests"] if "output" in t]
    assert [t["id"] for t in filled] == [hidden["id"]] and filled[0]["output"].strip() != "wrong"


def test_expired_task_token_is_dropped(aws, sandbox):
    aws["sqs"].send_message(QueueUrl=aws["checks"], MessageBody=json.dumps(
        {"kind": "validate", "taskToken": "old", "language": "python", "code": "print(1)", "tests": example_tests()}))
    make_worker(aws, sandbox, FakeStepFunctions("TaskTimedOut")).poll_once()
    assert waiting(aws, "checks") == 0


@pytest.mark.parametrize("body", ["not json", "[]", json.dumps({"runId": "r1"})])
def test_malformed_messages_are_dropped(aws, sandbox, body):
    aws["sqs"].send_message(QueueUrl=aws["runs"], MessageBody=body)
    assert make_worker(aws, sandbox).poll_once() is True
    assert waiting(aws) == 0


def test_job_done_log_names_the_queue(aws, sandbox, capsys):
    put_tests(aws)
    queue_run(aws)
    make_worker(aws, sandbox).poll_once()
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    done = [line for line in lines if line["message"] == "job done"]
    assert len(done) == 1 and done[0]["queue"] == "run" and isinstance(done[0]["ms"], int)
    assert "SECRET" not in repr(lines)


def test_put_tests_checks_the_shape():
    assert check(example_tests()) is None
    assert check([]) is not None
    assert "category" in check([{"id": "h", "hidden": True, "input": "", "expected": ""}])
    assert "twice" in check([{"id": "a", "hidden": False, "input": "", "expected": ""}] * 2)
