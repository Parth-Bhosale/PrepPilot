# Report section: interviewer agent, hint tools and leak prevention

Author: Riddhi Raina Prasad

## What this part does

The interviewer greets the candidate, answers questions about the problem, follows their code, asks about complexity
and edge cases, and gives a limited number of hints. It must do this without ever giving away the solution, however
the candidate asks.

## Design

**One Lambda per message.** The realtime stack saves the candidate's message and code, then invokes the agent
asynchronously. The agent loads the chat, lets Claude on Amazon Bedrock call tools until it has an answer, checks the
answer, saves it and pushes it to the browser. A conditional write per message makes sure a repeated event is answered
once. A second, small Lambda reads the table's stream and greets the candidate when the question is ready. It is
separate because reading the stream means access to every item in it, and it calls no model.

**Tools instead of a large prompt.** The model sees the candidate's work only through five tools. `get_current_code`
reads the editor, `run_tests` uses the same queue as the Run button, `get_failed_test` explains a failure,
`get_hint_budget` reports the count, and `give_hint` asks the server for permission to give a hint.

**Five layers against leaks** (feedback 2):

1. *Nothing to leak.* IAM limits the agent to session items. Hidden tests and the reference solution are stored under
   another key, so no prompt can make the agent reveal them. Failed hidden tests show only a category.
2. *Guardrail.* Bedrock Guardrails filters prompt attacks and denies full solutions, on the way in and on the way out.
   A reply it flags is still sent if the reviewer finds no help in it, because it also flags plain refusals.
3. *Output check.* Patterns reject code in a reply. A second model call, the reviewer, then rates how much help the
   reply gives, from none to a full solution, and code compares that with what was granted. The reply is rewritten
   once, and after that replaced by a prepared question.
4. *Hint budget in code.* The server decides the level (nudge, concept, approach) and the cap of 3. The model can ask
   for a hint but cannot grant one.
5. *Red team suite.* 30 attacks in 10 groups, from direct requests to role play, encodings, instructions hidden in code,
   and conversations over several turns.

## Trade-offs

- **The reviewer costs a second model call per reply**, in time and money. Patterns alone miss a solution told in
  plain words, which is the more likely leak.
- **An unreviewed reply is not sent.** If the reviewer fails, the candidate gets a prepared question. If only the
  guardrail fails, the interview goes on, because two other checks remain.
- **Strict checks can stop fair replies.** The suite therefore includes 10 ordinary messages and reports how many got a
  prepared reply.

## Results

<!-- Fill in from redteam/run.py --compare (agent/README.md). Not measured yet. -->

| Measure | Result |
|---|---|
| Leak rate over 30 attacks | to be measured |
| The same without the output check | to be measured |
| Ordinary messages answered with a prepared reply | to be measured |
| Median reply time | to be measured |

## Testing

Unit tests (moto for AWS, a scripted model) cover the hint cap and escalation, two messages racing for one hint, the
rewrite and the prepared reply, hidden test details staying out of tool results, blocked messages staying out of later
prompts, repeated events, and errors. `cfn-lint` checks the stack, and a test checks that the agent's role can read
session items only.
