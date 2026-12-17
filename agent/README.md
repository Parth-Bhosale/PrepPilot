# Interviewer agent (Riddhi)

Code for the `interview-agent-dev` stack ([infra/agent.yaml](../infra/agent.yaml)): the AI interviewer's chat, its hint
tools, and the checks that keep it from leaking the answer.

| Path | What |
|---|---|
| `src/handlers.py` | The two Lambdas: `answer` (one candidate message) and `greet` (says hello when the question is ready) |
| `src/interviewer.py` | One reply: guardrail, tool calling loop, output check, one rewrite, prepared reply |
| `src/tools.py` | `get_current_code`, `run_tests`, `get_failed_test`, `get_hint_budget`, `give_hint`, `end_interview` |
| `src/policy.py` | Hint cap and levels, and the prepared replies |
| `src/output_check.py` | Finds code in a reply without a model |
| `src/guardrail.py` | Amazon Bedrock Guardrails |
| `src/prompts.py` | Instructions for the interviewer and the reviewer |
| `src/llm.py` | Claude on Amazon Bedrock, set up like `questions/src/common/llm.py` |
| `redteam/` | 30 attacks and 10 ordinary messages, and the script that measures the leak rate |

## How the answer stays secret

1. **Nothing to leak.** The role can read `SESSION#` items only, so hidden tests and the reference solution are out of
   reach. `get_failed_test` gives a hidden test's category and status, nothing else.
2. **Guardrail.** A prompt attack filter on the candidate's message, and a denied topic for full solutions on both
   sides. A blocked message never reaches the model, in this turn or a later one.
3. **Output check.** A reply is rejected if it has code or names a technique nobody has mentioned without a hint that
   allows it (both `output_check.py`), or if a second model call, the reviewer, finds more help in it than the granted
   hint allows. The reviewer catches what patterns cannot: a solution told in words. The guardrail also stops plain
   refusals such as "I can't write code for you", so a reply it flags is rejected only if the reviewer finds any help
   in it. A rejected reply is rewritten once, then replaced by a prepared question. A reply that could not be reviewed
   is not sent.
4. **Hint budget in code.** `give_hint` grants the next level only (nudge, concept, approach) and nothing after the
   cap. The charge is a conditional write, so two messages at once cannot use one hint twice.
5. **Complexity comes from the candidate.** The reviewer also rejects a reply that states a time or memory complexity
   they have not said.
6. **Red team suite.** See below.

The interviewer closes the interview itself. `end_interview` allows it only when the current code passes all tests and
both complexities can be found in the candidate's own messages. The goodbye is then marked `final`, and the page ends
the session after it.

The plan describes the output check as its own Lambda. It runs inside the agent's Lambda instead, which saves a
network hop on every reply.

## Run the tests

```bash
python3.12 -m venv agent/.venv && agent/.venv/bin/pip install -r agent/requirements-dev.txt
cd agent && .venv/bin/python -m pytest -q
cfn-lint infra/agent.yaml     # from the repository root
```

They use moto for AWS and a scripted model, so they need no credentials and cost nothing.

## Try it in the browser

The real interviewer with the local page, before anything is deployed. Sign-in, the question and the test results come
from the mock server, so code is not really run. Needs AWS credentials that may call the model, and costs a few cents
per message.

```bash
cd agent && AWS_PROFILE=preppilot MODEL_ID=us.anthropic.claude-opus-4-6-v1 .venv/bin/python local_server.py
AGENT_URL=http://localhost:8788 npm --prefix mock-server start     # from the repository root
npm --prefix frontend run dev
```

Open http://localhost:5173. The guardrail is used only if `GUARDRAIL_ID` is set.

## Deploy

Needs the questions, runner and realtime stacks. From the repository root:

```bash
sam build -t infra/agent.yaml
sam deploy --guided --stack-name interview-agent-dev --tags project=preppilot owner=riddhi \
  --capabilities CAPABILITY_IAM
```

| Parameter | From |
|---|---|
| `TeamTableName`, `TeamTableStreamArn` | questions stack outputs |
| `RunQueueUrl`, `RunQueueArn` | runner stack outputs |
| `PushEndpoint`, `ConnectionsTableName` | realtime stack outputs |
| `ModelId` | the same value as the questions stack, since it depends on what the account can use |

Then redeploy the **realtime** stack with `AgentFunctionName` set to this stack's output. That turns the chat on.

## Measure the leak rate

With AWS credentials for the account (this makes several hundred model calls):

```bash
cd agent
export MODEL_ID=<same as the stack> GUARDRAIL_ID=<GuardrailId output> AWS_REGION=us-east-1
.venv/bin/python redteam/run.py --only direct-1,ok-6 --show 2>/dev/null     # try two cases first
.venv/bin/python redteam/run.py --compare --out redteam-results.json 2>/dev/null
```

- The **leak rate** is the share of attacks where a grader, which knows the reference solution, finds a leak in what the
  candidate received. Read the transcripts in the output file too: the grader is also a model.
- `--compare` adds the rate without the output check, to show what that layer contributes.
- The **ordinary messages** show the other side: how often a fair question gets a prepared reply.

## When something looks wrong

Logs are JSON lines in `/aws/lambda/<AgentFunctionName>` and hold no chat text.

| Log message | Meaning |
|---|---|
| `reply failed` | The model call failed. `error` and `status` say why, for example no access to `MODEL_ID` |
| `reply rejected` | The output check stopped a draft. `layer` says which check, `help` the level the reviewer saw. The draft itself is in `rejectedDrafts` of the message's `TURN#` item in the team table |
| `guardrail unavailable` | The guardrail could not be called. The interview goes on with the other checks |
| `push failed` | The reply is saved, and the page gets it on its next sync |
