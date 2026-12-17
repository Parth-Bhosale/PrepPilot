# Development flow

## Daily loop

1. Pull `main` and create a branch, for example `parth/chat-panel`.
2. Build against the mock server. No AWS account or teammate is needed.
3. Run the tests.
4. Open a small pull request. Riddhi reviews Parth's, and Parth reviews Riddhi's.
5. Merge, deploy to the shared dev stack, and check it there.

A change to `contracts/api.md` gets its own pull request, approved by everyone it affects, before the code.

## Run it locally

From the repository root, in two terminals:

```powershell
npm --prefix mock-server start
```

```powershell
npm --prefix frontend run dev
```

Open http://localhost:5173. After a fresh clone, first run `npm --prefix mock-server ci` and `npm --prefix frontend ci`.

In the mock server:

- Code is **not** executed. Tests pass if the code contains `print`, `System.out` or `cout`.
- "Hard" shows the generating screen for 5 seconds.
- "hint", "stuck" or "help" in a message uses a hint.
- `curl.exe -X POST http://localhost:8787/dev/drop` cuts the connection, to test reconnecting.

## Test

```powershell
npm --prefix frontend test
```

```powershell
npm --prefix frontend run build
```

(The build needs `frontend/.env.production`; see below.)

```powershell
cd backend; .venv\Scripts\python -m pytest -q; .venv\Scripts\cfn-lint ../infra/template.yaml; cd ..
```

After a fresh clone, create the environment with `python -m venv backend/.venv` and
`backend\.venv\Scripts\python -m pip install -r backend/requirements-dev.txt`.

## Deploy

Each part has its own stack. How stacks pass values to each other, the deploy order and the IAM rules are in
[INFRA.md](INFRA.md). This section deploys Parth's realtime stack.

Needs the AWS SAM CLI. The template creates billable resources.

```powershell
sam build --template infra/template.yaml
```

```powershell
sam deploy --guided --stack-name interview-realtime-dev --capabilities CAPABILITY_IAM
```

The first deploy can leave every integration parameter empty. It creates a development table, and chat
and Run answer "not connected yet". Redeploy with these as teammates finish:

| Parameter | From |
|---|---|
| `TeamTableName`, `TeamTableStreamArn` | Pragya |
| `RunQueueName` | Aditya |
| `AgentFunctionName` | Riddhi |

The stack declares its own log groups. A stack first deployed before that change (Parth's test stack) already has
them, created by Lambda, so updating it fails with "already exists". Delete that stack and its `/aws/lambda/` log
groups first. A new account is not affected.

If the team picks CDK, this template can be included with `CfnInclude` instead of being rewritten.

For the website, copy `frontend/.env.production.example` to `frontend/.env.production`, fill it in from the
stack outputs, then run the following with your own values:

```powershell
npm --prefix frontend run build
```

```powershell
aws s3 sync frontend/dist s3://SITE_BUCKET_NAME --delete
```

```powershell
aws cloudfront create-invalidation --distribution-id DISTRIBUTION_ID --paths "/*"
```

### Voice

The candidate can answer by talking, and replies are read aloud. The browser calls Amazon Transcribe and Polly itself,
with short-lived credentials for the signed-in user. What was said goes through the same chat message as typed text,
and only replies that passed the interviewer's checks are spoken. We do not store audio.

To turn it on, redeploy the realtime stack with `EnableVoice=true`, put its `IdentityPoolId` output in
`VITE_IDENTITY_POOL_ID` in `frontend/.env.production`, then build and upload the website again. Without that value the
page has no voice controls. `npm run dev` uses the browser's own speech features instead, which work best in Chrome
(Chrome sends the audio to Google to recognise it).

Until the Session Manager exists, sign up on the deployed site and then create a sample interview for that
account. The script prints its link:

```powershell
backend\.venv\Scripts\python backend/tools/seed_session.py you@example.com
```

Teammates need these outputs: `UserPoolArn` (Pragya), `PushEndpoint` and `ConnectionsTableName` (Pragya and Riddhi).

## Parth's checklist

**1. Foundations**
- [x] React, Monaco, sign-in screens
- [x] WebSocket connect, authorizer, connection table, heartbeat, reconnect
- [x] Template for S3, CloudFront, Cognito and the WebSocket API
- [ ] Contract agreed by all four people
- [x] First deploy; sign up with a real email and connect (test account, not the shared one)

**2. Core services**
- [x] Setup, chat, snapshots and Run button against mocks
- [ ] Connected to Pragya's table and REST API
- [ ] Connected to Aditya's queue
- [ ] Connected to Riddhi's agent

**3. Integration**
- [x] Report and replay page against mocks
- [ ] Full interview on AWS in Python, Java and C++
- [ ] Refresh, lost Wi-Fi, two tabs, expired timer, another user's session ID
- [ ] Hidden test inputs never appear in the browser's network tab

**4. Polish and demo**
- [ ] Report section and demo script
- [ ] Password reset screen
- [x] Voice against a stand-in for Transcribe and Polly
- [ ] Voice on AWS: `EnableVoice=true`, then a real microphone in Chrome, Safari and Firefox
