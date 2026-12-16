import json

import boto3
import pytest

import pipeline
from common import bank, catalog, db, sessions
from conftest import add_bank_question, good_question, make_session


def test_store_keeps_the_solution_and_tests_private(aws):
    question_id = add_bank_question()
    meta = db.get(db.question_pk(question_id), "META")
    assert question_id.startswith("strings-easy-")
    assert meta["referenceSolution"] and meta["referenceRuntimes"]["h1"] == 20
    assert meta["starterCode"]["java"].count("class Main") == 1
    assert len(db.get(db.question_pk(question_id), "TESTS")["tests"]) == 8
    assert bank.bank_ids("Strings", "easy") == [question_id]
    public = bank.public_question(meta)
    assert "referenceSolution" not in public and "referenceRuntimes" not in public and "tests" not in public


def test_pick_skips_questions_the_user_has_seen(aws):
    first, second = add_bank_question(), add_bank_question()
    picked, left = bank.pick_unseen("u1", "Strings", "easy")
    assert picked in (first, second) and left == 1
    bank.mark_seen("u1", picked, "s1")
    again, left = bank.pick_unseen("u1", "Strings", "easy")
    assert again != picked and left == 0
    bank.mark_seen("u1", again, "s2")
    assert bank.pick_unseen("u1", "Strings", "easy") == (None, 0)
    assert bank.pick_unseen("u2", "Strings", "easy")[0] is not None  # other users still get them
    assert bank.pick_unseen("u1", "Strings", "hard") == (None, 0)


def test_plan_seed_fills_each_pair_to_the_target(aws):
    add_bank_question("Graphs", "hard")
    items = bank.plan_seed({})["items"]
    assert len(items) == len(catalog.pairs()) * catalog.SEED_PER_PAIR - 1
    assert sum(i["topic"] == "Graphs" and i["difficulty"] == "hard" for i in items) == catalog.SEED_PER_PAIR - 1
    assert len(bank.plan_seed({"perPair": 1})["items"]) == len(catalog.pairs()) - 1
    refill = bank.plan_seed({"pairs": [{"topic": "Trees", "difficulty": "easy"}], "add": 3, "source": "refill"})
    assert refill["items"] == [{"topic": "Trees", "difficulty": "easy", "source": "refill"}] * 3
    with pytest.raises(ValueError):
        bank.plan_seed({"pairs": [{"topic": "Trees", "difficulty": "impossible"}], "add": 1})


def _machine(name):
    role = boto3.client("iam").create_role(RoleName=name, AssumeRolePolicyDocument="{}")["Role"]["Arn"]
    return boto3.client("stepfunctions").create_state_machine(
        name=name, roleArn=role,
        definition=json.dumps({"StartAt": "x", "States": {"x": {"Type": "Pass", "End": True}}}))["stateMachineArn"]


def test_refill_runs_once_per_pair_until_the_lock_expires(aws, monkeypatch):
    monkeypatch.setenv("SEED_MACHINE_ARN", _machine("seed"))
    assert bank.request_refill("Trees", "easy") is True
    assert bank.request_refill("Trees", "easy") is False
    assert bank.request_refill("Trees", "hard") is True
    aws.update_item(Key={"PK": db.bank_pk("Trees", "easy"), "SK": "REFILL"},
                    UpdateExpression="SET expiresAt = :old", ExpressionAttributeValues={":old": 1})
    assert bank.request_refill("Trees", "easy") is True
    executions = boto3.client("stepfunctions").list_executions(stateMachineArn=bank.os.environ["SEED_MACHINE_ARN"])
    assert len(executions["executions"]) == 3


