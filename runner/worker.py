"""SQS worker for the code runner (contracts/api.md, "Running code").

Takes candidate and agent runs first. Only when the run queue is empty does it
take a question to validate, so filling the bank never delays an interview.

    python3 -m runner.worker     # RUN_QUEUE_URL, VALIDATION_QUEUE_URL, TEAM_TABLE

Logs are one JSON object per line. They never contain code or test data.
"""
from __future__ import annotations

import json
import os
import signal
import time
from typing import Callable, Dict, List, Optional

import boto3
from botocore.exceptions import ClientError

from .harness import BadJob, cut, run_job, validation_reply
from .sandbox import Sandbox

MAX_ATTEMPTS = 3  # the queues' dead-letter limit is higher, so the worker always gets to give up cleanly
RUN_WAIT_SECONDS = 5
VALIDATION_WAIT_SECONDS = 1
RETRY_AFTER_SECONDS = 5
TESTS_CACHE_SIZE = 200
GAVE_UP = "The runner could not run this code. Try again."
TOKEN_GONE = {"TaskTimedOut", "TaskDoesNotExist", "InvalidToken"}


def log(level: str, message: str, **fields):
    print(json.dumps({"level": level, "message": message, **fields}), flush=True)


def now_ms() -> int:
    return int(time.time() * 1000)


class MissingTests(Exception):
    pass


