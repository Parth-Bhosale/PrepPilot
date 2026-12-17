# Question pipeline, question bank and sessions (Pragya)

Code for the `interview-questions-dev` stack ([infra/questions.yaml](../infra/questions.yaml)).
The data it reads and writes is in [contracts/api.md](../contracts/api.md), "Team table".

| Path | What |
|---|---|
| `src/sessions_api.py` | Session Manager: `POST /sessions`, `POST /sessions/{id}/end`, `GET /sessions/{id}/report`, and the scheduled end |
| `src/scoring.py` | Scoring tasks: final run of the last code, then the five scores, the report in S3 and the score in DynamoDB |
| `statemachines/scoring.asl.json` | Final run → wait for the worker (up to 3 minutes) → score; marks the report failed if it cannot |
| `src/generator.py` | Generate state: asks Claude for one question as strict JSON, then checks it |
| `src/pipeline.py` | Store, failure and seed-planning tasks of the state machines |
| `src/common/bank.py` | The bank: store a question, pick an unseen one, start a refill |
| `src/common/sessions.py` | Start a session's question and its clock, end a session |
| `src/common/llm.py` | Claude on Amazon Bedrock (structured outputs, refusal fallback) |
| `statemachines/question.asl.json` | Generate → validate on the runner (task token) → store, 3 attempts |
| `statemachines/seed.asl.json` | Map over the pairs that need questions, one question run each |

## How a question is made

1. **Generate.** Claude writes the statement, examples, a Python reference solution and 8 to 20 tests, 6 or more
   of them hidden and each hidden one tagged with a category. The schema forces valid JSON, and `generator.check`
   rejects anything that breaks a rule (missing Input/Output sections, too few hidden tests, no category, too big).
   Inputs are capped at 300 values in the prompt: asked for more, the model wrote the count but not the values.
2. **Validate.** The state sends the reference solution and tests to the runner's validation queue and waits for
   the task token (with `fill`). The visible tests are the statement's examples, so the reference must print their
   expected output exactly. For hidden tests the reference solution's own answer replaces the model's hand-worked
   one; a crash, timeout or empty answer still fails. A wrong hand-worked answer to a large hidden test is the most
   likely reason 2 of the first 4 deployed generations failed.
3. **Retry.** Any failure goes back to step 1 with the reason, up to 3 attempts.
4. **Store.** The question goes into the bank with the reference runtimes (for the efficiency score). If a
   session was waiting for it, it starts there and the page gets `question_ready`.

## Run the tests

```bash
python3 -m venv .venv && .venv/bin/pip install -r questions/requirements-dev.txt
cd questions && ../.venv/bin/python -m pytest -q
cfn-lint infra/questions.yaml
```

The tests use moto for AWS and a stub for the model, so they need no credentials and cost nothing.

## Deploy

The first deploy creates the team table. The pipeline stays off until the runner stack is deployed and its
queue is passed in (see the deploy order in [docs/INFRA.md](../docs/INFRA.md)).

```bash
sam build -t infra/questions.yaml
sam deploy --guided --stack-name interview-questions-dev --tags project=preppilot owner=pragya \
  --capabilities CAPABILITY_IAM
```

Parameters: `ValidationQueueUrl`, `ValidationQueueArn`, `RunQueueUrl` and `RunQueueArn` from the runner stack;
`PushEndpoint`, `ConnectionsTableName` and `UserPoolArn` from the realtime stack; `AllowedOrigins` is
`http://localhost:5173,<SiteUrl of the realtime stack>`. Each one left empty turns its feature off.
The `ApiUrl` output is the frontend's `VITE_REST_URL`. `ModelId` defaults to `anthropic.claude-opus-5-5`; the account
needs access to it in the Bedrock console. An account that gets "not available for this account" can use
`ModelId=us.anthropic.claude-opus-4-6-v1 GenerationEffort=low` instead, after submitting Anthropic's use case form once.

## How a session is scored

Ending a session (the End button, the timer, or the scheduler at `endsAt`) starts the scoring state machine:

1. **Final run.** The last saved code runs against every test, visible and hidden (`RUN#` with `source: "final"`).
2. **Scores**, each 0 to 100: correctness is the share of tests passed; efficiency compares each passed test's
   runtime with the reference solution's (full marks up to 1.5 times, none at 10 times; Java gets 300 ms for the
   JVM); hint usage loses 15, 25 or 35 per nudge, concept or approach hint; code quality and communication are
   graded by Claude against the rubric in `scoring.py`, from the code and the chat.
3. **Report.** `overall` weighs them 35/15/10/20/20. The full report (with snapshots and chat for the replay page)
   goes to `s3://<ReportsBucketName>/reports/<sessionId>.json`, the final code to `code/<sessionId>/`, and the
   scores to the session's `REPORT` item and the user's `SCORE#` history.

## Seed the bank

Fill every topic and difficulty to 5 questions (90 questions, each one or more model calls):

```bash
aws stepfunctions start-execution --state-machine-arn <SeedMachineArn output> --input '{}'
```

Try `{"perPair": 1}` first to check the setup cheaply. Running it again only adds what is missing.

## Look after the live bank

`questions/tools/bank_admin.py` works on the deployed stack (`--stack`, default `interview-questions-dev`):

```bash
python3 questions/tools/bank_admin.py counts                # questions per topic and difficulty
python3 questions/tools/bank_admin.py audit                 # questions whose tests break today's rules
python3 questions/tools/bank_admin.py retire --title "Triple Balance" --reason "h9 and h10 list fewer values than they announce"
python3 questions/tools/bank_admin.py top-up --per-pair 3   # fill every pair to 3; only adds what is missing
```

- `retire` removes the question's bank index item, so no new session gets it, and starts one replacement for
  the same topic and difficulty (`--no-replace` to skip). Its `META` (marked `retired`) and `TESTS` stay, so a
  session that already has it can still be scored.
- `counts` and `audit` only read: `cloudformation:DescribeStacks`, and `dynamodb:Query` and `GetItem` on the team
  table. `retire` also needs `UpdateItem`, `DeleteItem` and `states:StartExecution` on the question machine;
  `top-up` needs `states:StartExecution` on the seed machine.
- New questions use the model, which shares a daily token limit with the interviewer and scoring, so top up
  well before a demo, a few pairs at a time if the limit is tight.
