"""Hostile code, run as the sandbox user. These only run in the worker image:

    docker build --target test -t preppilot-runner-test runner
    docker run --rm --network none preppilot-runner-test
"""
import os
import time

import pytest

from runner.harness import run_job

pytestmark = pytest.mark.skipif(
    not (os.environ.get("RUNNER_SANDBOX_USER") and os.geteuid() == 0),
    reason="needs the worker image (root plus the sandbox user)",
)

ONE = [{"id": "v1", "hidden": False, "input": "", "expected": "ok"}]


def run(code, sandbox, tests=ONE):
    return run_job("python", code, tests, sandbox=sandbox)["tests"][0]


def sandbox_processes(uid):
    found = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                if os.stat(f"/proc/{name}").st_uid == uid:
                    found.append(name)
            except FileNotFoundError:
                pass
    return found


def test_runs_as_the_sandbox_user(sandbox):
    test = run(f"import os\nprint('ok' if os.getuid() == {sandbox.uid} and os.geteuid() != 0 else os.getuid())", sandbox)
    assert test["status"] == "PASS", test


def test_aws_credentials_are_out_of_reach(sandbox, monkeypatch):
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "/v2/credentials/secret-guid")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    code = (
        "import os\n"
        "leaks = [k for k in os.environ if k.startswith('AWS')]\n"
        "for pid in os.listdir('/proc'):\n"
        "    try:\n"
        "        if b'secret' in open(f'/proc/{pid}/environ', 'rb').read(): leaks.append(pid)\n"
        "    except OSError: pass\n"
        "print('ok' if not leaks else leaks)\n"
    )
    assert run(code, sandbox)["status"] == "PASS"


def test_other_tests_inputs_are_out_of_reach(sandbox):
    code = f"import os\ntry:\n    print(os.listdir({sandbox._io!r}))\nexcept PermissionError:\n    print('ok')\n"
    assert run(code, sandbox)["status"] == "PASS"


@pytest.mark.parametrize("path", ["/app/runner/x.py", "/etc/x", "x.txt"])
def test_cannot_write_files(sandbox, path):
    code = f"try:\n    open({path!r}, 'w').write('x')\n    print('wrote')\nexcept OSError:\n    print('ok')\n"
    assert run(code, sandbox)["status"] == "PASS"


def test_fork_bomb_is_contained(sandbox):
    code = "import os\nwhile True:\n    try: os.fork()\n    except OSError: pass\n"
    started = time.monotonic()
    assert run(code, sandbox)["status"] in ("TIMEOUT", "ERROR")
    assert time.monotonic() - started < 10
    assert sandbox_processes(sandbox.uid) == []


def test_background_processes_are_killed(sandbox):
    code = (
        "import os, time\n"
        "if os.fork() == 0:\n"
        "    os.setsid()\n"
        "    time.sleep(60)\n"
        "print('ok')\n"
    )
    assert run(code, sandbox)["status"] == "PASS"
    assert sandbox_processes(sandbox.uid) == []


def test_memory_limit(sandbox):
    test = run("x = bytearray(1024 * 1024 * 1024)\nprint('ok')", sandbox)
    assert test["status"] == "ERROR"
    assert "MemoryError" in test["stderr"]


def test_java_memory_limit(sandbox):
    code = "public class Main { public static void main(String[] a) { long[] x = new long[200_000_000]; System.out.println(\"ok\"); } }"
    test = run_job("java", code, ONE, sandbox=sandbox)["tests"][0]
    assert test["status"] == "ERROR"
    assert "OutOfMemoryError" in test["stderr"]


def test_cpu_hog_in_cpp_times_out(sandbox):
    test = run_job("cpp", "int main() { volatile long x = 0; for (;;) x++; }", ONE, sandbox=sandbox)["tests"][0]
    assert test["status"] == "TIMEOUT"
    assert sandbox_processes(sandbox.uid) == []
