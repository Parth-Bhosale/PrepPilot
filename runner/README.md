# Code runner

Builds candidate code and runs it on a question's tests, as described in
[contracts/api.md](../contracts/api.md) ("Running code"). This folder is the core only: the SQS worker
and the AWS stack come in the next pull request.

| File | What it does |
|---|---|
| `languages.py` | Build and run commands and limits per language |
| `sandbox.py` | Runs one process as the `sandbox` user with CPU, memory, file, process and time limits |
| `harness.py` | Builds once, runs each test, compares output, shapes results (hidden tests keep no data), validation reply |
| `local.py` | Runs one job from a JSON file, no AWS needed |
| `examples/` | Two sum in Python, Java and C++ |
| `Dockerfile` | Worker image with Python 3.12, Java 21 and g++ |

## Try a question or a solution

From the repository root, with Python 3.9 or newer (and `javac` or `g++` for those languages):

```
python3 -m runner.local runner/examples/two_sum/python.json
python3 -m runner.local --validate runner/examples/two_sum/python.json
```

`--validate` prints what Step Functions would receive for a reference solution. On your own machine the code runs
as you, so only run code you trust; use the image for anything else:

```
docker build -t preppilot-runner runner
docker run --rm --network none -v "$PWD/runner/examples:/jobs:ro" preppilot-runner python3 -m runner.local /jobs/two_sum/java.json
```

## Test

```
docker build --target test -t preppilot-runner-test runner
docker run --rm --network none preppilot-runner-test
```

This runs everything, including the attacks in `tests/test_sandbox.py` (fork bomb, memory, CPU, leftover
processes, reading the AWS credentials or other tests' inputs, writing files). Outside the image those are
skipped, and `python3 -m pytest -q runner/tests` runs the rest.

## How the sandbox holds

- The worker is root only to start each process as the `sandbox` user (uid 2000). That user cannot read the
  worker's environment, which holds the AWS credentials address, or the folder with test inputs.
- Limits per process: CPU time, address space (256 MB; Java uses `-Xmx256m` instead), file size (stops huge
  output), 128 open files, 64 processes (256 for Java), no core files, and `no_new_privs`.
- Wall clock timeout kills the process group, then every process left by the sandbox user.
- After the build the work folder belongs to root, so tests cannot write to it.
- No network: on AWS the tasks sit in private subnets with no internet route (next pull request).
  Fargate allows no privileged mode, so there is no nsjail or seccomp.
