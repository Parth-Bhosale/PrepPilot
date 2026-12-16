"""Builds code once, runs it on each test and shapes results as in contracts/api.md.

Results for hidden tests are built from an allowlist that has no input or
output fields, so nothing downstream (DynamoDB, the agent's tools, logs) can
ever hold a hidden test's data.
"""
from __future__ import annotations

import os
import time
from typing import Dict, List, Optional

from . import languages
from .languages import LANGUAGES
from .sandbox import Outcome, Sandbox

TEXT_BYTES = 1024
STDERR_BYTES = 2048
COMPILE_ERROR_BYTES = 4096
BUILD_MEMORY_BYTES = 1024 * languages.MB

TEST_SETS = ("visible", "all")
# Hidden answers taken from a reference solution must fit in the Step Functions state (256 KB in all).
FILLED_OUTPUT_BYTES = 16 * 1024
FILLED_TOTAL_BYTES = 48 * 1024


class BadJob(ValueError):
    pass


def cut(text: str, limit: int) -> str:
    data = text.encode()
    if len(data) <= limit:
        return text
    return data[:limit].decode(errors="ignore") + "…"


def _lines(text: str) -> List[str]:
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def same_output(actual: str, expected: str) -> bool:
    """Equal after trailing spaces on each line and trailing blank lines are dropped."""
    return _lines(actual) == _lines(expected)


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _status(out: Outcome, expected: str) -> str:
    if out.timed_out:
        return "TIMEOUT"
    if out.stdout_size > languages.OUTPUT_BYTES:
        return "FAIL"
    if out.exit_code != 0:
        return "ERROR"
    return "PASS" if same_output(_decode(out.stdout), expected) else "FAIL"


def _result(test: Dict, status: str, out: Optional[Outcome], outputs: bool = False) -> Dict:
    hidden = test.get("hidden") is not False
    result = {"id": test["id"], "hidden": hidden, "status": status}
    if out is not None:
        result["runtimeMs"] = out.runtime_ms
        result["memoryKb"] = out.memory_kb
        if outputs:
            # Validation only: the reference solution's whole output, which never reaches a browser.
            result["output"] = _decode(out.stdout)
            result["stderrTail"] = _decode(out.stderr)[-STDERR_BYTES:]
    if hidden:
        if test.get("category"):
            result["category"] = test["category"]
        return result
    result["input"] = cut(test["input"], TEXT_BYTES)
    result["expected"] = cut(test["expected"], TEXT_BYTES)
    if out is not None:
        result["actual"] = cut(_decode(out.stdout), TEXT_BYTES)
        notes = []
        if out.stdout_size > languages.OUTPUT_BYTES:
            notes.append(f"Output is over the {languages.OUTPUT_BYTES // 1024} KB limit.")
        if out.stderr:
            notes.append(_decode(out.stderr))
        if notes:
            result["stderr"] = cut("\n".join(notes), STDERR_BYTES)
    return result


def _check(language, code, tests, test_set):
    if language not in LANGUAGES:
        raise BadJob(f"Unknown language {language!r}.")
    if not isinstance(code, str):
        raise BadJob("code must be text.")
    if test_set not in TEST_SETS:
        raise BadJob(f"Unknown testSet {test_set!r}.")
    if not isinstance(tests, list) or not tests:
        raise BadJob("A job needs at least one test.")
    for test in tests:
        if not all(isinstance(test.get(k), str) for k in ("id", "input", "expected")):
            raise BadJob("Every test needs id, input and expected as text.")


