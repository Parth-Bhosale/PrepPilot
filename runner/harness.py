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


def _result(test: Dict, status: str, out: Optional[Outcome]) -> Dict:
    hidden = test.get("hidden") is not False
    result = {"id": test["id"], "hidden": hidden, "status": status}
    if out is not None:
        result["runtimeMs"] = out.runtime_ms
        result["memoryKb"] = out.memory_kb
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
            sandbox: Optional[Sandbox] = None) -> Dict:
    """Returns {status: COMPLETE, tests} or {status: FAILED, compileError}."""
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
                results.append(_result(test, _status(out, test["expected"]), out))
            return {"status": "COMPLETE", "tests": results}
    finally:
        if own:
            sandbox.close()


def validation_reply(result: Dict) -> Dict:
    """What the worker sends Step Functions after running a reference solution.

    {"success": {...}} for SendTaskSuccess, or {"failure": {"error", "cause"}} for SendTaskFailure.
    """
    if result["status"] == "FAILED":
        return {"failure": {"error": "BuildFailed", "cause": cut(result.get("compileError", ""), 1000)}}
    bad = next((t for t in result["tests"] if t["status"] != "PASS"), None)
    if bad:
        return {"failure": {"error": "ReferenceFailed", "cause": f"Test {bad['id']}: {bad['status']}"}}
    tests = [{k: t[k] for k in ("id", "status", "runtimeMs", "memoryKb") if k in t} for t in result["tests"]]
    return {"success": {"passed": True, "tests": tests}}
