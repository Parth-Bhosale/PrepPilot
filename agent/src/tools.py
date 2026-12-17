"""The interviewer's tools. What they return is everything the model can learn about the candidate's work.

Fields of a test result are copied by name. Hidden tests give their status and
category only, also if a result ever carried more.
"""
import json
import time

import policy
from common.log import log

RUN_WAIT_SECONDS = 20
POLL_SECONDS = 0.5
MAX_CODE, MAX_FIELD = 24_000, 1000
VISIBLE_FIELDS = ("id", "status", "input", "expected", "actual", "stderr")
HIDDEN_FIELDS = ("id", "status", "category")

NO_INPUT = {"type": "object", "properties": {}, "additionalProperties": False}
DEFINITIONS = [
    {"name": "get_current_code", "input_schema": NO_INPUT,
     "description": "Read what is in the candidate's editor right now."},
    {"name": "run_tests", "input_schema": NO_INPUT,
     "description": "Run the candidate's current code against all tests and wait for the result. Use it when they ask "
                    "whether their code works or say they are done. The candidate sees the results as well."},
    {"name": "get_failed_test",
     "description": "Details of a failed test from the latest run. Visible tests give the input, expected and actual "
                    "output. Hidden tests give only a category, such as \"large input\".",
     "input_schema": {"type": "object", "additionalProperties": False, "properties": {
         "test_id": {"type": "string", "description": "For example v1 or h3. Leave out for the first failed test."}}}},
    {"name": "get_hint_budget", "input_schema": NO_INPUT,
     "description": "How many hints are used and left, without using one."},
    {"name": "give_hint", "input_schema": NO_INPUT,
     "description": "Ask to give one hint in your next reply. Call it when the candidate asks for a hint or for help "
                    "with the solution. Returns whether one is left and how far it may go."},
    {"name": "end_interview",
     "description": "Ask to close the interview with your next reply. Call it once all tests pass, they have given the "
                    "time and memory complexity themselves, and they have no more questions. Returns whether you may.",
     "input_schema": {"type": "object", "additionalProperties": False,
                      "required": ["time_complexity", "memory_complexity"], "properties": {
         "time_complexity": {"type": "string", "description": "The candidate's own words for it, copied exactly from "
                                                              "one of their messages."},
         "memory_complexity": {"type": "string", "description": "The same for memory."}}}},
]


def _text(value, limit=MAX_FIELD):
    text = str(value)
    return text if len(text) <= limit else text[:limit] + "… (cut)"


def public_test(test):
    hidden = test.get("hidden") is not False  # anything not marked visible is hidden
    fields = HIDDEN_FIELDS if hidden else VISIBLE_FIELDS
    return {"hidden": hidden, **{f: _text(test[f]) for f in fields if f in test}}


def _summary(run):
    if run["status"] == "FAILED":
        if run.get("compileError"):
            return {"status": "did not compile", "compileError": _text(run["compileError"], 2000)}
        return {"status": "could not be run"}
    tests = run.get("tests") or []
    failed = [{k: v for k, v in public_test(t).items() if k in ("id", "hidden", "status", "category")}
              for t in tests if t.get("status") != "PASS"]
    return {"status": "ran", "passed": len(tests) - len(failed), "total": len(tests), "failed": failed}


def _words(text):
    return " ".join(str(text or "").lower().split())