def run_job(language: str, code: str, tests: List[Dict], test_set: str = "all",
            sandbox: Optional[Sandbox] = None, outputs: bool = False) -> Dict:
    """Returns {status: COMPLETE, tests} or {status: FAILED, compileError}.

    outputs=True (question validation only) adds each test's full stdout and the end of its stderr.
    """
    _check(language, code, tests, test_set)
    lang = LANGUAGES[language]
    selected = [t for t in tests if test_set == "all" or t.get("hidden") is False]
    own = sandbox is None
    sandbox = sandbox or Sandbox.from_env()
    try:
        with sandbox.workdir() as folder:
            source = os.path.join(folder, lang.source)
            with open(source, "w", encoding="utf-8") as f:
                f.write(code)
            sandbox.give(source)

            if lang.build:
                out = sandbox.run(
                    lang.build, folder, b"", languages.BUILD_SECONDS,
                    BUILD_MEMORY_BYTES if lang.limit_address_space else None,
                    lang.max_processes, languages.BUILD_FILE_BYTES, COMPILE_ERROR_BYTES * 2,
                )
                if out.timed_out:
                    return {"status": "FAILED", "compileError": f"Building took longer than {languages.BUILD_SECONDS} s."}
                if out.exit_code != 0:
                    message = (_decode(out.stderr) + _decode(out.stdout)).strip() or "The build failed."
                    return {"status": "FAILED", "compileError": cut(message, COMPILE_ERROR_BYTES)}

            sandbox.seal(folder)
            deadline = time.monotonic() + languages.RUN_SECONDS_TOTAL
            results = []
            for test in selected:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    results.append(_result(test, "TIMEOUT", None))
                    continue
                out = sandbox.run(
                    lang.run, folder, test["input"].encode(), min(lang.test_seconds, remaining),
                    languages.MEMORY_BYTES if lang.limit_address_space else None,
                    lang.max_processes, languages.OUTPUT_BYTES + 1, languages.OUTPUT_BYTES + 1,
                )
                results.append(_result(test, _status(out, test["expected"]), out, outputs))
            return {"status": "COMPLETE", "tests": results}
    finally:
        if own:
            sandbox.close()


def validation_reply(result: Dict, fill: bool = False, tests: Optional[List[Dict]] = None) -> Dict:
    """What the worker sends Step Functions after running a reference solution.

    {"success": {...}} for SendTaskSuccess, or {"failure": {"error", "cause"}} for SendTaskFailure.

    fill=False: every test must pass.
    fill=True: visible tests must pass, since they are the worked examples in the statement. A hidden test the
    reference solution answers differently is accepted, and its output comes back as "output", so the question
    keeps the reference solution's answer instead of the model's hand-worked one. Errors, timeouts and empty or
    oversized answers still fail. `tests` (the job's tests) lets the cause show the input of a failed test.
    """
    if result["status"] == "FAILED":
        return {"failure": {"error": "BuildFailed", "cause": cut(result.get("compileError", ""), 1000)}}
    by_id = {t["id"]: t for t in tests or []}
    filled_bytes = 0
    reply_tests = []
    for t in result["tests"]:
        status = t["status"]
        item = {k: t[k] for k in ("id", "status", "runtimeMs", "memoryKb") if k in t}
        if status == "FAIL" and fill and t["hidden"]:
            output = t.get("output", "")
            filled_bytes += len(output.encode())
            if not output.strip():
                return _reference_failed(t, by_id, "it printed nothing")
            if len(output.encode()) > FILLED_OUTPUT_BYTES or filled_bytes > FILLED_TOTAL_BYTES:
                return _reference_failed(t, by_id, "its output is too large to store as a test answer")
            item["status"], item["output"] = "PASS", output
        elif status != "PASS":
            return _reference_failed(t, by_id)
        reply_tests.append(item)
    return {"success": {"passed": True, "tests": reply_tests}}


def _reference_failed(test: Dict, by_id: Dict, reason: str = "") -> Dict:
    """A cause the question generator can learn from on its next attempt."""
    lines = [f"Test {test['id']}: {test['status']}" + (f" ({reason})" if reason else "")]
    source = by_id.get(test["id"])
    if source is not None:
        lines.append("Input: " + cut(source["input"], 300))
        if test["status"] == "FAIL":
            lines.append("Expected: " + cut(source["expected"], 300))
    if test["status"] == "FAIL" and "output" in test:
        lines.append("The reference solution printed: " + cut(test["output"], 300))
    if test.get("stderrTail", "").strip():
        lines.append("Stderr: " + test["stderrTail"].strip()[-500:])
    return {"failure": {"error": "ReferenceFailed", "cause": "\n".join(lines)}}
