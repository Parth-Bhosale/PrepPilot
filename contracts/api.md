# Browser contract (draft)

Owners: Parth and Riddhi (WebSocket), Pragya (REST, team table), Aditya (run request and result).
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
| `agent_message` | `messageId`, `role: "interviewer"`, `text`, `createdAt`, `final?` | Riddhi |
| `hint_used` | `used`, `limit`, `level` (`nudge`, `concept`, `approach`) | Riddhi |
| `session_ended` | `reason` | Pragya |
| `run_queued` | `runId` | Parth. **NEW** |
| `run_result` | `runId`, `status`, `source`, `tests`, `compileError?` | Parth, from the DynamoDB stream. **NEW sender** |
| `session_state` | `serverTime`, `status`, `language`, `endsAt`, `question`, `chat`, `code`, `hints`, `pendingRunId`, `lastRun` | Parth. **NEW** |
| `error` | `action`, `code`, `message` | Parth. **NEW** |
| `pong` | | Parth. **NEW** |

Send with `push_to_session(session_id, message)` from `backend/src/realtime/push.py`.
Save to DynamoDB **before** pushing. A push can be missed; `sync` reads the table.

## Team table (Pragya)

One DynamoDB table, `interview-team-<env>`, with string keys `PK` and `SK`, a stream with `NEW_AND_OLD_IMAGES`,
point-in-time recovery, and TTL on `expiresAt`. It is created by `infra/questions.yaml`.
IAM can only limit a role by partition key, so each kind of data has its own `PK` prefix (see `docs/INFRA.md`).

### Sessions: `PK = SESSION#<sessionId>`

`sessionId` is a random UUID.

| SK | Fields | Written by |
|---|---|---|
| `META` | `userId`, `status`, `topic`, `difficulty`, `language`, `durationMinutes`, `questionId?`, `createdAt`, `startedAt?`, `endsAt?`, `endedAt?`, `endReason?`, `hintsUsed`, `hintLimit` | Session Manager; the agent updates `hintsUsed` |
| `QUESTION` | `questionId`, `title`, `statement`, `constraints`, `examples`, `topic`, `difficulty`, `starterCode` | Session Manager or the pipeline (browser-safe copy, no tests and no solution) |
| `CODE` | `language`, `code`, `clientTime`, `savedAt` | Realtime |
| `SNAPSHOT#<ms>` | same as `CODE` | Realtime |
| `CHAT#<ms>#<messageId>` | `messageId`, `role`, `text`, `createdAt` | Realtime (candidate), agent (interviewer) |
| `HINT#<ms>#<hintId>` | `hintId`, `level` (`nudge`, `concept`, `approach`), `createdAt` | Agent. **NEW:** Scoring weighs hints by level |
| `TURN#<messageId>` | `messageId`, `outcome` (`started`, `sent`, `rewritten`, `canned`, `input_blocked`, `error`, `skipped`), `tools`, `rejections`, `rejectedDrafts?` (`[{layer, text}]`), `hintLevel`, `ms`, `createdAt` | Agent. **NEW:** one per candidate message, so a repeated event is not answered twice, and a log of tool calls. `rejectedDrafts` are replies the output check stopped: they may give the answer away, so never send them to the browser or a model |
| `RUN#<runId>` | `runId`, `status`, `source`, `language`, `code`, `testSet`, `tests`, `compileError?`, `error?`, `createdAt`, `startedAt?`, `finishedAt?` | Realtime, agent or Scoring creates it, worker finishes it |
| `REPORT` | `status` (`SCORING`, `READY`, `FAILED`), `overall?`, `scores?`, `reportKey?`, `updatedAt` | Session Manager (`SCORING`), Scoring |

`status` in `META`:

| Status | Meaning | Fields set |
|---|---|---|
| `GENERATING` | The bank had no unseen question, so one is being generated. The timer has not started | `createdAt` |
| `ACTIVE` | The question is on screen and the clock runs | `questionId`, `startedAt`, `endsAt` |
| `ENDED` | Finished by the candidate, the timer, or a failed generation | `endedAt`, `endReason` |