class Toolbox:
    """The tools for one candidate message. Keeps the calls made and the hint granted, if any.

    `said` holds the candidate's messages so far.
    """

    def __init__(self, session_id, meta, store, remaining, said=()):
        self.session_id, self.meta, self.store, self.remaining = session_id, meta, store, remaining
        self.said = [_words(text) for text in said]
        self.calls = []
        self.ending = False  # end_interview allowed the goodbye
        self.hint = None  # {level, used} once give_hint granted one

    def call(self, name, arguments):
        """Returns (result text, is_error)."""
        self.calls.append(name)
        handler = {"get_current_code": self.get_current_code, "run_tests": self.run_tests,
                   "get_failed_test": self.get_failed_test, "get_hint_budget": self.get_hint_budget,
                   "give_hint": self.give_hint, "end_interview": self.end_interview}.get(name)
        started = time.monotonic()
        try:
            if not handler:
                raise ValueError("unknown tool")
            result = handler(arguments if isinstance(arguments, dict) else {})
            error = None
        except Exception as problem:
            result, error = {"error": "The tool failed. Go on without it."}, type(problem).__name__
        log("ERROR" if error else "INFO", "tool call", sessionId=self.session_id, tool=name, error=error,
            ms=int((time.monotonic() - started) * 1000))
        return json.dumps(result, ensure_ascii=False), error is not None

    def code(self):
        return (self.store.get_code(self.session_id) or {}).get("code") or ""

    def get_current_code(self, _arguments):
        code = self.code()
        if not code.strip():
            return {"code": None, "note": "The candidate has not written any code yet."}
        return {"language": self.meta["language"], "code": _text(code, MAX_CODE)}

    def run_tests(self, _arguments):
        code = self.code()
        if not code.strip():
            return {"status": "not run", "note": "The candidate has not written any code yet."}
        for run in self.store.finished_runs(self.session_id)[:1]:
            if run.get("code") == code and run.get("testSet") == "all" and not run.get("error"):
                return _summary(run)  # they just ran exactly this code
        if not self.store.can_run():
            return {"status": "not run", "note": "The code runner is not available right now."}
        run_id = self.store.start_run(self.session_id, self.meta["questionId"], self.meta["language"], code)
        # Leave time to write and check the reply.
        give_up = time.monotonic() + max(0, min(RUN_WAIT_SECONDS, self.remaining() - 25))
        while True:
            run = self.store.get_run(self.session_id, run_id)
            if run and run.get("status") in ("COMPLETE", "FAILED"):
                return _summary(run)
            if time.monotonic() >= give_up:
                return {"status": "still running", "note": "The results will show on the candidate's screen soon."}
            time.sleep(POLL_SECONDS)

    def get_failed_test(self, arguments):
        runs = self.store.finished_runs(self.session_id)
        if not runs:
            return {"note": "There is no finished run yet."}
        run = runs[0]
        about = {} if run.get("code") == self.code() else {"note": "The code has changed since this run."}
        if run["status"] == "FAILED":
            return {**_summary(run), **about}
        failed = [t for t in run.get("tests") or [] if t.get("status") != "PASS"]
        wanted = arguments.get("test_id")
        if wanted:
            failed = [t for t in failed if t.get("id") == wanted]
        if not failed:
            return {"note": "That test did not fail." if wanted else "No test failed in the latest run."}
        failed.sort(key=lambda t: t.get("hidden") is not False)  # visible ones first: they can be discussed
        return {**public_test(failed[0]), **about}

    def get_hint_budget(self, _arguments):
        return policy.budget(self.meta)

    def give_hint(self, _arguments):
        budget = policy.budget(self.meta)
        if self.hint is None:
            if not budget["left"]:
                return {"granted": False, "note": "All hints are used. Say so kindly, give no help towards the "
                                                  "solution, and ask about what they have so far."}
            self.hint = {"level": budget["nextLevel"], "used": budget["used"]}
        level = self.hint["level"]
        return {"granted": True, "level": level, "rule": policy.LEVEL_GUIDE[level]}

    def end_interview(self, arguments):
        """Checked here, so the model cannot close an interview early or fill in a complexity itself."""
        for name in ("time_complexity", "memory_complexity"):
            quote = _words(arguments.get(name))
            if not quote or not any(quote in text for text in self.said):
                return {"allowed": False, "note": f"The candidate has not said this {name.replace('_', ' ')}. Ask them for "
                                                  "it, or copy their exact words if they did."}
        run = self.run_tests({})
        if run.get("status") != "ran" or not run["total"] or run["passed"] < run["total"]:
            return {"allowed": False, "note": "Their current code does not pass all tests yet.", "run": run}
        self.ending = True
        return {"allowed": True, "note": "Say goodbye now: thank them, name one thing they did well, and end with "
                                         "\"Good luck!\". Ask nothing. The interview closes after this reply."}
