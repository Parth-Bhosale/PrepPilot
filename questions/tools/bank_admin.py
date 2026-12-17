"""Look after the live question bank. Run from the repository root with credentials for the team account.

    python3 questions/tools/bank_admin.py counts                       # questions per topic and difficulty
    python3 questions/tools/bank_admin.py audit                        # bank questions whose tests break a rule
    python3 questions/tools/bank_admin.py retire --title "Triple Balance" --reason "h9 and h10 are incomplete"
    python3 questions/tools/bank_admin.py top-up --per-pair 3          # fill every pair to 3 questions

counts and audit only read. retire takes a question out of the bank and, unless --no-replace, starts one
replacement for its topic and difficulty. top-up starts the seeding state machine, which only adds what each
pair is missing; each new question is one or more model calls, so check the model's daily limit first.

A retired question keeps its META and TESTS items, marked retired, so a session that already has it can still
be scored. Only the bank index item goes, so no new session gets it.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from common import bank, catalog, db  # noqa: E402
from generator import InvalidQuestion, check_inputs_are_complete  # noqa: E402

DEFAULT_STACK, DEFAULT_REGION = "interview-questions-dev", "us-east-1"


def configure(stack: str, region: str) -> dict:
    """Point the shared code at the deployed table and state machines (the stack's outputs)."""
    found = boto3.client("cloudformation", region).describe_stacks(StackName=stack)["Stacks"][0]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in found.get("Outputs", [])}
    os.environ.setdefault("AWS_DEFAULT_REGION", region)
    os.environ["TEAM_TABLE"] = outputs["TeamTableName"]
    for key, name in (("QuestionMachineArn", "QUESTION_MACHINE_ARN"), ("SeedMachineArn", "SEED_MACHINE_ARN")):
        if outputs.get(key):
            os.environ[name] = outputs[key]
    return outputs


def bank_questions():
    """(topic, difficulty, META) for every question in the bank index."""
    for topic, difficulty in catalog.pairs():
        for question_id in bank.bank_ids(topic, difficulty):
            yield topic, difficulty, db.get(db.question_pk(question_id), "META") or {"questionId": question_id}


def counts(out=print) -> dict:
    table = {(t, d): len(bank.bank_ids(t, d)) for t, d in catalog.pairs()}
    width = max(len(t) for t, _ in table)
    out(f"{'Topic':<{width}}  " + "  ".join(f"{d:>6}" for d in catalog.DIFFICULTIES))
    for topic in catalog.TOPICS:
        out(f"{topic:<{width}}  " + "  ".join(f"{table[(topic, d)]:>6}" for d in catalog.DIFFICULTIES))
    thin = sum(n < 2 for n in table.values())
    out(f"\n{sum(table.values())} questions; {thin} of {len(table)} pairs have fewer than 2.")
    return table


def problems(tests) -> list:
    """What is wrong with a stored question's tests, by today's rules. Empty when nothing is."""
    found = []
    try:
        check_inputs_are_complete(tests)
    except InvalidQuestion as error:
        found.append(str(error))
    except (KeyError, ValueError, TypeError) as error:
        found.append(f"could not read the tests: {error}")
    for test in tests:
        if not str(test.get("expected", "")).strip():
            found.append(f"test {test.get('id')} expects no output")
        if test.get("hidden") and not str(test.get("category", "")).strip():
            found.append(f"hidden test {test.get('id')} has no category")
    return found


def audit(out=print) -> list:
    bad = []
    for topic, difficulty, meta in bank_questions():
        tests = (db.get(db.question_pk(meta["questionId"]), "TESTS") or {}).get("tests", [])
        found = problems(tests) if tests else ["no TESTS item"]
        if found:
            bad.append({"questionId": meta["questionId"], "title": meta.get("title"), "topic": topic,
                        "difficulty": difficulty, "problems": found})
            out(f"{meta['questionId']}  \"{meta.get('title')}\" ({topic}, {difficulty})")
            for problem in found:
                out(f"    - {problem}")
    out(f"\n{len(bad)} question(s) to retire." if bad else "Every bank question passes.")
    return bad


def find(title: str) -> list:
    wanted = title.strip().lower()
    return [(t, d, m) for t, d, m in bank_questions() if (m.get("title") or "").strip().lower() == wanted]


def retire(question_id: str, topic: str, difficulty: str, reason: str, replace: bool = True, out=print):
    """Take one question out of the bank index and, with replace, start one replacement for its pair."""
    key = {"PK": db.question_pk(question_id), "SK": "META"}
    db.table().update_item(
        Key=key, UpdateExpression="SET retired = :yes, retiredAt = :now, retiredReason = :why",
        ConditionExpression="attribute_exists(PK)",
        ExpressionAttributeValues={":yes": True, ":now": db.now_ms(), ":why": reason[:500]},
    )
    db.table().delete_item(Key={"PK": db.bank_pk(topic, difficulty), "SK": f"Q#{question_id}"})
    out(f"Retired {question_id} ({topic}, {difficulty}).")
    if replace:
        execution = bank.start_generation(topic, difficulty, "refill")
        if execution:
            out(f"Replacement started: {execution}")
        else:
            out("No question state machine in the stack outputs, so no replacement was started.")
        return execution
    return None


def top_up(per_pair: int, out=print):
    arn = os.environ.get("SEED_MACHINE_ARN")
    if not arn:
        sys.exit("No SeedMachineArn output: the stack was deployed without the validation queue.")
    execution = boto3.client("stepfunctions").start_execution(
        stateMachineArn=arn, name=f"top-up-{per_pair}-{time.strftime('%Y%m%d-%H%M%S')}",
        input=json.dumps({"perPair": per_pair}))
    out(f"Seeding to {per_pair} per pair: {execution['executionArn']}")
    return execution["executionArn"]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="bank_admin.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stack", default=DEFAULT_STACK)
    parser.add_argument("--region", default=DEFAULT_REGION)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("counts", help="questions per topic and difficulty")
    commands.add_parser("audit", help="bank questions whose tests break a rule")
    retire_cmd = commands.add_parser("retire", help="take a question out of the bank and replace it")
    which = retire_cmd.add_mutually_exclusive_group(required=True)
    which.add_argument("--id", help="question id")
    which.add_argument("--title", help="exact title, any case")
    retire_cmd.add_argument("--reason", required=True)
    retire_cmd.add_argument("--no-replace", action="store_true", help="don't start a replacement")
    top = commands.add_parser("top-up", help="fill every pair to --per-pair questions")
    top.add_argument("--per-pair", type=int, required=True)
    args = parser.parse_args(argv)

    configure(args.stack, args.region)
    if args.command == "counts":
        counts()
    elif args.command == "audit":
        audit()
    elif args.command == "retire":
        if args.id:
            meta = db.get(db.question_pk(args.id), "META")
            if not meta:
                sys.exit(f"No question {args.id}.")
            matches = [(meta["topic"], meta["difficulty"], meta)]
        else:
            matches = find(args.title)
            if not matches:
                sys.exit(f"No bank question is titled {args.title!r}.")
            if len(matches) > 1:
                sys.exit("Several bank questions have that title; use --id with one of: "
                         + ", ".join(m["questionId"] for _, _, m in matches))
        topic, difficulty, meta = matches[0]
        retire(meta["questionId"], topic, difficulty, args.reason, replace=not args.no_replace)
    elif args.command == "top-up":
        if not 1 <= args.per_pair <= 10:
            sys.exit("--per-pair must be 1 to 10.")
        top_up(args.per_pair)


if __name__ == "__main__":
    main()
