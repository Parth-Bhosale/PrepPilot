"""The two sum example (runner/examples/two_sum): its tests and reference solutions."""
import json
import os

EXAMPLE = os.path.join(os.path.dirname(__file__), "examples", "two_sum")
SOLUTIONS = {"python": "solution.py", "java": "Main.java", "cpp": "solution.cpp"}


def example_tests():
    with open(os.path.join(EXAMPLE, "tests.json"), encoding="utf-8") as f:
        return json.load(f)


def solution(language):
    with open(os.path.join(EXAMPLE, SOLUTIONS[language]), encoding="utf-8") as f:
        return f.read()
