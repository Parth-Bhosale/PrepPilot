# Browser contract (draft)

Owners: Parth and Riddhi (WebSocket), Pragya (REST, stored items), Aditya (run request and result).
Items marked **NEW** are not in the team plan and need the team's agreement.
The TypeScript copy is `frontend/src/types.ts`.

All times are Unix milliseconds. Languages are `python`, `java`, `cpp`.

## Connecting

`wss://<api>/prod?sessionId=<id>` with subprotocols `["interview.v1", "<Cognito ID token>"]`.

The session must exist and belong to the signed-in user. After that, the server takes the user
and session from the connection, so messages never carry a `sessionId`.

## Browser to server

Every message has an `action`. `code` is at most 24 KB, because API Gateway limits a frame to 32 KB.

| action | Fields | Notes |
|---|---|---|
| `chat` | `text`, `language`, `code`, `clientTime` | **NEW:** carries the current code, so the agent never reads a stale snapshot |
| `code_snapshot` | `language`, `code`, `clientTime` | After 1.5 s without typing, or every 10 s while typing |
| `run` | `language`, `code`, `clientTime`, `testSet` | `testSet` is `visible` or `all`; the Run button sends `all` |
| `sync` | | **NEW:** asks for `session_state`; sent on every connect |
| `ping` | | **NEW:** every 4 minutes; API Gateway drops sockets idle for 10 |

## Server to browser

| type | Fields | Sent by |
|---|---|---|
| `question_ready` | `question`, `endsAt` | Pragya |
| `agent_message` | `messageId`, `role: "interviewer"`, `text`, `createdAt` | Riddhi |
| `hint_used` | `used`, `limit`, `level` (`nudge`, `concept`, `approach`) | Riddhi |
| `session_ended` | `reason` | Pragya |
| `run_queued` | `runId` | Parth. **NEW** |
| `run_result` | `runId`, `status`, `source`, `tests`, `compileError?` | Parth, from the DynamoDB stream. **NEW sender** |
| `session_state` | `serverTime`, `status`, `language`, `endsAt`, `question`, `chat`, `code`, `hints`, `pendingRunId`, `lastRun` | Parth. **NEW** |
| `error` | `action`, `code`, `message` | Parth. **NEW** |
| `pong` | | Parth. **NEW** |

Send with `push_to_session(session_id, message)` from `backend/src/realtime/push.py`.
Save to DynamoDB **before** pushing. A push can be missed; `sync` reads the table.

## Stored items the realtime code relies on (Pragya to confirm)

One table with `PK` and `SK`. `PK` is `SESSION#<sessionId>`.

| SK | Fields | Written by |
|---|---|---|
| `META` | `userId`, `status` (`GENERATING`, `ACTIVE`, `ENDED`), `language`, `questionId`, `endsAt`, `hintsUsed`, `hintLimit` | Session Manager; agent updates `hintsUsed` |
| `QUESTION` | `questionId`, `title`, `statement`, `constraints`, `examples`, `topic`, `difficulty`, `starterCode?` | Session Manager |
| `CODE` | `language`, `code`, `clientTime`, `savedAt` | Realtime |
| `SNAPSHOT#<ms>` | same as `CODE` | Realtime |
| `CHAT#<ms>#<messageId>` | `messageId`, `role`, `text`, `createdAt` | Realtime (candidate), agent (interviewer) |
| `RUN#<runId>` | `runId`, `status`, `source`, `language`, `code`, `testSet`, `tests`, `compileError?`, `error?`, `createdAt`, `startedAt?`, `finishedAt?` | Realtime or agent creates it, worker finishes it |

The table needs a stream with `NEW_AND_OLD_IMAGES`.
`runId` is `<13 digit ms>-<8 hex>`, so runs sort by time.

## Running code (Aditya)

### How code runs

Every test gives `input` on stdin. It passes when stdout equals `expected` after trailing spaces are
removed from each line and trailing blank lines are dropped.

| Language | Build | Run |
|---|---|---|
| `python` | none | `python3 -I main.py` (Python 3.12) |
| `java` | `javac Main.java` (Java 21). **The class must be `Main`**, so `starterCode` uses it | `java -Xmx256m -Xss64m -XX:+UseSerialGC Main` |
| `cpp` | `g++ -O2 -std=c++17 main.cpp` | `./main` |

| Limit | Value |
|---|---|
| Build | 10 s |
| Each test | 2 s (`python`, `cpp`), 4 s (`java`) |
| Memory | 256 MB |
| Output kept per test | 64 KB; more fails the test |
| Whole run | 30 s; tests not reached are `TIMEOUT` |

