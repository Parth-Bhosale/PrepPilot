"""How each language is built and run, and the limits from contracts/api.md."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

MB = 1024 * 1024

BUILD_SECONDS = 10
RUN_SECONDS_TOTAL = 30
MEMORY_BYTES = 256 * MB
OUTPUT_BYTES = 64 * 1024
BUILD_FILE_BYTES = 64 * MB  # compilers write object files and binaries

# Prints only the syntax error, not the helper's own traceback.
_PY_CHECK = (
    "import sys, traceback\n"
    "try:\n"
    "    compile(open('main.py', 'rb').read(), 'main.py', 'exec')\n"
    "except (SyntaxError, ValueError) as e:\n"
    "    sys.stderr.write(''.join(traceback.format_exception_only(type(e), e)))\n"
    "    sys.exit(1)\n"
)

# -XX:-UsePerfData: the JVM would otherwise write to /tmp/hsperfdata_<user>.
_JVM = ["-XX:-UsePerfData", "-XX:+UseSerialGC"]


@dataclass(frozen=True)
class Language:
    source: str
    build: Optional[List[str]]
    run: List[str]
    test_seconds: float
    # The JVM reserves far more address space than it uses, so Java is held
    # by -Xmx and the container's memory instead of RLIMIT_AS.
    limit_address_space: bool = True
    max_processes: int = 64  # threads count too, and the JVM starts about 20


LANGUAGES = {
    "python": Language(
        source="main.py",
        build=["python3", "-I", "-c", _PY_CHECK],
        run=["python3", "-I", "main.py"],
        test_seconds=2,
    ),
    "java": Language(
        source="Main.java",
        build=["javac", "-encoding", "UTF-8", "-J-Xmx256m", *("-J" + f for f in _JVM), "Main.java"],
        run=["java", "-Xmx256m", "-Xss64m", *_JVM, "-cp", ".", "Main"],
        test_seconds=4,
        limit_address_space=False,
        max_processes=256,
    ),
    "cpp": Language(
        source="main.cpp",
        build=["g++", "-O2", "-std=c++17", "-o", "main", "main.cpp"],
        run=["./main"],
        test_seconds=2,
    ),
}
