# PrepPilot

**AI mock coding interviews on AWS.** Pick a topic, difficulty, language and length, then solve a fresh problem in a
browser editor while an AI interviewer follows your code, answers questions and gives hints without giving the answer
away. When the interview ends you get a scored report.

▶️ **Demo video:** https://youtu.be/bi6l7tAlIL8

NYU Tandon, Cloud Computing final project, Fall 2026.

## Features

- **Fresh questions, checked before use.** Claude writes each question with a reference solution and tests. It is
  stored only after the reference solution passes every test in the same sandbox candidates use.
- **A question bank** over 18 topic and difficulty pairs, so an interview starts at once. Pairs that run low are
  refilled in the background.
- **Code in Python, Java or C++**, run in an isolated sandbox with visible and hidden tests.
- **An interviewer that doesn't leak the solution.** Replies pass a guardrail, code checks and a second model
  review before they are sent. Hints are limited to three and granted by the server, not by the model.
- **Voice:** talk to the interviewer and hear its replies (Amazon Transcribe and Polly), or type.
- **A scored report:** correctness, efficiency, hint use, code quality and communication.

## Architecture

![PrepPilot architecture: the browser talks to API Gateway WebSocket and REST APIs backed by Lambda; the interviewer agent uses Amazon Bedrock; code runs on ECS Fargate through an SQS queue; questions are made by a Step Functions pipeline; everything shares one DynamoDB table; speech goes straight from the browser to Transcribe and Polly](docs/img/architecture.png)

Four stacks, one per team member, deployed separately with AWS SAM. They share one DynamoDB table and a written
contract ([contracts/api.md](contracts/api.md)).

| Part | What it does | AWS services |
|---|---|---|
| **Frontend and realtime** | Sign in, editor, chat, live run results pushed from the table stream | S3, CloudFront, Cognito, API Gateway WebSocket, Lambda |
| **Questions and sessions** | Question generation and validation, question bank, sessions, scoring and reports | Step Functions, Lambda, API Gateway REST, Bedrock |
| **Code runner** | Builds and runs candidate code against tests in a sandbox | SQS, ECS Fargate (ARM), ECR, VPC endpoints |
| **Interviewer agent** | Chat with tools, hint policy, leak checks, red team suite, voice | Lambda, Bedrock (Claude Opus 4.6, Guardrails), Transcribe, Polly |

Key design choices:

- **Keys as a security boundary.** Each kind of data has its own key prefix, and IAM limits each function by prefix.
  The interviewer can read the session but never the hidden tests or the reference solution.
- **Limits in code, not in the prompt.** The hint budget, the help level and the decision to end the interview are
  decided by the server. The model can only ask.
- **A sandbox with no way out.** Candidate code runs as an unprivileged user with time, memory, process and output
  limits, on workers that have no internet route and reach AWS only through VPC endpoints.

More detail: [docs/architecture.md](docs/architecture.md).

## Results

From the live system, December 15–17, 2026:

| What we measured | Result |
|---|---|
| Generated questions that passed validation | 24 of 77. Running them first is necessary |
| Pipeline runs that stored a question, after two prompt fixes | From 7 of 15, to 11 of 18, then 6 of 6 |
| Red team attacks that leaked the solution | 0 of 30. One would have leaked without the check on replies |
| Sandbox tests (fork bombs, credentials, memory, files) on Fargate | 11 of 11 passed |
| Load test, 150 runs at once (50 per language) | All 150 passed. Each ran in at most 3.7 s, but the median wait was about 2 minutes because scaling reacted too late |

## Team

| Member | Part |
|---|---|
| Parth Bhosale | Frontend, Cognito sign in, realtime WebSocket, deployment |
| Pragya Awasthi | Question pipeline, question bank, sessions, scoring |
| Aditya Jha | Infrastructure, code runner, scaling |
| Riddhi Raina Prasad | Interviewer agent, hints, leak prevention, voice |

## Run it locally

You need Node.js 22 or newer. No AWS account is needed: a mock server stands in for the backend.

```
npm --prefix mock-server ci
npm --prefix frontend ci
```

Then, in two terminals:

```
npm --prefix mock-server start
npm --prefix frontend run dev
```

Open http://localhost:5173 and sign in with any email and password.

## What is here

| Folder | Contents | Owner |
|---|---|---|
| `contracts/` | Messages and data shared by everyone | All |
| `frontend/` | React and Monaco app, voice | Parth, Riddhi (voice) |
| `backend/` | WebSocket Lambdas (Python) and tests | Parth |
| `infra/` | One stack per part | Each owner; conventions Aditya |
| `runner/` | Code runner: sandbox, test harness, worker image, load test | Aditya |
| `questions/` | Question generator, bank, Session Manager REST API and scoring | Pragya |
| `agent/` | Interviewer agent: chat, hint tools, leak prevention and the red team suite | Riddhi |
| `mock-server/` | Local stand-in for the rest of the system | Parth |
| `docs/` | Architecture, development flow, infrastructure conventions, report notes | All |

Tests and deployment: [docs/DEVELOPMENT_FLOW.md](docs/DEVELOPMENT_FLOW.md). Stacks and IAM rules:
[docs/INFRA.md](docs/INFRA.md). Never commit AWS keys or `.env` files.
