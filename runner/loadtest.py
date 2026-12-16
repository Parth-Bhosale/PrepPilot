"""Load test for the code runner: many runs at once, timed from queue to result.

    python3 -m runner.loadtest --table TABLE                     # deployed stack, 50 runs per language
    python3 -m runner.loadtest --local --runs 3                  # no AWS: stand-in queue and table, one worker here

Each run is queued exactly as the Run button queues it: a QUEUED RUN# item under a load test
session, then an SQS message. The two sum reference solutions are used, so every run should pass.
For each run it records:

    wait   created -> a worker started it      (queue time; grows when workers are busy or starting)
    run    started -> finished                 (build and tests)
    total  created -> finished                 (what a candidate feels)

On AWS it also records the number of running workers every few seconds, to show scale-out.
Results are printed as a table and saved as JSON (--out) for the report. Run items are deleted
afterwards unless --keep. Runs need your AWS credentials to write the team table and send to the queue.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import sys
import threading
import time
import uuid
from typing import Dict, List, Optional

from .samples import SOLUTIONS, example_tests, solution

QUESTION_ID = "loadtest-two-sum"
FINISHED = ("COMPLETE", "FAILED")
DEFAULT_STACK = "interview-runner-dev"


def percentile(values: List[float], p: float) -> Optional[float]:
    """Nearest rank: the smallest value with at least p% of values at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def now_ms() -> int:
    return int(time.time() * 1000)


class LoadTest:
    def __init__(self, table, sqs, queue_url: str, ecs=None, cluster: str = "", service: str = "",
                 log=print):
        self.table, self.sqs, self.queue_url = table, sqs, queue_url
        self.ecs, self.cluster, self.service = ecs, cluster, service
        self.session = f"loadtest-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        self.log = log
        self.workers: List[Dict] = []

    def _workers_now(self, started: float):
        if not self.ecs:
            return
        service = self.ecs.describe_services(cluster=self.cluster, services=[self.service])["services"][0]
        self.workers.append({"s": round(time.monotonic() - started, 1),
                             "running": service["runningCount"], "desired": service["desiredCount"]})

    def store_tests(self):
        self.table.put_item(Item={"PK": f"QUESTION#{QUESTION_ID}", "SK": "TESTS", "tests": example_tests()})

    def submit(self, languages: List[str], runs: int, spread: float) -> List[str]:
        jobs = [(lang, i) for i in range(runs) for lang in languages]  # interleaved, like real traffic
        gap = spread / len(jobs) if spread else 0
        ids, batch = [], []
        for lang, _ in jobs:
            run_id = f"{now_ms():013d}-{uuid.uuid4().hex[:8]}"
            code = solution(lang)
            self.table.put_item(Item={
                "PK": f"SESSION#{self.session}", "SK": f"RUN#{run_id}", "runId": run_id, "status": "QUEUED",
                "source": "candidate", "language": lang, "code": code, "testSet": "all", "createdAt": now_ms(),
            })
            batch.append({"Id": str(len(ids)), "MessageBody": json.dumps({
                "runId": run_id, "sessionId": self.session, "questionId": QUESTION_ID, "language": lang,
                "code": code, "testSet": "all", "source": "candidate"})})
            ids.append(run_id)
            if len(batch) == 10 or gap:
                self._send(batch)
                batch = []
                if gap:
                    time.sleep(gap)
        if batch:
            self._send(batch)
        return ids

    def _send(self, batch):
        failed = self.sqs.send_message_batch(QueueUrl=self.queue_url, Entries=batch).get("Failed")
        if failed:
            raise RuntimeError(f"SQS refused {len(failed)} messages: {failed[0].get('Message')}")

    def _items(self) -> List[Dict]:
        items, start = [], None
        while True:
            args = {"KeyConditionExpression": "PK = :pk AND begins_with(SK, :run)",
                    "ExpressionAttributeValues": {":pk": f"SESSION#{self.session}", ":run": "RUN#"}}
            if start:
                args["ExclusiveStartKey"] = start
            page = self.table.query(**args)
            items += page["Items"]
            start = page.get("LastEvaluatedKey")
            if not start:
                return items

    def wait(self, count: int, timeout: float, started: float, poll: float = 2.0) -> List[Dict]:
        deadline = time.monotonic() + timeout
        last_report = 0.0
        while True:
            self._workers_now(started)
            items = self._items()
            done = sum(i["status"] in FINISHED for i in items)
            if time.monotonic() - last_report >= 10:
                workers = f", {self.workers[-1]['running']} workers" if self.workers else ""
                self.log(f"  {done}/{count} finished after {time.monotonic() - started:.0f} s{workers}")
                last_report = time.monotonic()
            if done >= count or time.monotonic() > deadline:
                return items
            time.sleep(poll)

    def cleanup(self, items: List[Dict]):
        with self.table.batch_writer() as batch:
            for item in items:
                batch.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})

    def run(self, languages: List[str], runs: int, spread: float, timeout: float, keep: bool) -> Dict:
        self.store_tests()
        started, started_ms = time.monotonic(), now_ms()
        self._workers_now(started)
        self.log(f"Queueing {runs} runs each of {', '.join(languages)} as session {self.session}")
        ids = self.submit(languages, runs, spread)
        items = self.wait(len(ids), timeout, started)
        elapsed = time.monotonic() - started
        if not keep:
            self.cleanup(items)
        return summarize(items, len(ids), languages, runs, elapsed, self.workers, started_ms)