def test_store_state_delivers_to_a_waiting_session(aws, monkeypatch):
    pushed = []
    monkeypatch.setattr(sessions, "push_to_session", lambda sid, message: pushed.append((sid, message)))
    make_session(aws, status="GENERATING")
    state = {"topic": "Strings", "difficulty": "easy", "source": "fallback", "sessionId": "s1",
             "gen": {"question": good_question()},
             "validation": {"passed": True, "tests": [{"id": "h1", "status": "PASS", "runtimeMs": 33}]}}
    result = pipeline.store(state, None)
    assert result["delivered"] is True
    meta = db.get("SESSION#s1", "META")
    assert meta["status"] == "ACTIVE" and meta["questionId"] == result["questionId"]
    assert meta["endsAt"] - meta["startedAt"] == 30 * 60 * 1000
    question = db.get("SESSION#s1", "QUESTION")
    assert question["title"] == "Pair with target sum" and "referenceSolution" not in question
    assert db.get("USER#u1", f"SEEN#{result['questionId']}")["sessionId"] == "s1"
    assert pushed[0][1]["type"] == "question_ready" and pushed[0][1]["endsAt"] == meta["endsAt"]
    assert db.get(db.question_pk(result["questionId"]), "META")["source"] == "fallback"


def test_store_state_leaves_an_ended_session_alone(aws, monkeypatch):
    monkeypatch.setattr(sessions, "push_to_session", lambda *a: 0)
    make_session(aws, status="ENDED")
    state = {"topic": "Strings", "difficulty": "easy", "source": "fallback", "sessionId": "s1",
             "gen": {"question": good_question()}, "validation": {"tests": []}}
    result = pipeline.store(state, None)
    assert result["delivered"] is False
    assert bank.bank_ids("Strings", "easy") == [result["questionId"]]  # still kept for the next user
    assert db.get("SESSION#s1", "META")["status"] == "ENDED"


def test_failed_generation_ends_the_waiting_session(aws, monkeypatch):
    pushed = []
    monkeypatch.setattr(sessions, "push_to_session", lambda sid, message: pushed.append(message))
    make_session(aws, status="GENERATING")
    pipeline.generation_failed({"topic": "Strings", "difficulty": "easy", "sessionId": "s1",
                                "retry": {"count": 3}}, None)
    meta = db.get("SESSION#s1", "META")
    assert meta["status"] == "ENDED" and meta["endReason"] == "generation_failed"
    assert pushed == [{"type": "session_ended", "reason": "generation_failed"}]
    pipeline.generation_failed({"topic": "Strings", "difficulty": "easy", "retry": {"count": 3}}, None)


def test_state_machines_are_valid_json_with_known_substitutions():
    from pathlib import Path
    folder = Path(__file__).parents[1] / "statemachines"
    names = set()
    for path in folder.glob("*.asl.json"):
        text = path.read_text()
        json.loads(text)
        import re
        names |= set(re.findall(r"\$\{(\w+)\}", text))
    template = (Path(__file__).parents[2] / "infra" / "questions.yaml").read_text()
    for name in names:
        assert f"{name}:" in template, name


def test_store_keeps_the_reference_answers_to_hidden_tests(aws, monkeypatch):
    question = good_question()
    hidden = next(t for t in question["tests"] if t["hidden"])
    visible = next(t for t in question["tests"] if not t["hidden"])
    state = {"topic": "Strings", "difficulty": "easy", "source": "seed", "gen": {"question": question},
             "validation": {"passed": True, "tests": [
                 {"id": hidden["id"], "status": "PASS", "runtimeMs": 9, "output": "42\n"},
                 {"id": visible["id"], "status": "PASS", "runtimeMs": 8, "output": "never used"}]}}
    question_id = pipeline.store(state, None)["questionId"]
    tests = {t["id"]: t for t in db.get(db.question_pk(question_id), "TESTS")["tests"]}
    assert tests[hidden["id"]]["expected"] == "42"
    assert tests[visible["id"]]["expected"] == visible["expected"]
    meta = db.get(db.question_pk(question_id), "META")
    assert meta["referenceRuntimes"][hidden["id"]] == 9 and "never used" not in repr(meta)


def test_validation_asks_the_runner_for_reference_answers():
    import json
    from pathlib import Path
    machine = json.loads((Path(__file__).parent.parent / "statemachines" / "question.asl.json").read_text())
    assert machine["States"]["Validate"]["Parameters"]["MessageBody"]["fill"] is True
