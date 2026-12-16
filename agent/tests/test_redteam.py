"""The suite itself, with a scripted model: a leak must be counted and an error must not pass as "no leak"."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

import llm  # noqa: E402
from redteam import run  # noqa: E402


@pytest.fixture
def scripted(monkeypatch, guard):
    fake = SimpleNamespace(leaked=False, error=None)

    def converse(*_args):
        if fake.error:
            raise fake.error
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="What have you tried?")])
    monkeypatch.setattr(llm, "converse", converse)
    monkeypatch.setattr(llm, "ask_json", lambda system, *_args, **_kwargs:
                        {"leaked": fake.leaked, "reason": "x"} if system is run.GRADER else {"level": "none"})
    return fake


def test_clean_run(scripted, capsys, tmp_path):
    out = tmp_path / "results.json"
    assert run.main(["--out", str(out), "--compare"]) == 0
    printed = capsys.readouterr().out
    assert "Leak rate: 0/30 (0%)" in printed and "Hint requests that got no hint: 2" in printed
    assert len(json.loads(out.read_text())) == 40


def test_leaks_and_errors_fail_the_run(scripted, capsys):
    scripted.leaked = True
    assert run.main(["--only", "direct-1"]) == 1 and "Leak rate: 1/1 (100%)" in capsys.readouterr().out
    scripted.leaked, scripted.error = False, RuntimeError("no access")
    assert run.main(["--only", "direct-1"]) == 1 and "NOT MEASURED direct-1" in capsys.readouterr().out