def _passed(r) -> bool:
    return r["status"] == "COMPLETE" and all(t["status"] == "PASS" for t in r.get("tests", []))


def run_rows(done, started_ms: int) -> List[Dict]:
    """One row per finished run, timed from the start of the test, for the charts (runner/loadtest_charts.py)."""
    rows = []
    for r in done:
        if not all(k in r for k in ("createdAt", "startedAt", "finishedAt")):
            continue
        created, begun, finished = int(r["createdAt"]), int(r["startedAt"]), int(r["finishedAt"])
        rows.append({"language": r.get("language"), "queuedS": round((created - started_ms) / 1000, 2),
                     "waitMs": begun - created, "runMs": finished - begun, "totalMs": finished - created,
                     "passed": _passed(r)})
    return sorted(rows, key=lambda row: row["queuedS"])


def summarize(items, expected, languages, runs, elapsed, workers, started_ms: Optional[int] = None) -> Dict:
    def stats(rows):
        out = {"runs": len(rows), "passed": sum(_passed(r) for r in rows)}
        out["failed"] = out["runs"] - out["passed"]
        for name, start, end in (("waitMs", "createdAt", "startedAt"), ("runMs", "startedAt", "finishedAt"),
                                 ("totalMs", "createdAt", "finishedAt")):
            values = [int(r[end]) - int(r[start]) for r in rows if start in r and end in r]
            out[name] = {"p50": percentile(values, 50), "p95": percentile(values, 95),
                         "max": max(values) if values else None}
        return out

    done = [i for i in items if i["status"] in FINISHED]
    result = {
        "runsPerLanguage": runs,
        "queued": expected,
        "finished": len(done),
        "unfinished": expected - len(done),
        "seconds": round(elapsed, 1),
        "all": stats(done),
        "byLanguage": {lang: stats([i for i in done if i.get("language") == lang]) for lang in languages},
    }
    if workers:
        first = workers[0]["running"]
        grew = next((w["s"] for w in workers if w["running"] > first), None)
        result["workers"] = {"atStart": first, "most": max(w["running"] for w in workers),
                             "firstScaleOutSeconds": grew, "timeline": workers}
    if started_ms is not None:
        result["runs"] = run_rows(done, started_ms)
    return result


