"""Question Generator Lambda: the Generate state of the question pipeline.

Input:  {topic, difficulty, attempt, lastError?}
Output: the question JSON in contracts/api.md, "Generated question", already
        checked, plus topic and difficulty. Raises InvalidQuestion (retried by
        the state machine) when the model's question breaks a rule.
"""
import json
import os

from common import catalog, llm
from common.log import log

MAX_TESTS, MIN_HIDDEN, MIN_VISIBLE, MAX_VISIBLE = 20, 6, 2, 4
# The contract allows 200 KB, but the whole question, plus up to 48 KB of hidden answers from the reference
# solution, must also fit in a 256 KB Step Functions state and the tests in a 256 KB SQS message.
MAX_TEST_BYTES = 100 * 1024
# Room for thinking and a question with a large test; the call streams, so a long answer doesn't time out.
MAX_TOKENS = 32000
MAX_FIELD = 20000

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "statement", "constraints", "examples", "referenceSolution", "tests"],
    "properties": {
        "title": {"type": "string"},
        "statement": {"type": "string"},
        "constraints": {"type": "array", "items": {"type": "string"}},
        "examples": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["input", "output", "explanation"],
                "properties": {"input": {"type": "string"}, "output": {"type": "string"},
                               "explanation": {"type": "string"}},
            },
        },
        "referenceSolution": {"type": "string"},
        "tests": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "input", "expected", "hidden", "category"],
                "properties": {
                    "id": {"type": "string"}, "input": {"type": "string"}, "expected": {"type": "string"},
                    "hidden": {"type": "boolean"}, "category": {"type": "string"},
                },
            },
        },
    },
}

SYSTEM = """You write original coding interview questions for a practice platform.
Candidates solve them in Python, Java or C++. Their program reads the whole input from stdin and writes the answer
to stdout, and a test passes when stdout equals the expected output exactly (trailing spaces and blank lines ignored).

Write the question so that:
- The statement is Markdown. Describe the task in plain words, then end with an "### Input" section that gives the
  exact stdin format line by line and an "### Output" section that gives the exact stdout format.
- Every input has exactly one correct output. If several answers could be right, add a rule that picks one
  (for example the smallest index first), or ask for a count or a value instead.
- The question is original: do not copy a known problem's story or wording.
- `constraints` are short lines such as "1 <= n <= 10^5". `examples` are 1 to 3 small cases with an explanation;
  each one is also a visible test.
- `referenceSolution` is a correct, efficient Python 3 program for the stated limits, using only the standard library.
  It reads stdin and prints the answer, and it must run each test within 1 second.
- `tests` has 8 to 20 tests: 2 to 4 visible (ids v1, v2, ...; `hidden` false; `category` "example") and at least
  6 hidden (ids h1, h2, ...; `hidden` true). Each hidden test's `category` names what it checks in a few words:
  for example "smallest input", "duplicates", "negative numbers", "no answer", "already sorted", "large input".
  Cover the edge cases of this problem, and include one or two larger inputs of 200 to 300 values so a slow
  solution is noticeably slower.
- Write every input out in full, because it is sent to the program exactly as you write it. Nothing fills in values
  you leave out, so never shorten an input or describe it. If a line gives a count, that many values must follow:
  decide on the values first, then write their count. No test may have more than 300 values, or 300 lines, even when
  the constraints allow far more: tests do not have to reach the limits in the constraints.
- The visible tests are the examples, so their `expected` must be exactly right: the reference solution is run on
  them and the question is thrown away if it prints anything else.
- For hidden tests, `expected` is your best answer, but the reference solution's own output replaces it, so spend
  your effort on a correct reference solution and on inputs that follow the format, not on working out large
  answers by hand. A hidden test still fails the question if the reference solution crashes, prints nothing or
  runs over 1 second on it."""


class InvalidQuestion(Exception):
    """The model's question breaks a rule; generation is retried."""


def describe_error(last_error):
    """The state machine passes the failure as JSON text: {"Error", "Cause"}, where a Lambda's Cause is itself
    JSON with errorMessage. Returns the readable part."""
    try:
        error = json.loads(last_error)
    except (TypeError, ValueError):
        return str(last_error)
    if not isinstance(error, dict):
        return str(last_error)
    cause = error.get("Cause") or ""
    try:
        cause = json.loads(cause).get("errorMessage") or cause
    except (TypeError, ValueError, AttributeError):
        pass
    name = error.get("Error") or "Error"
    return f"{name}: {cause}" if cause else name


def build_prompt(topic, difficulty, last_error=None):
    prompt = (f"Write one {difficulty} question on the topic \"{topic}\".\n"
              f"Difficulty: {catalog.DIFFICULTY_GUIDE[difficulty]}")
    if last_error:
        prompt += ("\n\nThe previous attempt was rejected for this reason, so avoid it this time:\n"
                   f"{describe_error(last_error)[:2000]}")
    return prompt


def _counts(text):
    """What a count on the first line could refer to: the values on the second line, or the lines that follow."""
    lines = text.strip().splitlines() or [""]
    return lines[0].split(), {"values on line 2": len(lines[1].split()) if len(lines) > 1 else 0,
                              "lines after the first": len(lines) - 1}


