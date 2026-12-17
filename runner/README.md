# Code runner

Builds candidate code and runs it on a question's tests, as described in
[contracts/api.md](../contracts/api.md) ("Running code"). The AWS stack is [infra/runner.yaml](../infra/runner.yaml).

| File | What it does |
|---|---|
| `languages.py` | Build and run commands and limits per language |
| `sandbox.py` | Runs one process as the `sandbox` user with CPU, memory, file, process and time limits |
| `harness.py` | Builds once, runs each test, compares output, shapes results (hidden tests keep no data), validation reply |
| `local.py` | Runs one job from a JSON file, no AWS needed |
| `worker.py` | SQS worker: runs first, validation when idle; writes `RUN#` items and answers Step Functions |
| `loadtest.py` | Queues many runs at once and times them; `--local` tries it without AWS |
| `loadtest_charts.py` | Turns a saved load test result into the report's charts and table |
| `samples.py` | The two sum example's tests and solutions, for the tests and the load test |
| `put_tests.py` | Stores a question's tests (`QUESTION#<id>` / `TESTS`) until the question pipeline does |
| `examples/` | Two sum in Python, Java and C++ |
| `Dockerfile` | Worker image with Python 3.12, Java 21 and g++ |

## Try a question or a solution

From the repository root, with Python 3.9 or newer (and `javac` or `g++` for those languages):

```
python3 -m runner.local runner/examples/two_sum/python.json
python3 -m runner.local --validate runner/examples/two_sum/python.json
```

`--validate` prints what Step Functions would receive for a reference solution (add `"fill": true` to the job to
take hidden answers from it, as the question pipeline does). On your own machine the code runs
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
- No network: on AWS the tasks sit in private subnets with no internet or NAT route, reach AWS only through
  VPC endpoints, and a DNS firewall answers only `amazonaws.com` names, so data cannot leave through DNS
  lookups either. Fargate allows no privileged mode, so there is no nsjail or seccomp.

## Deploy

Needs Docker, the AWS CLI and credentials for the team account. Run from the repository root.
**This creates billable resources:** about $37 a month for the VPC endpoints in one zone, plus about $9 for one warm worker.

```
STACK=interview-runner-dev REGION=us-east-1
TABLE=$(aws cloudformation describe-stacks --region $REGION --stack-name interview-questions-dev \
  --query "Stacks[0].Outputs[?OutputKey=='TeamTableName'].OutputValue" --output text)   # interview-team-dev
```

1. Network, queues and image repository, with no worker yet:

   ```
   aws cloudformation deploy --region $REGION --stack-name $STACK --template-file infra/runner.yaml \
     --capabilities CAPABILITY_IAM --parameter-overrides TeamTableName=$TABLE
   ```

2. Build and push the image (the workers run on ARM):

   ```
   REPO=$(aws cloudformation describe-stacks --region $REGION --stack-name $STACK \
     --query "Stacks[0].Outputs[?OutputKey=='RepositoryUri'].OutputValue" --output text)
   TAG=$(git rev-parse --short HEAD)
   aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin ${REPO%%/*}
   docker build --platform linux/arm64 -t $REPO:$TAG runner && docker push $REPO:$TAG
   ```

3. Start the worker: `aws cloudformation deploy` again as in step 1, with `--parameter-overrides ImageTag=$TAG`.
4. Connect the Run button: redeploy the realtime stack with `RunQueueName` set to this stack's `RunQueueName` output.
5. Give Parth's sample question its tests:
   `python3 -m runner.put_tests --region $REGION --table $TABLE --question sample runner/examples/two_sum/tests.json`

