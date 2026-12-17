import pytest

from runner import harness, languages
from runner.harness import BadJob, run_job, same_output, validation_reply
from runner.tests.conftest import ALL_LANGUAGES, example_tests, needs, solution

ONE_TEST = [{"id": "v1", "hidden": False, "input": "2 3\n", "expected": "5\n"}]
HIDDEN = [{"id": "h1", "hidden": True, "category": "large input", "input": "SECRET-IN", "expected": "SECRET-OUT"}]


def py(code, tests=ONE_TEST, sandbox=None, **kw):
    return run_job("python", code, tests, sandbox=sandbox, **kw)


@pytest.mark.parametrize("actual,expected,same", [
    ("0 1\n", "0 1", True),
    ("0 1   \n\n\n", "0 1\n", True),
    ("0 1\r\n2 3\r\n", "0 1\n2 3\n", True),
    ("0  1\n", "0 1\n", False),
    (" 0 1\n", "0 1\n", False),
    ("", "0\n", False),
    ("\n", "", True),
])
def test_output_comparison(actual, expected, same):
    assert same_output(actual, expected) is same


@pytest.mark.parametrize("language", ALL_LANGUAGES)
def test_reference_solution_passes(language, sandbox):
    result = run_job(language, solution(language), example_tests(), sandbox=sandbox)
    assert result["status"] == "COMPLETE"
    assert [t["status"] for t in result["tests"]] == ["PASS"] * 4
    assert all(t["runtimeMs"] >= 0 and t["memoryKb"] > 0 for t in result["tests"])
    assert validation_reply(result)["success"]["passed"] is True


@pytest.mark.parametrize("language,code", [
    pytest.param("python", "print(1 +\n", marks=needs("python")),
    pytest.param("java", "public class Main { void f( }", marks=needs("java")),
    pytest.param("cpp", "int main() { return x; }", marks=needs("cpp")),
])
def test_build_error_fails_the_run(language, code, sandbox):
    result = run_job(language, code, ONE_TEST, sandbox=sandbox)
    assert result["status"] == "FAILED"
    assert result["compileError"]
    assert "tests" not in result
    assert validation_reply(result)["failure"]["error"] == "BuildFailed"


def test_a_python_syntax_error_shows_only_the_candidates_error(sandbox):
    message = py("def f():\nprint(1)\n", ONE_TEST, sandbox)["compileError"]
    assert "main.py" in message and "IndentationError" in message
    assert "Traceback" not in message and "AttributeError" not in message


def test_hidden_tests_never_carry_their_data(sandbox):
    result = py("import sys; print(sys.stdin.read())", HIDDEN + ONE_TEST, sandbox)
    hidden, visible = result["tests"]
    assert set(hidden) == {"id", "hidden", "status", "category", "runtimeMs", "memoryKb"}
    assert "SECRET" not in repr(hidden)
    assert visible["input"] == "2 3\n" and visible["actual"].strip() == "2 3"


def test_a_test_without_hidden_false_is_hidden(sandbox):
    result = py("print(5)", [{"id": "x", "input": "", "expected": "5"}], sandbox)
    assert result["tests"][0]["hidden"] is True
    assert "expected" not in result["tests"][0]


def test_visible_test_set_skips_hidden_tests(sandbox):
    result = py("print(5)", HIDDEN + ONE_TEST, sandbox, test_set="visible")
    assert [t["id"] for t in result["tests"]] == ["v1"]


def test_statuses(sandbox):
    assert py("print(5)", sandbox=sandbox)["tests"][0]["status"] == "PASS"
    assert py("print(6)", sandbox=sandbox)["tests"][0]["status"] == "FAIL"
    error = py("raise ValueError('boom')", sandbox=sandbox)["tests"][0]
    assert error["status"] == "ERROR" and "boom" in error["stderr"]
    assert py("while True: pass", sandbox=sandbox)["tests"][0]["status"] == "TIMEOUT"


