"""Run one job without AWS, for trying questions and solutions.

    python3 -m runner.local runner/examples/two_sum/python.json
    python3 -m runner.local --validate job.json     # the reply Step Functions would get
    python3 -m runner.local - < job.json            # job from stdin

A job is {"language", "code" or "codeFile", "tests" or "testsFile", "testSet"?}, where tests are
[{id, input, expected, hidden, category?}]. codeFile and testsFile are relative to the job file.

Outside the worker image your code runs as you, without the sandbox user.
Use the image (see runner/README.md) for code you did not write.
"""
import argparse
import json
import os
import sys

from .harness import BadJob, run_job, validation_reply


def load(path):
    if path == "-":
        return json.load(sys.stdin), os.getcwd()
    with open(path, encoding="utf-8") as f:
        return json.load(f), os.path.dirname(os.path.abspath(path))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m runner.local", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("job", help="job JSON file, or - for stdin")
    parser.add_argument("--validate", action="store_true", help="print the Step Functions reply instead")
    args = parser.parse_args(argv)

    job, base = load(args.job)
    code = job.get("code")
    if code is None and job.get("codeFile"):
        with open(os.path.join(base, job["codeFile"]), encoding="utf-8") as f:
            code = f.read()
    tests = job.get("tests")
    if tests is None and job.get("testsFile"):
        with open(os.path.join(base, job["testsFile"]), encoding="utf-8") as f:
            tests = json.load(f)
    if not os.environ.get("RUNNER_SANDBOX_USER"):
        print("Note: running without the sandbox user, so the code runs as you.", file=sys.stderr)
    try:
        result = run_job(job.get("language"), code, tests, job.get("testSet", "all"), outputs=args.validate)
    except BadJob as error:
        sys.exit(f"Bad job: {error}")
    reply = validation_reply(result, fill=job.get("fill") is True, tests=tests) if args.validate else result
    print(json.dumps(reply, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
