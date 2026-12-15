import json

import pytest

from runner import worker as worker_module
from runner.loadtest import main, percentile, summarize, table_text

pytest.importorskip("moto")


@pytest.mark.parametrize("values,p,expected", [
    ([], 50, None),
    ([5], 95, 5),
    ([1, 2, 3, 4], 50, 2),
    (list(range(1, 101)), 95, 95),
    ([3, 1, 2], 100, 3),
])
def test_percentile(values, p, expected):
    assert percentile(values, p) == expected


def _run(lang, status="COMPLETE", created=0, started=100, finished=400, tests=("PASS",)):
    return {"language": lang, "status": status, "createdAt": created, "startedAt": started,
            "finishedAt": finished, "tests": [{"status": s} for s in tests]}


def test_summary_counts_failures_and_scale_out():
    items = [_run("python"), _run("python", tests=("PASS", "FAIL")), _run("cpp", status="FAILED"),
             {"language": "cpp", "status": "RUNNING", "createdAt": 0, "startedAt": 50}]
    workers = [{"s": 0, "running": 1, "desired": 1}, {"s": 40, "running": 1, "desired": 2},
               {"s": 95, "running": 2, "desired": 2}]
    result = summarize(items, 4, ["python", "cpp"], 2, 12.0, workers)
    assert (result["finished"], result["unfinished"]) == (3, 1)
    assert result["byLanguage"]["python"]["passed"] == 1 and result["byLanguage"]["python"]["failed"] == 1
    assert result["byLanguage"]["cpp"]["failed"] == 1
    assert result["all"]["waitMs"]["p50"] == 100 and result["all"]["totalMs"]["max"] == 400
    assert result["workers"] == {"atStart": 1, "most": 2, "firstScaleOutSeconds": 95, "timeline": workers}
    text = table_text(result)
    assert "3/4 finished" in text and "first scale-out after 95 s" in text


def test_local_run_end_to_end(tmp_path, monkeypatch):
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    before = (worker_module.RUN_WAIT_SECONDS, worker_module.log)
    out = tmp_path / "result.json"
    main(["--local", "--runs", "2", "--languages", "python", "--timeout", "60", "--out", str(out)])
    result = json.loads(out.read_text())
    assert result["finished"] == 2 and result["all"]["passed"] == 2 and result["mode"] == "local"
    assert (worker_module.RUN_WAIT_SECONDS, worker_module.log) == before  # put back afterwards
    import os
    assert "AWS_ACCESS_KEY_ID" not in os.environ


def test_bad_arguments():
    with pytest.raises(SystemExit):
        main(["--local", "--languages", "ruby"])
    with pytest.raises(SystemExit):
        main(["--local", "--runs", "0"])
