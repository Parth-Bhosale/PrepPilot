# Demo script: question bank and sessions

About 5 minutes. Before the demo: the questions stack is deployed with the runner and realtime values, and the bank
is seeded (`{"perPair": 2}` is enough).

1. **The bank.** In the DynamoDB console, query `PK = BANK#two-pointers#easy` to show the ready questions, then open
   one `QUESTION#...` item: the public fields, the reference solution and runtimes in `META`, the hidden tests with
   categories in `TESTS`.
2. **Instant start.** In the app choose Two pointers, Easy, Python, 20 minutes. The question appears at once.
   Show the new `SEEN#` item under `USER#<your sub>`.
3. **Generation on the spot.** Pick a pair with nothing left for this user (or a fresh pair before seeding). The page
   shows "generating"; open the question pipeline execution in the Step Functions console and follow
   Generate → Validate → Store. The question appears in the page with the clock starting then.
4. **A failed validation (optional).** In the execution history, point at a `CountFailure` step if one happened:
   the reason is passed back to the generator.
5. **Solve and end.** Run the code once, ask the interviewer for a hint, then press End. Show the scoring execution:
   final run, wait, score.
6. **The report.** The report page shows the five scores, the summary and the replay. In S3, show
   `reports/<sessionId>.json` and `code/<sessionId>/final.py`.
7. **Secret tests.** Point out that a failed hidden test shows only its category, and that the agent's role cannot
   read `QUESTION#` items (docs/INFRA.md).
