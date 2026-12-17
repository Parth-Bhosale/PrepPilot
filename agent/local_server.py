"""The real interviewer for the local page: mock-server asks this instead of its script (README, "Try it in the browser").

    AWS_PROFILE=... MODEL_ID=... .venv/bin/python local_server.py

It listens on this computer only and keeps nothing: every request carries the whole session.
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

import interviewer  # noqa: E402
import policy  # noqa: E402
from common.log import log  # noqa: E402

PORT = 8788


class RequestStore:
    """What tools.Toolbox needs from common/store.py, from one request."""

    def __init__(self, body):
        self.code, self.run = body.get("code") or "", body.get("lastRun")

    def get_code(self, _session_id):
        return {"code": self.code}

    def finished_runs(self, _session_id):
        return [{"testSet": "all", **self.run}] if self.run else []

    def can_run(self):
        return False  # the mock server does not run code


def answer(body):
    if not body["chat"]:
        return {"text": policy.greeting(body["question"]), "hintLevel": None}
    meta = {"questionId": body["question"]["questionId"], **{k: body[k] for k in (
        "language", "endsAt", "hintsUsed", "hintLimit")}}
    try:
        reply = interviewer.reply(body["sessionId"], meta, body["question"], body["chat"], set(), RequestStore(body))
    except Exception as error:  # show the cause here: this is a developer's terminal
        log("ERROR", "reply failed", error=f"{type(error).__name__}: {error}"[:500])
        reply = interviewer.Reply(policy.TROUBLE, "error")
    log("INFO", "message answered", outcome=reply.outcome, tools=reply.tools, rejections=reply.rejections)
    return {"text": reply.text, "hintLevel": reply.hint["level"] if reply.hint else None, "final": reply.final}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        data = json.dumps(answer(body)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args):
        pass


if __name__ == "__main__":
    if not os.environ.get("MODEL_ID"):
        sys.exit("Set MODEL_ID, for example us.anthropic.claude-opus-4-6-v1.")
    print(f"Interviewer on http://localhost:{PORT} with {os.environ['MODEL_ID']}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