Candidate code has no network access and cannot see the worker's AWS credentials.

### Run queue: candidate and agent runs

SQS body: `{runId, sessionId, questionId, language, code, testSet, source}`, where `source` is `candidate` or `agent`.
`testSet: "visible"` runs only the visible tests; `"all"` runs every test.

The worker moves `RUN#<runId>` through these states:

| `status` | When | Fields the worker adds |
|---|---|---|
| `QUEUED` | Created by realtime or the agent | |
| `RUNNING` | The worker picks it up, only if it is still `QUEUED` | `startedAt` |
| `COMPLETE` | The code built and the tests ran; some may have failed | `tests`, `finishedAt` |
| `FAILED` | The code did not build (`compileError`, at most 4 KB) or the worker could not run it (`error`, a short message) | `compileError?`, `error?`, `finishedAt` |

A message for a run that is no longer `QUEUED` is dropped, so a redelivered message never runs twice.
After 3 failed attempts the run is marked `FAILED` rather than left `QUEUED`, so the page never waits forever.
**NEW:** `RUNNING`, `startedAt`, `finishedAt` and `error`. `run_stream.py` ignores `RUNNING`, and `error` stays on
the server (the page already says "Your code could not be run").

`tests`:

```json
[
  {"id": "v1", "hidden": false, "status": "PASS", "runtimeMs": 21, "memoryKb": 9100, "input": "4 9", "expected": "0 1", "actual": "0 1"},
  {"id": "h1", "hidden": true, "status": "FAIL", "category": "large input", "runtimeMs": 340, "memoryKb": 52000}
]
```

`status` is `PASS`, `FAIL` (wrong output), `TIMEOUT` (time limit) or `ERROR` (crash, non-zero exit or memory limit).

- Visible tests carry `input`, `expected` and `actual` (each cut to 1 KB) and `stderr?` (cut to 2 KB).
- Hidden tests carry only `id`, `status`, `category`, `runtimeMs` and `memoryKb`. **Their input, expected and
  actual output are never written anywhere**, so the agent's tools and the logs cannot leak them either.
- A test without `hidden: false` is treated as hidden, and only its id, status and category reach the browser.
- `runtimeMs` and `memoryKb` (peak) are for the efficiency score.

### Where tests are kept (Pragya to confirm) **NEW**

The worker loads a question's tests by `questionId` from the team table:

| PK | SK | Fields |
|---|---|---|
| `QUESTION#<questionId>` | `TESTS` | `tests: [{id, input, expected, hidden, category?}]` |

Only the worker's role may read this item. Every hidden test has a `category`, for example `empty input` or `large input`.
At most 20 tests per question, and all of them together at most 200 KB, so they also fit in one validation message.

### Validating a question **NEW**

Step Functions sends the reference solution to a **separate validation queue** with
`arn:aws:states:::sqs:sendMessage.waitForTaskToken`. The worker takes it only when the run queue is empty, so filling
the bank never delays a candidate. The question is not saved yet, so its tests travel in the message:

```json
{"kind": "validate", "taskToken": "...", "language": "python", "code": "<reference solution>",
 "tests": [{"id": "v1", "input": "4 9\n2 7 11 15", "expected": "0 1", "hidden": false}]}
```

- Every test passes: `SendTaskSuccess` with `{"passed": true, "tests": [{"id", "status", "runtimeMs", "memoryKb"}]}`.
  Store these reference runtimes with the question, so Scoring can compare the candidate's speed with the reference.
- Anything else: `SendTaskFailure` with `error: "ReferenceFailed"` (a test failed, timed out or crashed) or
  `error: "BuildFailed"`, and a `cause` naming the first bad test. The state machine retries generation.
- The worker sends no heartbeats; set `TimeoutSeconds: 120` on the state.

## Agent (Riddhi to confirm)

Invoked asynchronously with `{sessionId, messageId}`. The candidate's message and code are already saved.
For `run_tests`, create the `RUN#` item and queue it as above. Do not push `run_result`; the stream does that.

## REST (Pragya to confirm)

`Authorization` holds the Cognito **ID token**. CORS must allow the CloudFront URL and `http://localhost:5173`.

| Call | Body | Response |
|---|---|---|
| `POST /sessions` | `topic`, `difficulty`, `language`, `durationMinutes` | `{sessionId, status}` |
| `POST /sessions/{id}/end` | | `200`; safe to call twice |
| `GET /sessions/{id}/report` | | `{status: "SCORING"}` or the `READY` report in `types.ts` |

The replay page needs `snapshots: [{at, code}]`, `chat` and `startedAt` in the report.
Errors are `{"message": "..."}`.
