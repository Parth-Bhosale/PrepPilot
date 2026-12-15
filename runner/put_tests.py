"""Store a question's tests where the worker reads them, until the question pipeline does it.

    python3 -m runner.put_tests --table TABLE --question sample runner/examples/two_sum/tests.json

Writes PK=QUESTION#<id>, SK=TESTS (contracts/api.md, "Where tests are kept"). Uses your own AWS credentials.
"""
import argparse
import json
import sys

MAX_TESTS = 20
MAX_BYTES = 200 * 1024


def check(tests):
    if not isinstance(tests, list) or not 0 < len(tests) <= MAX_TESTS:
        return f"Give 1 to {MAX_TESTS} tests."
    ids = set()
    for test in tests:
        if not all(isinstance(test.get(k), str) for k in ("id", "input", "expected")):
            return "Every test needs id, input and expected as text."
        if not isinstance(test.get("hidden"), bool):
            return f"Test {test['id']}: hidden must be true or false."
        if test["hidden"] and not test.get("category"):
            return f"Test {test['id']}: hidden tests need a category."
        if test["id"] in ids:
            return f"Test id {test['id']} is used twice."
        ids.add(test["id"])
    if len(json.dumps(tests).encode()) > MAX_BYTES:
        return "All tests together must stay under 200 KB."
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m runner.put_tests", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--table", required=True)
    parser.add_argument("--question", required=True, help="questionId")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("tests", help="JSON file with the list of tests")
    args = parser.parse_args(argv)
    with open(args.tests, encoding="utf-8") as f:
        tests = json.load(f)
    problem = check(tests)
    if problem:
        sys.exit(problem)

    import boto3

    boto3.resource("dynamodb", args.region).Table(args.table).put_item(
        Item={"PK": f"QUESTION#{args.question}", "SK": "TESTS", "tests": tests})
    print(f"Stored {len(tests)} tests for question {args.question}.")


if __name__ == "__main__":
    main()