Outputs for the others: `RunQueueName` and `RunQueueArn` (Parth, and Riddhi's `run_tests`), `ValidationQueueUrl`
and `ValidationQueueArn` (Pragya's state machine). Worker logs are in the `LogGroupName` output.

### Update the image after a code change

Steps 2 and 3 only: build and push a new tag from the updated `main`, then point the stack at it. The
parameters you don't name keep their values; ECS replaces the workers one at a time, and a run that is in progress
finishes on the old worker.

```
git checkout main && git pull
TAG=$(git rev-parse --short HEAD)
aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin ${REPO%%/*}
docker build --platform linux/arm64 -t $REPO:$TAG runner && docker push $REPO:$TAG
aws cloudformation deploy --region $REGION --stack-name $STACK --template-file infra/runner.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides ImageTag=$TAG
aws ecs wait services-stable --region $REGION --cluster $(aws cloudformation describe-stacks --region $REGION \
  --stack-name $STACK --query "Stacks[0].Outputs[?OutputKey=='ClusterName'].OutputValue" --output text) \
  --services $(aws cloudformation describe-stacks --region $REGION --stack-name $STACK \
  --query "Stacks[0].Outputs[?OutputKey=='ServiceName'].OutputValue" --output text)
```

To stop all cost, delete the stack: `aws cloudformation delete-stack --region $REGION --stack-name $STACK`.

## Load test

Queues runs the way the Run button does (a `QUEUED` `RUN#` item, then an SQS message) using the two sum reference
solutions, waits for the results and reports, per language, the time from queue to start (wait), start to finish
(run) and queue to finish (total) at p50, p95 and max. On AWS it also records how many workers were running, to show
when scale-out happened.

```
python3 -m runner.loadtest --table $TABLE                       # 50 runs per language, all at once
python3 -m runner.loadtest --table $TABLE --runs 20 --spread 60 # 20 per language over a minute
python3 -m runner.loadtest --local --runs 5                     # no AWS (needs boto3 and moto)
```

- It prints a table and saves everything to `loadtest-<time>.json` (`--out` to choose) for the report. It exits
  with 1 if a run failed or didn't finish within `--timeout` (900 s).
- Run items go under a `SESSION#loadtest-...` key and are deleted afterwards (`--keep` keeps them). The tests are
  stored once under `QUESTION#loadtest-two-sum`.
- Your credentials need DynamoDB `PutItem`, `Query` and `BatchWriteItem` on the team table, `sqs:SendMessage` on
  the run queue, `ecs:DescribeServices` and `cloudformation:DescribeStacks`.
- `--local` is for trying the script: a stand-in queue and table with one worker on your machine. Its times are
  not the deployed system's, so don't put them in the report.
- For scale-out numbers, start from one idle worker (`WarmWorkers=1`, nothing queued for 10 minutes).

Charts for the report, from the saved JSON (needs matplotlib; it doesn't need AWS):

```
pip install -r runner/requirements-charts.txt
python3 -m runner.loadtest_charts loadtest-20261216-101500.json --out docs/report/img
```

- `<name>-latency.png`: per language, the median and the p95 run split into time waiting in the queue and time
  building and running the tests.
- `<name>-timeline.png`: every run's total time by when its result came back, above the running and wanted worker
  counts, so the wait drops as workers are added.
- `<name>-table.md`: the summary table for the report.

## Scaling

`WarmWorkers` (0 or 1) workers stay up when idle, and up to `MaxWorkers` (default 4) run when work backs up.

- **Out:** when a run or validation has waited over 30 s, one worker is added (two if it has waited over 2 minutes),
  at most once a minute. A new worker takes about 1 to 2 minutes to start, mostly pulling the 1 GB image.
- **In:** after both queues have been empty for 10 minutes, one worker is removed, every 5 minutes, down to
  `WarmWorkers`. A stopped worker finishes the job in hand first.
- With `WarmWorkers=0` nothing runs while idle (saves about $9 a month), and the first run after a quiet spell waits
  about 2 minutes. The endpoints still cost money.

## Alarms and dashboard

Set `AlarmEmail` to get alarm emails (confirm the subscription email AWS sends); more people can subscribe to the
`AlarmTopicArn` output. The `DashboardUrl` output shows the queues, run times (p50/p95), worker CPU and memory, and problems.

| Alarm | Fires when | Usually means |
|---|---|---|
| Dead letter | A message reaches a dead-letter queue | A worker crashed on it 5 times (not a candidate's bad code, which the worker handles) |
| Runs waiting | A run has waited over 2 minutes, twice in a row | No worker is running, scaling is stuck, or `MaxWorkers` is too low |
| Worker errors | 3 or more `ERROR` log lines in 5 minutes | Look in the `LogGroupName` log group |

Run times come from the worker's `job done` log lines (receive to result), so they need no extra code.
