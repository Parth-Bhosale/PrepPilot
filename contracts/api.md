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
| `RUN#<runId>` | `runId`, `status`, `source`, `language`, `code`, `testSet`, `tests`, `compileError?`, `createdAt` | Realtime or agent creates it, worker finishes it |

The table needs a stream with `NEW_AND_OLD_IMAGES`.
`runId` is `<13 digit ms>-<8 hex>`, so runs sort by time.

## Running code (Aditya to confirm)

SQS body: `{runId, sessionId, questionId, language, code, testSet, source}`, where `source` is `candidate` or `agent`.

The worker updates `RUN#<runId>` to `COMPLETE` or `FAILED` with `tests`:

```json
[
  {"id": "v1", "hidden": false, "status": "PASS", "runtimeMs": 21, "memoryKb": 9100, "input": "4 9", "expected": "0 1", "actual": "0 1"},
  {"id": "h1", "hidden": true, "status": "FAIL", "category": "large input"}
]
```

`status` is `PASS`, `FAIL`, `TIMEOUT` or `ERROR`. A test without `hidden: false` is treated as hidden,
and only its id, status and category reach the browser.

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