`endReason` (also the `reason` of `session_ended`): `finished`, `time_up` or `generation_failed`.
`hintLimit` is 3. `RUN#` `source` is `candidate`, `agent` or `final` (the run Scoring makes of the last code).

### Question bank: `PK = QUESTION#<questionId>`

`questionId` is `<topic slug>-<difficulty>-<8 hex>`, for example `two-pointers-easy-3f9a1c2b`. Questions never change once stored.

| SK | Fields | Who reads it |
|---|---|---|
| `META` | everything in the session's `QUESTION` item, plus `referenceSolution` (Python), `referenceRuntimes` (`{testId: ms}`), `source` (`seed`, `refill`, `fallback`), `model`, `createdAt` | Question pipeline only |
| `TESTS` | `tests: [{id, input, expected, hidden, category?}]` | Worker and question pipeline only |

Every hidden test has a `category`. At most 20 tests per question, and all of them together at most 200 KB.

### Bank index: `PK = BANK#<topic slug>#<difficulty>`

| SK | Fields |
|---|---|
| `Q#<questionId>` | `questionId`, `createdAt` |
| `REFILL` | `expiresAt`. A lock, so only one refill runs for a pair at a time; it expires after 15 minutes |

Picking a question reads the pair's `Q#` items and the user's `SEEN#` items, so it never scans the table.

### Users: `PK = USER#<userId>`

`userId` is the Cognito `sub`.

| SK | Fields |
|---|---|
| `SEEN#<questionId>` | `sessionId`, `seenAt`. Written when a question is given to the user, so they never get it twice |
| `SCORE#<endedAt>#<sessionId>` | `topic`, `difficulty`, `overall`. History for a future progress page |

### Topics

The bank holds these topics. The slug is the name in lowercase with spaces as `-`.

| Topic | Slug |
|---|---|
| Arrays and hashing | `arrays-and-hashing` |
| Strings | `strings` |
| Two pointers | `two-pointers` |
| Trees | `trees` |
| Graphs | `graphs` |
| Dynamic programming | `dynamic-programming` |

Each topic has `easy`, `medium` and `hard`, so there are 18 pairs. Seeding fills each pair to 5 questions,
and a refill starts when a user has fewer than 2 unseen questions left in a pair.

### Generated question (generator output)

The generator returns this JSON, which is checked before it goes any further:

```json
{
  "title": "Pair with target sum",
  "statement": "Markdown. Ends with an Input section and an Output section describing stdin and stdout.",
  "constraints": ["2 <= n <= 10^5"],
  "examples": [{"input": "4 9\n2 7 11 15", "output": "0 1", "explanation": "2 + 7 = 9"}],
  "referenceSolution": "Python 3 that reads stdin and prints the answer",
  "tests": [
    {"id": "v1", "input": "4 9\n2 7 11 15", "expected": "0 1", "hidden": false},
    {"id": "h1", "input": "2 2\n1 1", "expected": "0 1", "hidden": true, "category": "smallest input"}
  ]
}
```

- 8 to 20 tests: 2 to 4 visible (ids `v1`...) and at least 6 hidden (ids `h1`...), at most 200 KB in all.
- Every hidden test has a `category`, such as `edge case`, `smallest input`, `large input`, `duplicates`,
  `negative numbers` or `no answer`. These are what the browser shows for a failed hidden test (feedback 2).
- Each answer must be unique, because the worker compares output exactly.
- `starterCode` is not generated. The pipeline adds a fixed template per language that reads stdin
  (Java uses `class Main`).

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

### Where tests are kept

The worker loads a question's tests from `QUESTION#<questionId>` / `TESTS` (see the team table above).
Only the worker's role and the question pipeline may read it.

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
- With `"fill": true` in the message, only the visible tests (the worked examples) must pass. A hidden test the
  reference solution answers differently still passes, and its entry in `tests` carries `"output"`: the reference
  solution's answer, which the question then keeps as `expected`. Each one is at most 16 KB, 48 KB in all. Errors,
  timeouts and empty answers still fail.
- A `ReferenceFailed` cause names the test, its input, the expected and printed output (300 bytes each) and the
  end of stderr, so the next generation attempt can avoid the mistake.
