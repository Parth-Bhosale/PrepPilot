import json
import os
import threading
import time

import boto3

from common import store
from conftest import CODE
from tools import Toolbox

TESTS = [
    {"id": "v1", "hidden": False, "status": "PASS", "input": "1", "expected": "1", "actual": "1"},
    {"id": "h1", "hidden": True, "status": "TIMEOUT", "category": "large input", "input": "SECRET", "stderr": "SECRET"},
    {"id": "h2", "status": "FAIL", "expected": "SECRET", "category": "duplicates"},  # not marked: treated as hidden
    {"id": "v2", "hidden": False, "status": "FAIL", "input": "2", "expected": "2", "actual": "3"},
]


def add_run(table, run_id="1", **fields):
    table.put_item(Item={"PK": "SESSION#s1", "SK": f"RUN#{run_id}", "runId": run_id, "status": "COMPLETE",
                         "testSet": "all", "code": CODE, "tests": TESTS, **fields})


def toolbox(remaining=50):
    return Toolbox("s1", store.get_item("s1", "META"), store, lambda: remaining)


def call(box, name, **arguments):
    text, is_error = box.call(name, arguments)
    assert not is_error
    return json.loads(text)


def test_failed_test_shows_visible_details_first(table):
    add_run(table)
    result = call(toolbox(), "get_failed_test")
    assert result["id"] == "v2" and result["input"] == "2" and result["actual"] == "3"


def test_hidden_tests_give_only_status_and_category(table):
    add_run(table)
    box = toolbox()
    assert call(box, "get_failed_test", test_id="h1") == {
        "hidden": True, "id": "h1", "status": "TIMEOUT", "category": "large input"}
    everything = [call(box, "get_failed_test", test_id=t) for t in ("h1", "h2")] + [call(box, "run_tests")]
    assert "SECRET" not in json.dumps(everything)


def test_old_results_are_marked(table):
    add_run(table, code="something older")
    assert "changed" in call(toolbox(), "get_failed_test")["note"]


def test_run_tests_reuses_a_run_of_the_same_code(table):
    add_run(table)
    result = call(toolbox(), "run_tests")
    assert (result["passed"], result["total"]) == (1, 4)
    assert "Messages" not in boto3.client("sqs").receive_message(QueueUrl=os.environ["RUN_QUEUE_URL"])


def test_run_tests_queues_and_waits(table):
    add_run(table, code="something older")

    def worker():
        time.sleep(0.7)
        run = store.list_items("s1", "RUN#")[-1]
        add_run(table, run["runId"], source=run["source"], tests=TESTS[:1])
    thread = threading.Thread(target=worker)
    thread.start()
    result = call(toolbox(), "run_tests")
    thread.join()
    assert result == {"status": "ran", "passed": 1, "total": 1, "failed": []}
    body = json.loads(boto3.client("sqs").receive_message(QueueUrl=os.environ["RUN_QUEUE_URL"])["Messages"][0]["Body"])
    assert set(body) == {"runId", "sessionId", "questionId", "language", "code", "testSet", "source"}  # the contract
    assert body["source"] == "agent" and body["code"] == CODE


def test_run_tests_gives_up_in_time(table):
    assert call(toolbox(remaining=25), "run_tests")["status"] == "still running"


def test_failed_queueing_leaves_no_waiting_run(table, monkeypatch):
    monkeypatch.setenv("RUN_QUEUE_URL", "https://sqs.us-east-1.amazonaws.com/1/nope")
    _, is_error = toolbox().call("run_tests", {})
    assert is_error and store.list_items("s1", "RUN#") == []


def test_compile_error_is_reported(table):
    add_run(table, status="FAILED", compileError="line 3: oops", tests=[])
    assert call(toolbox(), "run_tests") == {"status": "did not compile", "compileError": "line 3: oops"}


def test_unknown_tool_is_an_error(table):
    assert toolbox().call("get_solution", {})[1]


def test_one_hint_per_message_and_none_after_the_cap(table):
    box = toolbox()
    assert call(box, "give_hint")["level"] == "nudge"
    assert call(box, "give_hint")["level"] == "nudge"
    box.meta["hintsUsed"] = 3
    box.hint = None
    assert call(box, "give_hint")["granted"] is False
    assert call(box, "get_hint_budget") == {"used": 3, "limit": 3, "left": 0, "nextLevel": None}