class Worker:
    def __init__(self, run_queue: str, validation_queue: Optional[str], table: str,
                 sandbox: Optional[Sandbox] = None, sqs=None, sfn=None, dynamodb=None):
        self.run_queue = run_queue
        self.validation_queue = validation_queue
        self.sqs = sqs or boto3.client("sqs")
        self.sfn = sfn or boto3.client("stepfunctions")
        self.table = (dynamodb or boto3.resource("dynamodb")).Table(table)
        self.sandbox = sandbox or Sandbox.from_env()
        self.stopping = False
        self._tests_cache: Dict[str, List[Dict]] = {}

    # --- loop ---

    def run_forever(self):
        signal.signal(signal.SIGTERM, self._stop)  # ECS scale-in: finish the job in hand, then exit
        log("INFO", "worker started", isolated=self.sandbox.isolated)
        while not self.stopping:
            try:
                self.poll_once()
            except Exception as error:  # SQS hiccup: wait a moment rather than spin
                log("ERROR", "poll failed", error=repr(error))
                time.sleep(2)
        log("INFO", "worker stopped")

    def _stop(self, *_):
        self.stopping = True

    def poll_once(self) -> bool:
        """Handles at most one message. Returns whether there was one."""
        if self._take("run", self.run_queue, RUN_WAIT_SECONDS, self.handle_run, self.give_up_run):
            return True
        if self.validation_queue and not self.stopping:
            return self._take("validation", self.validation_queue, VALIDATION_WAIT_SECONDS,
                              self.handle_validation, self.give_up_validation)
        return False

    def _take(self, kind: str, queue: str, wait: int, handle: Callable, give_up: Callable) -> bool:
        reply = self.sqs.receive_message(
            QueueUrl=queue, MaxNumberOfMessages=1, WaitTimeSeconds=wait,
            AttributeNames=["ApproximateReceiveCount"],
        )
        messages = reply.get("Messages") or []
        if not messages:
            return False
        message = messages[0]
        attempt = int(message.get("Attributes", {}).get("ApproximateReceiveCount", "1"))
        started = time.monotonic()
        try:
            handle(message["Body"], attempt)
        except Exception as error:
            log("ERROR", "job failed", messageId=message["MessageId"], attempt=attempt, error=repr(error))
            if attempt < MAX_ATTEMPTS:
                self.sqs.change_message_visibility(
                    QueueUrl=queue, ReceiptHandle=message["ReceiptHandle"], VisibilityTimeout=RETRY_AFTER_SECONDS)
                return True
            try:
                give_up(message["Body"])
            except Exception as error2:
                log("ERROR", "could not record the failure", messageId=message["MessageId"], error=repr(error2))
        self.sqs.delete_message(QueueUrl=queue, ReceiptHandle=message["ReceiptHandle"])
        # infra/runner.yaml turns "job done" lines from the run queue into the RunMillis metric.
        log("INFO", "job done", queue=kind, messageId=message["MessageId"], attempt=attempt,
            ms=int((time.monotonic() - started) * 1000))
        return True

    # --- candidate and agent runs ---

    @staticmethod
    def _key(job: Dict) -> Optional[Dict]:
        run_id, session_id = job.get("runId"), job.get("sessionId")
        if not isinstance(run_id, str) or not isinstance(session_id, str):
            return None
        return {"PK": f"SESSION#{session_id}", "SK": f"RUN#{run_id}"}

    def handle_run(self, body: str, attempt: int):
        job = _parse(body)
        key = self._key(job)
        if key is None:
            log("WARN", "run without runId or sessionId, dropped")
            return
        if not self._start(key, attempt):
            log("INFO", "run is not waiting, dropped", runId=job["runId"])
            return
        try:
            tests = self._tests(job.get("questionId"))
            result = run_job(job.get("language"), job.get("code"), tests, job.get("testSet", "all"),
                             sandbox=self.sandbox)
        except MissingTests:
            log("ERROR", "no tests for question", questionId=str(job.get("questionId")))
            result = {"status": "FAILED", "error": "This question has no tests yet."}
        except BadJob as error:
            result = {"status": "FAILED", "error": str(error)}
        self._finish(key, result)
        log("INFO", "run finished", runId=job["runId"], status=result["status"],
            passed=sum(t["status"] == "PASS" for t in result.get("tests", [])),
            total=len(result.get("tests", [])))

    def give_up_run(self, body: str):
        key = self._key(_parse(body))
        if key:
            self._finish(key, {"status": "FAILED", "error": GAVE_UP}, from_states=("QUEUED", "RUNNING"))

    def _start(self, key: Dict, attempt: int) -> bool:
        # A later attempt may take over a RUNNING run: the worker that had it died.
        allowed = ["QUEUED"] if attempt == 1 else ["QUEUED", "RUNNING"]
        names = {f":s{i}": s for i, s in enumerate(allowed)}
        try:
            self.table.update_item(
                Key=key,
                UpdateExpression="SET #status = :running, startedAt = :now",
                ConditionExpression=f"#status IN ({', '.join(names)})",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":running": "RUNNING", ":now": now_ms(), **names},
            )
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def _finish(self, key: Dict, result: Dict, from_states=("RUNNING",)):
        values = {":status": result["status"], ":now": now_ms()}
        names = {"#status": "status", "#finishedAt": "finishedAt"}
        sets = ["#status = :status", "#finishedAt = :now"]
        for field in ("tests", "compileError", "error"):  # "error" is a DynamoDB reserved word
            if field in result:
                values[f":{field}"] = result[field]
                names[f"#{field}"] = field
                sets.append(f"#{field} = :{field}")
        allowed = {f":from{i}": s for i, s in enumerate(from_states)}
        try:
            self.table.update_item(
                Key=key,
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression=f"#status IN ({', '.join(allowed)})",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={**values, **allowed},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            log("WARN", "run changed while it ran, result dropped", sk=key["SK"])

    def _tests(self, question_id) -> List[Dict]:
        if not isinstance(question_id, str) or not question_id:
            raise MissingTests()
        if question_id not in self._tests_cache:  # questions never change once stored
            item = self.table.get_item(Key={"PK": f"QUESTION#{question_id}", "SK": "TESTS"}).get("Item")
            if not item or not item.get("tests"):
                raise MissingTests()
            if len(self._tests_cache) >= TESTS_CACHE_SIZE:
                self._tests_cache.pop(next(iter(self._tests_cache)))
            self._tests_cache[question_id] = item["tests"]
        return self._tests_cache[question_id]

    # --- question validation (Step Functions task token) ---

    def handle_validation(self, body: str, _attempt: int):
        job = _parse(body)
        token = job.get("taskToken")
        if not isinstance(token, str):
            log("WARN", "validation without taskToken, dropped")
            return
        try:
            tests = job.get("tests")
            result = run_job(job.get("language"), job.get("code"), tests, "all", sandbox=self.sandbox, outputs=True)
            reply = validation_reply(result, fill=job.get("fill") is True, tests=tests)
        except BadJob as error:
            reply = {"failure": {"error": "BadJob", "cause": str(error)}}
        self._reply(token, reply)
        log("INFO", "validation finished", passed="success" in reply,
            error=reply.get("failure", {}).get("error"))

    def give_up_validation(self, body: str):
        token = _parse(body).get("taskToken")
        if isinstance(token, str):
            self._reply(token, {"failure": {"error": "RunnerError", "cause": GAVE_UP}})

    def _reply(self, token: str, reply: Dict):
        try:
            if "success" in reply:
                self.sfn.send_task_success(taskToken=token, output=json.dumps(reply["success"]))
            else:
                failure = reply["failure"]
                self.sfn.send_task_failure(taskToken=token, error=failure["error"], cause=cut(failure["cause"], 32000))
        except ClientError as error:
            if error.response["Error"]["Code"] not in TOKEN_GONE:
                raise
            log("WARN", "Step Functions no longer waits for this validation", code=error.response["Error"]["Code"])


def _parse(body: str) -> Dict:
    try:
        job = json.loads(body)
    except ValueError:
        return {}
    return job if isinstance(job, dict) else {}


def main():
    worker = Worker(
        run_queue=os.environ["RUN_QUEUE_URL"],
        validation_queue=os.environ.get("VALIDATION_QUEUE_URL") or None,
        table=os.environ["TEAM_TABLE"],
    )
    worker.run_forever()


if __name__ == "__main__":
    main()
