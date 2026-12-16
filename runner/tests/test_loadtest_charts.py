import json

import pytest

from runner.loadtest import summarize
from runner.tests.test_loadtest import _run

pytest.importorskip("matplotlib")
from runner import loadtest_charts  # noqa: E402


def _result(workers=None):
    items = [_run("python", created=1000 + i, started=1500 + 100 * i, finished=2000 + 200 * i) for i in range(10)]
    items += [_run("cpp", created=1000, started=3000, finished=5000, tests=("FAIL",))]
    items += [{"language": "cpp", "status": "RUNNING", "createdAt": 1000, "startedAt": 1200}]
    result = summarize(items, 12, ["python", "cpp"], 10, 9.0, workers or [], started_ms=1000)
    result["mode"] = "interview-runner-dev"
    return result


def test_per_run_rows_are_timed_from_the_start():
    rows = _result()["runs"]
    assert len(rows) == 11  # the unfinished run is left out
    first = rows[0]
    assert first == {"language": "python", "queuedS": 0.0, "waitMs": 500, "runMs": 500, "totalMs": 1000,
                     "passed": True}
    assert [r["passed"] for r in rows if r["language"] == "cpp"] == [False]


def test_the_run_at_a_rank_adds_up_to_its_total():
    rows = [r for r in _result()["runs"] if r["language"] == "python"]
    slow = loadtest_charts.at_rank(rows, 95)
    assert slow["waitMs"] + slow["runMs"] == slow["totalMs"] == max(r["totalMs"] for r in rows)


@pytest.mark.parametrize("workers", [None, [{"s": 0, "running": 1, "desired": 1}, {"s": 5, "running": 2, "desired": 3}]])
def test_charts_and_table_are_written(tmp_path, workers):
    path = tmp_path / "loadtest-1.json"
    path.write_text(json.dumps(_result(workers)))
    loadtest_charts.main([str(path), "--format", "svg"])
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["loadtest-1-latency.svg", "loadtest-1-table.md", "loadtest-1-timeline.svg", "loadtest-1.json"]
    assert "11/12 finished" in (tmp_path / "loadtest-1-table.md").read_text()


def test_an_older_result_only_gets_the_table(tmp_path, capsys):
    result = _result()
    del result["runs"]
    path = tmp_path / "old.json"
    path.write_text(json.dumps(result))
    loadtest_charts.main([str(path), "--out", str(tmp_path / "img")])
    assert [p.name for p in (tmp_path / "img").iterdir()] == ["old-table.md"]
    assert "no per-run rows" in capsys.readouterr().err
