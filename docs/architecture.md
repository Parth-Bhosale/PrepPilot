# Architecture

How the parts of PrepPilot connect. Owners: Parth (frontend, realtime), Aditya (runner, infrastructure),
Pragya (question bank, pipeline, sessions, scoring), Riddhi (interviewer agent).
Messages and stored items are in [contracts/api.md](../contracts/api.md); stacks and permissions in [INFRA.md](INFRA.md).

## The whole system

```mermaid
flowchart LR
  subgraph Browser
    UI[React app<br/>Monaco editor]
  end

  subgraph Edge
    CF[CloudFront + S3<br/>static site]
    Cognito[Cognito<br/>user pool]
  end

  subgraph Sessions["Sessions and scoring (Pragya)"]
    REST[REST API<br/>Cognito authorizer]
    SM[Session Manager<br/>Lambda]
    Sched[EventBridge Scheduler<br/>end at endsAt]
    ScoreSF[Scoring<br/>Step Functions]
    Reports[(S3 reports<br/>and final code)]
  end

  subgraph Bank["Question pipeline (Pragya)"]
    QSF[Question pipeline<br/>Step Functions]
    Gen[Generator Lambda]
    Seed[Seed and refill<br/>Step Functions Map]
  end

  subgraph Realtime["Realtime (Parth)"]
    WS[WebSocket API]
    RT[Realtime Lambdas]
    Stream[Run results<br/>from the table stream]
  end

  subgraph Agent["Interviewer (Riddhi)"]
    AG[Agent Lambda<br/>tools, hint policy, output check]
    Greet[Greeter Lambda<br/>no model]
    Guard{{Bedrock Guardrail}}
  end

  subgraph Runner["Code runner (Aditya)"]
    RQ[[Run queue]]
    VQ[[Validation queue]]
    W[ECS Fargate workers<br/>sandboxed]
  end

  Bedrock{{Claude on<br/>Amazon Bedrock}}
  Table[(Team table<br/>DynamoDB)]

  UI -- sign in --> Cognito
  UI -- page --> CF
  UI -- "create / end / report" --> REST --> SM
  UI <-- "chat, code, run, sync" --> WS --> RT

  SM -- "1. pick unseen question" --> Table
  SM -- "2. bank empty: generate now" --> QSF
  SM -- "pair running low: refill" --> Seed
  SM -- end at endsAt --> Sched --> SM
  SM -- on end --> ScoreSF

  Seed -- one run per question --> QSF
  QSF -- generate --> Gen -- strict JSON --> Bedrock
  QSF -- "validate (task token)" --> VQ --> W
  QSF -- "store, then question_ready" --> Table
  QSF -. push .-> WS

  RT --> Table
  RT -- run --> RQ --> W
  RT -- candidate message --> AG
  AG --> Bedrock
  AG -- "check message and reply" --> Guard
  AG -. "agent_message, hint_used" .-> WS
  Table -- "stream: question ready" --> Greet -. greeting .-> WS
  AG -- run_tests --> RQ
  W -- results --> Table
  Table -- stream --> Stream -. run_result .-> WS

  ScoreSF -- final run --> RQ
  ScoreSF -- rubric grading --> Bedrock
  ScoreSF --> Reports
  ScoreSF -- score --> Table
  SM -- READY report --> Reports
```

What changed from the first diagram: questions now come from a **prepared bank** in DynamoDB. The Session Manager
reads the bank first and only generates on the spot when a topic and difficulty has nothing the user has not seen.
A pair running low triggers a background refill, which feeds the same pipeline.

## Starting a session

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser
  participant S as Session Manager
  participant T as Team table
  participant Q as Question pipeline
  participant R as Runner
  B->>S: POST /sessions {topic, difficulty, language, durationMinutes}
  S->>T: bank questions for the pair, minus the user's SEEN#
  alt an unseen question exists
    S->>T: META ACTIVE, QUESTION copy, SEEN#, endsAt
    S-->>B: {sessionId, status: ACTIVE}
    Note over S,Q: if fewer than 2 unseen are left, start a refill of 3
  else the pair is empty for this user
    S->>T: META GENERATING (clock not started)
    S->>Q: start {topic, difficulty, sessionId}
    S-->>B: {sessionId, status: GENERATING}
    Note over B: the page shows "generating"
    Q->>Q: Claude writes the question
    Q->>R: reference solution + tests (task token)
    R-->>Q: all tests pass, with runtimes
    Q->>T: store in bank, META ACTIVE, endsAt
    Q-->>B: question_ready {question, endsAt}
  end
```

## Making a question

```mermaid
stateDiagram-v2
  [*] --> Generate
  Generate --> Validate: valid JSON, rules met
  Generate --> CountFailure: rejected (InvalidQuestion, model error)
  Validate --> Store: reference passes the examples; hidden answers come from it
  Validate --> CountFailure: ReferenceFailed, BuildFailed, timeout
  CountFailure --> Generate: fewer than 3 attempts (with the reason)
  CountFailure --> GenerationFailed: 3 attempts
  Store --> [*]: in the bank; waiting session started
  GenerationFailed --> [*]: waiting session ended (generation_failed)
```

## Scoring

```mermaid
stateDiagram-v2
  [*] --> StartFinalRun: session ended
  StartFinalRun --> WaitForRun: last code queued against all tests
  StartFinalRun --> Score: no code
  WaitForRun --> CheckRun
  CheckRun --> WaitForRun: still running (up to 3 minutes)
  CheckRun --> Score: finished
  Score --> [*]: report in S3, REPORT READY
  Score --> MarkFailed: error after retries
  MarkFailed --> [*]
```

## Answering a chat message

```mermaid
flowchart TD
  M[Candidate message] --> G1{Guardrail:<br/>prompt attack or<br/>asks for the solution?}
  G1 -- yes --> P[Prepared answer]
  G1 -- no --> L[Claude with tools<br/>get_current_code, run_tests, get_failed_test,<br/>get_hint_budget, give_hint]
  L --> C1{Code, or a technique<br/>nobody has mentioned?}
  C1 -- no --> C2{Reviewer: more help<br/>than the hint allows?}
  C2 -- no --> C3{Guardrail flags it and the<br/>reviewer sees any help?}
  C3 -- no --> S[Save, charge the hint, push]
  C1 -- yes --> R{First try?}
  C2 -- yes --> R
  C3 -- yes --> R
  R -- "yes: stricter instructions" --> L
  R -- no --> N[Prepared question, no hint charged]
```

## Keeping hidden tests secret

- Hidden tests live only in `QUESTION#<id>` / `TESTS`. IAM (`dynamodb:LeadingKeys`) lets only the runner and this
  stack read `QUESTION#` items, so the agent cannot reveal them whatever it is asked.
- The session's `QUESTION` item is a copy of the public fields only; the reference solution never leaves `QUESTION#`.
- Run results for hidden tests carry only status, category and runtime, and the grader sees only categories.
- Step Functions logs leave out execution data, because executions carry tests and solutions.
