# Infrastructure and IAM conventions

How the four parts are deployed and how they get access to each other. Owner: Aditya.
Copy [infra/examples/function-stack.yaml](../infra/examples/function-stack.yaml) to start a new stack.

## One stack per part

Everything is CloudFormation (SAM where there are Lambdas) in `us-east-1`. Each part is its own stack, so
each person deploys without touching anyone else's.

| Stack | Template | Owner | Deploy |
|---|---|---|---|
| `interview-realtime-dev` | `infra/template.yaml` | Parth | `sam deploy` ([DEVELOPMENT_FLOW.md](DEVELOPMENT_FLOW.md)) |
| `interview-runner-dev` | `infra/runner.yaml` | Aditya | `aws cloudformation deploy` ([runner/README.md](../runner/README.md)) |
| `interview-questions-dev` | `infra/questions.yaml` | Pragya | `sam deploy` |
| `interview-agent-dev` | `infra/agent.yaml` | Riddhi | `sam deploy` |

- Names are `interview-<part>-<env>`. Only `dev` exists now.
- Lambda code goes in the part's own top-level folder (`backend/`, `runner/`, and for example `questions/`, `agent/`).
- Tag every deploy so the bill can be split by person:
  `--tags project=preppilot owner=<your name>` (works with both `sam deploy` and `aws cloudformation deploy`).
- `samconfig.toml` is not committed, so use `sam deploy --guided` the first time.

## Passing values between stacks

Values go from one stack's **Outputs** into another stack's **Parameters**. We don't use `Export`/`ImportValue`:
an exported value can't change while another stack imports it, which blocks redeploys in a project that changes daily.

Give each parameter an empty default when you can, and turn the feature off while it's empty
(as `infra/template.yaml` does for `RunQueueName` and `AgentFunctionName`). Then every stack deploys on day one.

| Value | Output of | Parameter in |
|---|---|---|
| `TeamTableName`, `TeamTableStreamArn` | questions | realtime, runner, agent |
| `RunQueueName`, `RunQueueArn`, `RunQueueUrl` | runner | realtime (Run button), agent (`run_tests`), questions (Scoring's final run) |
| `ValidationQueueUrl`, `ValidationQueueArn` | runner | questions (state machine) |
| `AgentFunctionName` | agent | realtime |
| `PushEndpoint`, `ConnectionsTableName` | realtime | agent, questions (pushing `question_ready`, `session_ended`) |
| `UserPoolArn` | realtime | questions (REST authorizer) |

**Deploy order** on a fresh account: questions (creates the team table) → realtime and runner with `TeamTableName`
→ questions again with the validation queue, `PushEndpoint`, `ConnectionsTableName` and `UserPoolArn` → agent →
realtime again with `RunQueueName` and `AgentFunctionName` set. After that, only redeploy what changed.

## IAM rules

1. **One role per function.** SAM already makes one for each function's `Policies`. Never share a role, so each one
   can only do what that function does.
2. **Name actions and resources.** No `*FullAccess` managed policies, no `Action: "*"`. Use `Resource: "*"` only where
   the action has no resource (Transcribe streaming, Step Functions task tokens), and add a comment saying so.
3. **Access to someone else's resource is granted in your own stack**, from the ARN or name you got as a parameter.
   The owner doesn't need to change anything. `infra/template.yaml` does this for the run queue and the agent.
4. **The team table: limit each role to the partition keys it uses** with `dynamodb:LeadingKeys`:

   | Key prefix | What | Who may read | Who may write |
   |---|---|---|---|
   | `SESSION#` | Session, question copy, code, chat, runs, hints | realtime, agent, questions, scoring | realtime, agent, questions, runner (runs only) |
   | `QUESTION#` | Question bank, **hidden tests** (`SK = TESTS`) | **runner and question pipeline only** | question pipeline |
   | `BANK#` | Bank index per topic and difficulty | questions | questions |
   | `USER#` | Questions a user has seen, past scores | questions | questions |

   **This is a leak prevention layer:** the agent never needs `QUESTION#` items, because the session's `QUESTION`
   item has what the agent may see. If the agent's role can't read `QUESTION#`, no prompt can make it reveal a hidden test.
   IAM can only check the partition key, which is why tests live under their own `QUESTION#` key rather than as an
   `SK` inside the session.

   ```yaml
   - Effect: Allow
     Action: [dynamodb:GetItem, dynamodb:Query, dynamodb:PutItem, dynamodb:UpdateItem]
     Resource: !Sub "arn:${AWS::Partition}:dynamodb:${AWS::Region}:${AWS::AccountId}:table/${TeamTableName}"
     Condition:
       ForAllValues:StringLike: {dynamodb:LeadingKeys: ["SESSION#*"]}
   ```

5. **Common grants**, each on the one resource:

   | To | Action | Resource |
   |---|---|---|
   | Queue a run | `sqs:SendMessage` | the run queue ARN |
   | Validate a question (Step Functions role) | `sqs:SendMessage` | the validation queue ARN |
   | Invoke the agent | `lambda:InvokeFunction` | the agent function ARN |
   | Push to the browser | `execute-api:ManageConnections` | `arn:...:execute-api:<region>:<account>:<ws api id>/*/POST/@connections/*` |
   | Call a model | `bedrock:InvokeModel` (and `InvokeModelWithResponseStream` if streaming) | the model's `foundation-model/<id>` ARN; with a cross-region inference profile, the `inference-profile/<id>` ARN and the model's ARN in every region the profile uses |
   | Use a guardrail | `bedrock:ApplyGuardrail` | the guardrail ARN |
   | Save reports | `s3:PutObject` | `<bucket ARN>/reports/*` |

6. **Service roles trust only their service**, and for ECS and Step Functions only from this account
   (`aws:SourceAccount`), as in `infra/runner.yaml`.

## Logs and secrets

- **Set log retention.** A Lambda's log group otherwise keeps logs forever, and they are billed. Declare it in the
  stack with `RetentionInDays: 14`, as in the example.
- **Log JSON lines** (`{"level": ..., "message": ...}`). CloudWatch can then filter and count them, as the runner's
  alarms do with `ERROR` lines.
- **Never log** code, test inputs or outputs, reference solutions, chat text, tokens or task tokens.
- **No secrets in templates or code.** Nothing here needs one: services talk through IAM roles. Never commit `.env`
  files or AWS keys.

## Costs that keep running

Most of the system costs nothing while idle. These don't:

| What | About | Stops when |
|---|---|---|
| Runner VPC interface endpoints | $37/month (one zone) | the runner stack is deleted |
| One warm runner worker | $9/month | `WarmWorkers=0` |
| CloudFront, S3, DynamoDB, Lambda, SQS | cents at our usage | |
| Bedrock | per call | |

Delete your stack when you won't use it for a while (`aws cloudformation delete-stack --stack-name <name>`).

## Checklist for a stack pull request

- [ ] `cfn-lint infra/<your>.yaml` passes
- [ ] Values from other stacks are parameters (empty default where possible); values others need are outputs with a `Description`
- [ ] One role per function; actions and resources named; `LeadingKeys` on the team table
- [ ] No role outside the runner and question pipeline can read `QUESTION#`
- [ ] Log groups have a retention period
- [ ] Deploy steps written down (your folder's README or here)
- [ ] The table in "Passing values between stacks" is still right