def check_inputs_are_complete(tests):
    """Reject a test that announces more than it gives, such as "100000" with no values after it.

    The reference solution does not always crash on one, and then its answer to a broken input would be stored.
    The format is free text, so it is learned from the visible tests, which are worked examples: if a number on the
    first line matches a count (or one more than it, as for a tree's edges) in all of them, it must in every test.
    """
    visible = [_counts(t["input"]) for t in tests if not t["hidden"]]
    for what in ("values on line 2", "lines after the first"):
        readings = []  # (position on the first line, offset); several when the examples have equal numbers, as n = m
        for position in range(min(len(first) for first, _ in visible)):
            announced = [first[position] for first, _ in visible]
            if len(set(announced)) < 2 or not all(a.isdecimal() for a in announced):
                continue  # one value could match by chance
            readings += [(position, offset) for offset in (0, 1)
                         if all(int(a) == counts[what] + offset for a, (_, counts) in zip(announced, visible))]
        for test in tests:
            first, counts = _counts(test["input"])
            missing = [(first[position], int(first[position]) - offset) for position, offset in readings
                       if position < len(first) and first[position].isdecimal()
                       and int(first[position]) > counts[what] + offset]
            if readings and len(missing) == len(readings):  # wrong however the first line is read
                number, needed = missing[0]
                raise InvalidQuestion(
                    f"The input of test {test['id']} is incomplete: its first line says {number}, which needs "
                    f"{needed} {what}, but it has {counts[what]}. Write every value out, or use a smaller count.")


def check(question):
    """Raise InvalidQuestion if the question cannot go to validation. Returns the cleaned question."""
    for field in ("title", "statement", "referenceSolution"):
        value = question.get(field)
        if not isinstance(value, str) or not value.strip():
            raise InvalidQuestion(f"`{field}` is empty.")
        if len(value) > MAX_FIELD:
            raise InvalidQuestion(f"`{field}` is too long.")
    if "### Input" not in question["statement"] or "### Output" not in question["statement"]:
        raise InvalidQuestion("The statement needs an \"### Input\" and an \"### Output\" section.")
    tests = question.get("tests") or []
    if len(tests) > MAX_TESTS:
        raise InvalidQuestion(f"{len(tests)} tests; at most {MAX_TESTS}.")
    ids = [t.get("id") for t in tests]
    if len(set(ids)) != len(ids):
        raise InvalidQuestion("Test ids repeat.")
    visible = [t for t in tests if t.get("hidden") is False]
    hidden = [t for t in tests if t.get("hidden") is not False]
    if not MIN_VISIBLE <= len(visible) <= MAX_VISIBLE:
        raise InvalidQuestion(f"{len(visible)} visible tests; need {MIN_VISIBLE} to {MAX_VISIBLE}.")
    if len(hidden) < MIN_HIDDEN:
        raise InvalidQuestion(f"{len(hidden)} hidden tests; need at least {MIN_HIDDEN}.")
    cleaned = []
    for test in tests:
        if not isinstance(test.get("input"), str) or not isinstance(test.get("expected"), str):
            raise InvalidQuestion(f"Test {test.get('id')} needs string input and expected.")
        if not test["expected"].strip():
            raise InvalidQuestion(f"Test {test['id']} expects no output.")
        item = {"id": test["id"], "input": test["input"], "expected": test["expected"],
                "hidden": test.get("hidden") is not False}
        if item["hidden"]:
            category = (test.get("category") or "").strip()
            if not category:
                raise InvalidQuestion(f"Hidden test {test['id']} has no category.")
            item["category"] = category[:60]
        cleaned.append(item)
    if len(json.dumps(cleaned).encode()) > MAX_TEST_BYTES:
        raise InvalidQuestion(f"The tests are larger than {MAX_TEST_BYTES // 1024} KB.")
    check_inputs_are_complete(cleaned)
    examples = [{k: e[k] for k in ("input", "output", "explanation") if e.get(k)}
                for e in question.get("examples") or [] if e.get("input") and e.get("output")]
    if not examples:
        raise InvalidQuestion("No examples.")
    constraints = [c for c in question.get("constraints") or [] if isinstance(c, str) and c.strip()]
    return {
        "title": question["title"].strip()[:120],
        "statement": question["statement"].strip(),
        "constraints": constraints,
        "examples": examples[:3],
        "referenceSolution": question["referenceSolution"],
        "tests": cleaned,
    }


def handler(event, _context):
    topic, difficulty = event["topic"], event["difficulty"]
    if topic not in catalog.TOPICS or difficulty not in catalog.DIFFICULTIES:
        raise ValueError(f"Unknown pair {topic!r} / {difficulty!r}")
    answer = llm.ask_json(SYSTEM, build_prompt(topic, difficulty, event.get("lastError")), SCHEMA,
                          effort=os.environ.get("GENERATION_EFFORT") or "high", max_tokens=MAX_TOKENS)
    try:
        question = check(answer)
    except InvalidQuestion as error:
        log("WARN", "generated question rejected", topic=topic, difficulty=difficulty, reason=str(error))
        raise
    log("INFO", "question generated", topic=topic, difficulty=difficulty, tests=len(question["tests"]))
    return {**question, "topic": topic, "difficulty": difficulty}
