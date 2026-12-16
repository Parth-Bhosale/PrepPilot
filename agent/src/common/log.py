"""JSON log lines (docs/INFRA.md). Never log code, tests, solutions, chat text or tokens."""
import json
import sys
import time


def log(level, message, **fields):
    line = {"level": level, "message": message, "time": int(time.time() * 1000), **fields}
    print(json.dumps(line, default=str), file=sys.stdout, flush=True)
