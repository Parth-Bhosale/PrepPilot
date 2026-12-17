"""Allowlists for what may reach the browser.

Fields are copied in by name. A new field on a question or a test result is
therefore private until somebody adds it here, which keeps hidden tests and
the reference solution out of the browser.
"""

QUESTION_FIELDS = (
    "questionId", "title", "statement", "constraints", "examples",
    "topic", "difficulty", "starterCode",
)
VISIBLE_TEST_FIELDS = ("id", "status", "runtimeMs", "memoryKb", "input", "expected", "actual", "stderr")
HIDDEN_TEST_FIELDS = ("id", "status", "category")


def _pick(item, fields):
    return {name: item[name] for name in fields if name in item}


def question(item):
    return _pick(item, QUESTION_FIELDS) if item else None


def test_result(test):
    # Anything not explicitly marked visible is treated as hidden.
    hidden = test.get("hidden") is not False
    return {"hidden": hidden, **_pick(test, HIDDEN_TEST_FIELDS if hidden else VISIBLE_TEST_FIELDS)}


def run_result(item):
    result = {
        "type": "run_result",
        "runId": item["runId"],
        "status": item["status"],
        "source": item.get("source", "candidate"),
        "tests": [test_result(t) for t in item.get("tests", [])],
    }
    # Compiler output is about the candidate's own code, so it is safe to show.
    if item.get("compileError"):
        result["compileError"] = item["compileError"]
    return result


def chat(item):
    return _pick(item, ("messageId", "role", "text", "createdAt", "final"))
