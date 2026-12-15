import json
import os
import shutil

import pytest

from runner.sandbox import Sandbox

EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "examples", "two_sum")
SOLUTIONS = {"python": "solution.py", "java": "Main.java", "cpp": "solution.cpp"}
TOOLS = {"python": "python3", "java": "javac", "cpp": "g++"}


def example_tests():
    with open(os.path.join(EXAMPLE, "tests.json")) as f:
        return json.load(f)


def solution(language):
    with open(os.path.join(EXAMPLE, SOLUTIONS[language])) as f:
        return f.read()


def needs(language):
    return pytest.mark.skipif(not shutil.which(TOOLS[language]), reason=f"{TOOLS[language]} is not installed")


ALL_LANGUAGES = [pytest.param(name, marks=needs(name)) for name in SOLUTIONS]


@pytest.fixture(scope="session")
def sandbox():
    box = Sandbox.from_env()
    yield box
    box.close()
