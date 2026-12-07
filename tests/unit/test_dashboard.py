import importlib.util
import json
import sqlite3
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from solana_quant.dashboard import Dashboard

_SPEC = importlib.util.spec_from_file_location(
    "dashboard_server", Path(__file__).resolve().parents[2] / "scripts/dashboard.py")
server_module = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(server_module)


def _jsonl(path, rows, tail=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows) + tail, encoding="utf-8")


def _event(kind, mint, source="x", **payload):
    return {"event_time": "2026-01-01T00:00:00+00:00", "kind": kind, "known_time": "2026-01-01T00:00:00+00:00",
            "mint": mint, "payload": payload, "schema_version": 1, "source": source}


@pytest.fixture
def run(tmp_path):
    run = tmp_path / "runs" / "pilot-a"
    _jsonl(run / "pilot.jsonl", [
        {"round": 1, "started": "2026-01-01T00:00:00+00:00", "finished": "2026-01-01T00:05:00+00:00",
         "tracked_count": 0, "exit_codes": {"feed": 0}, "helius_requests": 5, "helius_credits_estimate": 5},
        {"round": 2, "started": "2026-01-01T00:05:00+00:00", "finished": "2026-01-01T00:10:00+00:00",
         "tracked_count": 2, "exit_codes": {"feed": 0, "holders": 1}, "helius_requests": 9,
         "helius_credits_estimate": 30},
    ], tail='{"round": 3, "star')  # partially written line from a live writer
    _jsonl(run / "holders/runs.jsonl", [{"started_time": "2026-01-01T00:05:00+00:00", "requests": 4, "errors": 1,
                                         "snapshots": 2}])
    (run / "tokens").mkdir()
    (run / "tokens/round-2.txt").write_text("MintA\nMintB\n")
    (run / "tokens/round-2-bundle.txt").write_text("MintZ\n")  # pending list, not the tracked set
    _jsonl(run / "holders/events.jsonl", [_event("holder_snapshot", "MintA"), _event("collection_error", "MintB")])
    _jsonl(run / "bundle/events.jsonl", [_event("bundle", "MintA", complete=True),
                                         _event("bundle", "MintB", complete=False)])
    _jsonl(run / "authority/events.jsonl", [_event("mint_authority", "MintA"), _event("mint_authority", "MintB")])

    ledger = run / "compare/run-001/ledger.sqlite"
    ledger.parent.mkdir(parents=True)
    with sqlite3.connect(ledger) as connection:
        connection.execute("CREATE TABLE fills (fill_id TEXT, mint TEXT, side TEXT, qty TEXT, price TEXT, fee TEXT, "
                           "timestamp TEXT, reason_code TEXT, rule_version TEXT)")
        connection.executemany("INSERT INTO fills VALUES (?, ?, ?, ?, ?, ?, ?, 'filled', '1')", [
            ("1", "MintA", "buy", "10", "2", "0.1", "2026-01-01T00:06:00+00:00"),
            ("2", "MintA", "sell", "5", "3", "0.1", "2026-01-01T00:07:00+00:00"),
            ("3", "MintA", "sell", "5", "1", "0.1", "2026-01-01T00:08:00+00:00"),
        ])
    (run / "compare/comparison.json").write_text(json.dumps({"rows": [
        {"artifacts": "run-001", "kind": "strategy", "strategy": "s.toml", "fee_pct": "0.003", "latency_s": 0.0,
         "realized_pnl": "-0.3", "removed_gate": None,
         "metrics": {"fill_count": 3, "trade_count": 2, "fees_paid": "0.3", "max_drawdown": "1",
                     "hit_rate": "0.5", "profit_factor": {"reason": "no_trades", "value": None}}},
    ]}))
    (run / "eval").mkdir()
    (run / "eval/report.json").write_text(json.dumps({"baseline": "b", "split_counts": {}, "backends": {
        "b": {"enter": 0, "eligible": 9, "policy_comparison": {"mean_difference": 0.0, "interval_95": [0.0, 0.0],
                                                             "test_cohorts": 10, "descriptive_only": False}},
    }}))
    return run


def test_state_summarizes_run(run):
    dashboard = Dashboard(run.parent, repo=run.parent.parent)
    state = dashboard.state("pilot-a")
    pilot = state["pilot"]
    assert [row["round"] for row in pilot["rounds"]] == [1, 2]
    assert pilot["rounds"][1]["credits"] == 30 and pilot["rounds"][1]["failed"] == ["holders"]
    assert pilot["running"] is False and pilot["stop_reason"] is None
    assert state["collectors"]["holders"][0]["requests"] == 4
    coverage = state["coverage"]
    assert coverage["tracked"] == 2
    assert {row["name"]: row["covered"] for row in coverage["sources"]} == {
        "authority": 2, "bundle (complete)": 1, "prices": 0, "holders": 1,
    }
    assert coverage["errors"]["holders"] == 1
    row, = state["comparison"]["rows"]
    # Average cost 2.01/unit incl. buy fee: (5*3-0.1-10.05) + (5*1-0.1-10.05) = -0.3
    assert row["curve"][-1][1] == pytest.approx(float(row["pnl"]))
    assert [point[1] for point in row["curve"]] == pytest.approx([4.85, -0.3])
    assert row["profit_factor"] is None and row["hit_rate"] == "0.5"
    assert state["evaluation"]["backends"][0]["cohorts"] == 10
    assert state["orchestrator"]["objectives"] == [] and state["orchestrator"]["error"]
    assert state["git"]["commits"] == []


def test_event_tail_reads_only_appended_complete_lines(run):
    dashboard = Dashboard(run.parent, repo=run.parent.parent)
    assert dashboard.state("pilot-a")["coverage"]["sources"][3]["covered"] == 1
    with (run / "holders/events.jsonl").open("a") as stream:
        stream.write(json.dumps(_event("holder_snapshot", "MintB"), sort_keys=True)[:30])
    assert dashboard.state("pilot-a")["coverage"]["sources"][3]["covered"] == 1
    with (run / "holders/events.jsonl").open("a") as stream:
        stream.write(json.dumps(_event("holder_snapshot", "MintB"), sort_keys=True)[30:] + "\n")
    assert dashboard.state("pilot-a")["coverage"]["sources"][3]["covered"] == 2


@pytest.mark.parametrize("name", ["", "missing", "../pilot-a", "pilot-a/../pilot-a"])
def test_unknown_or_path_like_run_names_are_rejected(run, name):
    with pytest.raises(KeyError):
        Dashboard(run.parent, repo=run.parent.parent).state(name)


def test_http_routes(run):
    server = ThreadingHTTPServer(("127.0.0.1", 0), server_module._handler(Dashboard(run.parent, repo=run.parent.parent)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/") as response:
            assert b"Research monitor" in response.read()
        with urllib.request.urlopen(f"{base}/api/runs") as response:
            assert json.load(response) == {"runs": ["pilot-a"]}
        with urllib.request.urlopen(f"{base}/api/state?run=pilot-a") as response:
            assert json.load(response)["run"] == "pilot-a"
        for path in ("/api/state?run=..%2Fx", "/nope"):
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(base + path)
            assert error.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
