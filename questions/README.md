# Question pipeline, question bank and sessions (Pragya)

Code for the `interview-questions-dev` stack ([infra/questions.yaml](../infra/questions.yaml)).
The data it reads and writes is in [contracts/api.md](../contracts/api.md), "Team table".

| Path | What |
|---|---|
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
2. **Validate.** The state sends the reference solution and tests to the runner's validation queue and waits for
   the task token. Every expected output must match what the reference prints.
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

Parameters: `ValidationQueueUrl` and `ValidationQueueArn` from the runner stack, `PushEndpoint` and
`ConnectionsTableName` from the realtime stack. `ModelId` defaults to `anthropic.claude-opus-5-5`; the account
needs access to it in the Bedrock console.

## Seed the bank

Fill every topic and difficulty to 5 questions (90 questions, each one or more model calls):

```bash
aws stepfunctions start-execution --state-machine-arn <SeedMachineArn output> --input '{}'
```

Try `{"perPair": 1}` first to check the setup cheaply. Running it again only adds what is missing.
