# Report section: question pipeline, question bank and session lifecycle

Author: Pragya Awasthi

## What this part does

Every interview needs a fresh, correct coding question with hidden tests, and a fair score at the end. This part
creates the questions, keeps a bank of them ready, runs each session from start to end, and scores it.

## Design

**One table for the team.** All data lives in one DynamoDB table with `PK` and `SK`. Each kind of data has its own
partition key prefix: `SESSION#` for everything in an interview, `QUESTION#` for the bank and its hidden tests,
`BANK#` for the per-pair index, and `USER#` for the questions each user has seen and their past scores. Because IAM
can restrict a role by partition key (`dynamodb:LeadingKeys`), this layout is also a security boundary: only the
runner and the question pipeline can read hidden tests.

**Generation with strict JSON.** The generator asks Claude for a statement, examples, a Python reference solution
and 8 to 20 tests, at least 6 of them hidden and each hidden test tagged with a category such as "large input" or
"duplicates" (feedback 2). Structured outputs force the reply into a JSON schema, and a checker then enforces the
rules a schema cannot express: Input and Output sections, test counts, categories and size.

**Validation before use.** A generated question is not trusted until its reference solution passes every test in
the same sandbox candidates use. Step Functions sends it to the runner's validation queue with a task token and
waits. A failure goes back to the generator with the reason, up to three attempts. The reference runtimes are kept
for the efficiency score.

**A prepared bank.** Generating and validating a question takes one to three minutes, too long to wait at the
start of an interview. A seeding run (a Step Functions Map over the 18 topic and difficulty pairs) fills each pair
with 5 questions. At session start the Session Manager picks a question the user has not seen; when a user has
fewer than 2 unseen questions left in a pair, a background refill adds 3, with a lock so only one refill per pair
runs at a time. Only when nothing is left does the session wait in `GENERATING`, and the clock starts when the
question arrives, not before.

**Session lifecycle.** `GENERATING` → `ACTIVE` → `ENDED`. Ending is idempotent: the End button, the timer and an
EventBridge Scheduler one-time schedule at `endsAt` (in case the tab was closed) can all race, and only the first
one ends the session and starts scoring.

**Scoring.** The last saved code runs against every test. Correctness is the share of tests passed; efficiency
compares runtimes with the reference; hint usage weighs hints by how much they gave away; code quality and
communication are graded by Claude against a written rubric. The grader prompt treats the candidate's code and chat
as material to grade, not instructions, and sees hidden test categories but never their inputs. The overall score
weighs these 35/15/10/20/20. The report, with every code snapshot and the chat for the replay page, goes to S3.

## Trade-offs

- **Python reference only.** Candidates may answer in Java or C++, but the reference is Python, so efficiency
  allows for the slower startup of Java and compares ratios rather than absolute times.
- **Reference answers for hidden tests.** The model writes every test, but a hidden test's expected output is
  whatever the reference solution prints. Only the visible tests, the examples the model explains in the statement,
  must match the model's own answers. That check is what makes the reference solution trustworthy, so a wrong
  reference that still gets every example right would produce wrong hidden answers. In return a slip in a hand-worked
  answer to a large input no longer costs a retry, the most likely reason 2 of the first 4 generations on AWS failed.
- **Scoring waits for a final run** (up to 3 minutes when no worker is warm) so that hidden tests count even if the
  candidate never pressed Run.
- **A random unseen question** rather than adaptive selection; the `SCORE#` history makes adaptive picking possible later.

## Testing

40 unit tests (moto for AWS, a stub for the model) cover the generator's checks, the bank (store, pick, refill
lock, seeding plan), the pipeline's store and failure tasks, every REST route including CORS and ownership,
the scheduled end, and each score. `cfn-lint` checks the stack.
