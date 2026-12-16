# PrepPilot

Practise coding interviews with an AI interviewer that follows your code, asks questions and gives
hints without giving away the answer.

## Run it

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
| `contracts/` | Messages and data shared by everyone. **Read this first** | All |
| `frontend/` | React and Monaco app | Parth |
| `backend/` | WebSocket Lambdas (Python) and tests | Parth |
| `infra/` | One stack per part (realtime, runner, ...) and an example to copy | Each owner; conventions Aditya |
| `runner/` | Code runner: sandbox, test harness, worker image | Aditya |
| `questions/` | Question generator, bank, Session Manager REST API and Scoring | Pragya |
| `agent/` | Interviewer agent: chat, hint tools, leak prevention and the red team suite | Riddhi |
| `mock-server/` | Local stand-in for the rest of the system | Parth |
| `docs/` | Architecture, development flow, infrastructure conventions | All |

How the parts fit together: [docs/architecture.md](docs/architecture.md).

## Working together

1. Read [contracts/api.md](contracts/api.md). It is a draft: comment on anything that does not fit your part.
2. Work on a branch and open a pull request. Do not push to `main` directly.
3. Never commit AWS keys or `.env` files.

Tests, deployment and review pairs are in [docs/DEVELOPMENT_FLOW.md](docs/DEVELOPMENT_FLOW.md).
Stacks, passing values between them and IAM rules are in [docs/INFRA.md](docs/INFRA.md).
