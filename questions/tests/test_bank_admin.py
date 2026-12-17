import json
import sys
from pathlib import Path

import boto3

from common import bank, db
from conftest import add_bank_question, good_question
from test_pipeline import _machine

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import bank_admin  # noqa: E402


def _broken_tests():
    tests = good_question()["tests"]
    tests[-1] = {**tests[-1], "input": "100000 5\n1 2 3"}  # announces 100000 values, lists 3
    return tests


def test_counts_and_audit_find_the_thin_pairs_and_the_broken_question(aws):
    add_bank_question("Strings", "easy")
    broken = add_bank_question("Arrays and hashing", "hard", title="Triple Balance", tests=_broken_tests())
    lines = []
    table = bank_admin.counts(lines.append)
    assert table[("Strings", "easy")] == 1 and table[("Graphs", "medium")] == 0
    assert "2 questions; 18 of 18 pairs have fewer than 2." in lines[-1]
    bad = bank_admin.audit(lambda *_: None)
    assert [b["questionId"] for b in bad] == [broken]
    assert "incomplete" in bad[0]["problems"][0]


def test_retire_keeps_the_question_for_old_sessions_and_starts_a_replacement(aws, monkeypatch):
    monkeypatch.setenv("QUESTION_MACHINE_ARN", _machine("question"))
    question_id = add_bank_question("Arrays and hashing", "hard", title="Triple Balance", tests=_broken_tests())
    (topic, difficulty, meta), = bank_admin.find("triple balance")
    bank_admin.retire(meta["questionId"], topic, difficulty, "h9 and h10 are incomplete", out=lambda *_: None)
    assert bank.bank_ids("Arrays and hashing", "hard") == []
    kept = db.get(db.question_pk(question_id), "META")
    assert kept["retired"] is True and kept["retiredReason"] == "h9 and h10 are incomplete"
    assert db.get(db.question_pk(question_id), "TESTS")  # a session that has it can still be scored
    runs = boto3.client("stepfunctions").list_executions(stateMachineArn=bank_admin.os.environ["QUESTION_MACHINE_ARN"])
    (run,) = runs["executions"]
    started = boto3.client("stepfunctions").describe_execution(executionArn=run["executionArn"])
    assert json.loads(started["input"]) == {"topic": "Arrays and hashing", "difficulty": "hard", "source": "refill"}


def test_top_up_asks_the_seed_machine_for_the_missing_questions(aws, monkeypatch):
    monkeypatch.setenv("SEED_MACHINE_ARN", _machine("seed"))
    arn = bank_admin.top_up(3, out=lambda *_: None)
    started = boto3.client("stepfunctions").describe_execution(executionArn=arn)
    assert json.loads(started["input"]) == {"perPair": 3}