- The worker sends no heartbeats; set `TimeoutSeconds: 120` on the state.

## Agent (Riddhi)

Invoked asynchronously with `{sessionId, messageId}`. The candidate's message and code are already saved.
For `run_tests`, create the `RUN#` item and queue it as above. Do not push `run_result`; the stream does that.
For each hint, add `1` to `META.hintsUsed` (only while it is below `hintLimit`) and write a `HINT#` item with its `level`.

- The first hint of a session is a `nudge`, the second a `concept`, the third an `approach`. The count, the `HINT#`
  item and the reply are written in one transaction, then `agent_message` and `hint_used` are pushed, in that order.
- A hint is only charged when the reply really contains it. A reply that failed the output check costs nothing.
- **NEW:** when a session gets its `QUESTION` item, the agent stack writes and pushes a greeting as a normal
  interviewer message (`messageId` is `greeting-<sessionId>`). It reads the table's stream, so nobody has to call it.
- **NEW:** `final: true` on an interviewer message (pushed, stored and in `session_state`) marks the goodbye. The page lets
  it be heard, then calls `POST /sessions/{id}/end`. The agent may only send it when the current code passes all tests
  and the candidate has given the time and memory complexity.
- Replies are plain text. Backticks mark names and values. There is never a code block.
- A reply takes up to about 50 seconds. If something fails, the candidate is asked to send the message again.

## REST (Pragya)

`https://<rest api>/prod`. `Authorization` holds the Cognito **ID token**; the user is its `sub`.
CORS allows the CloudFront URL and `http://localhost:5173`. Errors are `{"message": "..."}`.

| Call | Body | Response |
|---|---|---|
| `POST /sessions` | `topic`, `difficulty`, `language`, `durationMinutes` | `201 {sessionId, status}` |
| `POST /sessions/{id}/end` | | `200 {status: "ENDED"}`; safe to call twice |
| `GET /sessions/{id}/report` | | `{status: "SCORING"}` or the `READY` report in `types.ts` |

`POST /sessions`:

- `topic` is one of the topics above, `difficulty` is `easy`, `medium` or `hard`, `language` is `python`, `java`
  or `cpp`, and `durationMinutes` is 20, 30, 45 or 60. Anything else is `400`.
- With an unseen question in the bank, the session starts `ACTIVE` with the `QUESTION` item written, and the
  timer starts now. The page then connects and gets it in `session_state`.
- Otherwise it starts `GENERATING`. When the question passes validation (usually 1 to 3 minutes), the pipeline
  writes it, sets `ACTIVE` with `startedAt` and `endsAt` from that moment, and pushes `question_ready`.
  If generation fails 3 times, the session ends with `session_ended` `{reason: "generation_failed"}`.

`POST /sessions/{id}/end` sets `ENDED` (`endReason: "finished"`), writes `REPORT` `{status: "SCORING"}`, then pushes
`session_ended` (so the report exists when the page opens it) and starts Scoring. The server also ends the session itself at `endsAt` plus 30 seconds
(`endReason: "time_up"`), in case the page was closed.

`GET /sessions/{id}/report`:

- `{status: "SCORING"}` while Scoring runs. It runs the last saved code against every test first, so this takes
  about 30 seconds to 2 minutes; poll every 3 seconds.
- `404` if the session belongs to someone else, or ended before it had a question.
- `500 {"message": ...}` if scoring failed.
- The `READY` report is the `Report` type in `types.ts`. It comes from S3 (`reports/<sessionId>.json`), so it can
  carry every snapshot. `scores` are 0 to 100:

| Score | From |
|---|---|
| `correctness` | Share of all tests (visible and hidden) the final run passed |
| `efficiency` | Runtime of each passed test against the reference solution's |
| `hintUsage` | 100, less 15 per `nudge`, 25 per `concept` and 35 per `approach` hint |
| `codeQuality` | Model graded against a rubric |
| `communication` | Model graded from the chat against a rubric |

`overall` is 35% correctness, 15% efficiency, 10% hint usage, 20% code quality and 20% communication.