def test_output_over_the_limit_fails(sandbox):
    test = py("import sys\nsys.stdout.write('x' * 200_000)", sandbox=sandbox)["tests"][0]
    assert test["status"] == "FAIL"
    assert "64 KB" in test["stderr"]
    assert len(test["actual"].encode()) <= harness.TEXT_BYTES + 3


def test_long_text_is_cut(sandbox):
    big = "1" * 5000
    test = py("print(input())", [{"id": "v", "hidden": False, "input": big, "expected": big}], sandbox)["tests"][0]
    assert test["status"] == "PASS"
    assert all(len(test[k].encode()) <= harness.TEXT_BYTES + 3 for k in ("input", "expected", "actual"))


def test_whole_run_limit_times_out_the_rest(sandbox, monkeypatch):
    monkeypatch.setattr(languages, "RUN_SECONDS_TOTAL", 1.5)
    tests = [dict(ONE_TEST[0], id=f"v{i}") for i in range(3)]
    result = py("while True: pass", tests, sandbox)
    assert [t["status"] for t in result["tests"]] == ["TIMEOUT"] * 3
    assert "runtimeMs" not in result["tests"][2]  # never started


def test_reference_failure_names_the_test(sandbox):
    reply = validation_reply(py("print(6)", HIDDEN + ONE_TEST, sandbox))
    assert reply == {"failure": {"error": "ReferenceFailed", "cause": "Test h1: FAIL"}}


@pytest.mark.parametrize("job", [
    dict(language="ruby", code="", tests=ONE_TEST),
    dict(language="python", code=None, tests=ONE_TEST),
    dict(language="python", code="", tests=[]),
    dict(language="python", code="", tests=[{"id": "v"}]),
    dict(language="python", code="", tests=ONE_TEST, test_set="some"),
])
def test_bad_jobs_are_rejected(job):
    with pytest.raises(BadJob):
        run_job(**job)


def test_validation_can_take_hidden_answers_from_the_reference(sandbox):
    code = "import sys; print(sum(map(int, sys.stdin.read().split())))"
    tests = ONE_TEST + [dict(HIDDEN[0], input="1 2 3", expected="7")]
    result = py(code, tests, sandbox, outputs=True)
    assert validation_reply(result, tests=tests)["failure"]["error"] == "ReferenceFailed"
    reply = validation_reply(result, fill=True, tests=tests)
    visible, hidden = reply["success"]["tests"]
    assert "output" not in visible
    assert hidden["status"] == "PASS" and hidden["output"].strip() == "6"


def test_filling_never_excuses_a_wrong_example_or_a_crash(sandbox):
    tests = ONE_TEST + HIDDEN
    wrong = validation_reply(py("print(6)", tests, sandbox, outputs=True), fill=True, tests=tests)
    cause = wrong["failure"]["cause"]
    assert cause.startswith("Test v1: FAIL") and "Expected: 5" in cause and "printed: 6" in cause
    crash = validation_reply(py("print(5)\nif input() != '2 3': 1/0", tests, sandbox, outputs=True),
                             fill=True, tests=tests)
    assert crash["failure"]["cause"].startswith("Test h1: ERROR") and "ZeroDivisionError" in crash["failure"]["cause"]
    silent = validation_reply(py("import sys\nif sys.stdin.read() == '2 3\\n': print(5)", tests, sandbox,
                                 outputs=True), fill=True, tests=tests)
    assert "printed nothing" in silent["failure"]["cause"]


def test_filled_answers_are_capped(sandbox, monkeypatch):
    monkeypatch.setattr(harness, "FILLED_OUTPUT_BYTES", 10)
    tests = ONE_TEST + HIDDEN
    reply = validation_reply(py("import sys\nprint(5 if sys.stdin.read() == '2 3\\n' else 'x' * 50)", tests,
                                sandbox, outputs=True), fill=True, tests=tests)
    assert "too large" in reply["failure"]["cause"]


def test_runs_never_carry_full_outputs(sandbox):
    result = py("print(5)", HIDDEN + ONE_TEST, sandbox)
    assert all("output" not in t for t in result["tests"])
