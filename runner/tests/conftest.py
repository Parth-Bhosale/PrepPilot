import shutil

import pytest

from runner.sandbox import Sandbox
from runner.samples import SOLUTIONS, example_tests, solution  # noqa: F401 (used by the tests)

TOOLS = {"python": "python3", "java": "javac", "cpp": "g++"}


def needs(language):
    return pytest.mark.skipif(not shutil.which(TOOLS[language]), reason=f"{TOOLS[language]} is not installed")


ALL_LANGUAGES = [pytest.param(name, marks=needs(name)) for name in SOLUTIONS]


@pytest.fixture(scope="session")
def sandbox():
    box = Sandbox.from_env()
    yield box
    box.close()