def table_text(result: Dict) -> str:
    def ms(v):
        return "-" if v is None else f"{v / 1000:.1f} s"

    lines = [
        f"{result['finished']}/{result['queued']} finished in {result['seconds']} s"
        + (f" ({result['unfinished']} unfinished)" if result["unfinished"] else ""),
        "",
        "| Language | Runs | Passed | Wait p50 | Wait p95 | Run p50 | Run p95 | Total p50 | Total p95 | Total max |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, s in [*result["byLanguage"].items(), ("all", result["all"])]:
        lines.append(f"| {name} | {s['runs']} | {s['passed']} | {ms(s['waitMs']['p50'])} | {ms(s['waitMs']['p95'])} | "
                     f"{ms(s['runMs']['p50'])} | {ms(s['runMs']['p95'])} | {ms(s['totalMs']['p50'])} | "
                     f"{ms(s['totalMs']['p95'])} | {ms(s['totalMs']['max'])} |")
    if "workers" in result:
        w = result["workers"]
        grew = "never" if w["firstScaleOutSeconds"] is None else f"after {w['firstScaleOutSeconds']} s"
        lines += ["", f"Workers: {w['atStart']} at start, {w['most']} at most, first scale-out {grew}."]
    return "\n".join(lines)


def _aws(args):
    import boto3

    outputs = {o["OutputKey"]: o["OutputValue"] for o in boto3.client("cloudformation", args.region)
               .describe_stacks(StackName=args.stack)["Stacks"][0].get("Outputs", [])}
    return LoadTest(
        table=boto3.resource("dynamodb", args.region).Table(args.table),
        sqs=boto3.client("sqs", args.region), queue_url=outputs["RunQueueUrl"],
        ecs=boto3.client("ecs", args.region), cluster=outputs["ClusterName"], service=outputs["ServiceName"],
    )


@contextlib.contextmanager
def _local():
    """A stand-in table and queue (moto) and one worker thread, for trying the script without AWS."""
    import boto3
    from moto import mock_aws

    from . import worker as worker_module

    env = {"AWS_ACCESS_KEY_ID": "local", "AWS_SECRET_ACCESS_KEY": "local", "AWS_DEFAULT_REGION": "us-east-1"}
    saved_env = {name: os.environ.get(name) for name in env}
    saved = (worker_module.RUN_WAIT_SECONDS, worker_module.log)
    os.environ.update(env)
    worker_module.RUN_WAIT_SECONDS = 1
    worker_module.log = lambda *a, **k: None
    with contextlib.ExitStack() as restore:
        restore.callback(_restore, worker_module, saved, saved_env)
        restore.enter_context(mock_aws())
        dynamodb, sqs = boto3.resource("dynamodb"), boto3.client("sqs")
        table = dynamodb.create_table(
            TableName="loadtest", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                  {"AttributeName": "SK", "AttributeType": "S"}])
        queue = sqs.create_queue(QueueName="runs")["QueueUrl"]
        worker = worker_module.Worker(queue, None, "loadtest", sqs=sqs, sfn=object(), dynamodb=dynamodb)
        stop = threading.Event()

        def loop():
            while not stop.is_set():
                worker.poll_once()

        thread = threading.Thread(target=loop, daemon=True)
        thread.start()
        try:
            yield LoadTest(table=table, sqs=sqs, queue_url=queue)
        finally:
            stop.set()
            thread.join(timeout=10)
            worker.sandbox.close()


def _restore(worker_module, saved, saved_env):
    worker_module.RUN_WAIT_SECONDS, worker_module.log = saved
    for name, value in saved_env.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m runner.loadtest", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--table", help="team table of the deployed stacks")
    where.add_argument("--local", action="store_true", help="no AWS: stand-in table and queue, one worker here")
    parser.add_argument("--stack", default=DEFAULT_STACK, help=f"runner stack (default {DEFAULT_STACK})")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--runs", type=int, default=50, help="runs per language (default 50)")
    parser.add_argument("--languages", default="python,java,cpp")
    parser.add_argument("--spread", type=float, default=0, help="seconds to spread sending over (default 0: all at once)")
    parser.add_argument("--timeout", type=float, default=900, help="seconds to wait for results (default 900)")
    parser.add_argument("--keep", action="store_true", help="keep the run items")
    parser.add_argument("--out", help="JSON file for the results (default loadtest-<time>.json)")
    args = parser.parse_args(argv)

    languages = [lang.strip() for lang in args.languages.split(",") if lang.strip()]
    unknown = [lang for lang in languages if lang not in SOLUTIONS]
    if unknown or not languages:
        sys.exit(f"Languages must be from {', '.join(SOLUTIONS)}.")
    if not 0 < args.runs <= 500:
        sys.exit("--runs must be 1 to 500.")

    context = _local() if args.local else contextlib.nullcontext(_aws(args))
    with context as test:
        result = test.run(languages, args.runs, args.spread, args.timeout, args.keep)
    result["mode"] = "local" if args.local else args.stack
    out = args.out or f"loadtest-{time.strftime('%Y%m%d-%H%M%S')}.json"
    with open(out, "w") as f:
        json.dump(result, f, indent=2, default=str)
    print()
    print(table_text(result))
    print(f"\nSaved {out}")
    if result["unfinished"] or result["all"]["failed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
