import json
import shutil
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from solana_quant.cli import main
from solana_quant.evaluation.reconcile import verify_run
from solana_quant.evaluation.replay_runner import run_replay
from solana_quant.evaluation.reporting import report_decimal

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/replay/screening.jsonl"
STRATEGY = ROOT / "configs/strategies/bramo-v1.toml"
EXITS = ROOT / "configs/strategies/bramo-v1-exits.toml"


@pytest.fixture(scope="module")
def clean_run(tmp_path_factory):
    directory = tmp_path_factory.mktemp("reconcile")
    assert main([
        "replay", "--fixture", str(FIXTURE), "--strategy", str(STRATEGY), "--exits", str(EXITS),
        "--out", str(directory), "--latency-seconds", "1",
    ]) == 0
    return directory


@pytest.fixture
def copied_run(clean_run, tmp_path):
    return shutil.copytree(clean_run, tmp_path / "copied ?#%")


def _lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def _write_lines(path, lines):
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))


@pytest.mark.parametrize(
    ("field", "replacement", "message"),
    [
        ("fee", "0", "fee"),
        ("exact_qty", "1", "exact_qty"),
        ("exact_price", "1", "exact_price"),
        ("fill_id", "missing", "dangling fill_id"),
        ("qty", "99.00000000", "displayed qty"),
        ("price", "99.00000000", "displayed price"),
    ],
)
def test_execution_mutation(copied_run, field, replacement, message):
    log = copied_run / "decisions.jsonl"
    records = _lines(log)
    execution = next(record["execution"] for record in records if record["type"] == "settlement")
    execution[field] = replacement
    _write_lines(log, records)
    result = verify_run(copied_run)
    assert result["status"] == "violations"
    assert any(message in error for error in result["violations"])


@pytest.mark.parametrize(("duplicate", "count"), [(False, 0), (True, 2)])
def test_fill_reference_count(copied_run, duplicate, count):
    log = copied_run / "decisions.jsonl"
    records = _lines(log)
    index = next(index for index, record in enumerate(records) if record["type"] == "settlement")
    execution = records[index]["execution"]
    if duplicate:
        records.insert(index, records[index])
    else:
        records.pop(index)
    _write_lines(log, records)
    result = verify_run(copied_run)
    assert result["status"] == "violations"
    assert f'fill {execution["fill_id"]} has {count} references, expected 1' in result["violations"]


@pytest.mark.parametrize("field", ["ending_cash", "realized_pnl", "fees_paid", "open_positions"])
def test_summary_mutation(copied_run, field):
    path = copied_run / "summary.json"
    summary = json.loads(path.read_text())
    summary[field] = "999.00000000"
    path.write_text(json.dumps(summary))
    result = verify_run(copied_run)
    assert result["status"] == "violations"
    assert any(f"summary {field}" in error for error in result["violations"])


def test_pending_order_returns_incomplete(copied_run, capsys):
    log = copied_run / "decisions.jsonl"
    records = _lines(log)
    final = records[-1]
    records.append({
        "type": "screening", "mint": "unsettled",
        "cash": final["cash"], "realized_pnl": final["realized_pnl"], "open_positions": final["open_positions"],
        "reserved_cash": "25.00000000", "available_cash": report_decimal(Decimal(final["cash"]) - 25),
        "entry": {
            "status": "PENDING", "fee": None, "fill_id": None,
            "order_id": "last", "decision_time": "2026-01-01T01:00:00+00:00",
            "fill_time": "2026-01-01T01:00:01+00:00",
        },
    })
    _write_lines(log, records)
    assert main(["verify-run", "--run", str(copied_run)]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "incomplete", "violations": ["pending order last"],
    }


def test_read_only_verification(copied_run, capsys):
    before = {path.name: path.read_bytes() for path in copied_run.iterdir()}
    copied_run.chmod(0o555)
    (copied_run / "ledger.sqlite").chmod(0o444)
    try:
        assert main(["verify-run", "--run", str(copied_run)]) == 0
        assert json.loads(capsys.readouterr().out) == {"status": "ok", "violations": []}
        assert {path.name: path.read_bytes() for path in copied_run.iterdir()} == before
    finally:
        copied_run.chmod(0o755)


def test_missing_ledger_is_never_created(copied_run):
    (copied_run / "ledger.sqlite").unlink()
    before = set(copied_run.iterdir())
    result = verify_run(copied_run)
    assert result["status"] == "violations"
    assert "ledger.sqlite" in result["violations"][0]
    assert set(copied_run.iterdir()) == before


def test_wal_mode_is_rejected_without_creating_sidecars(copied_run):
    connection = sqlite3.connect(copied_run / "ledger.sqlite")
    try:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        before = {path.name: path.read_bytes() for path in copied_run.iterdir()}
        result = verify_run(copied_run)
        assert result["status"] == "violations"
        assert "WAL" in result["violations"][0]
        assert {path.name: path.read_bytes() for path in copied_run.iterdir()} == before
    finally:
        connection.close()


def test_automatic_replay_verification_after_writing(monkeypatch, tmp_path, capsys):
    def corrupt(*args, **kwargs):
        run_replay(*args, **kwargs)
        (tmp_path / "ledger.sqlite").unlink()

    monkeypatch.setattr("solana_quant.cli.run_replay", corrupt)
    assert main([
        "replay", "--fixture", str(FIXTURE), "--strategy", str(STRATEGY), "--exits", str(EXITS),
        "--out", str(tmp_path),
    ]) == 1
    assert (tmp_path / "summary.json").is_file()
    assert (tmp_path / "manifest.json").is_file()
    assert json.loads(capsys.readouterr().out)["status"] == "violations"


@pytest.mark.parametrize("status", ["BLOCKED", "REJECTED", "NO_FILL"])
def test_unfilled_execution_cannot_reference_fill(copied_run, status):
    log = copied_run / "decisions.jsonl"
    records = _lines(log)
    execution = next(record["execution"] for record in records if record["type"] == "settlement")
    execution["status"] = status
    _write_lines(log, records)
    result = verify_run(copied_run)
    assert result["status"] == "violations"
    assert any("unfilled fill_id" in error for error in result["violations"])


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ("UPDATE balances SET cash = '1'", "ledger cash"),
        ("UPDATE balances SET starting_cash = '0'", "negative cash"),
        ("UPDATE positions SET cost_basis = '0'", "ledger positions"),
        ("UPDATE positions SET realized_pnl = '999'", "ledger positions"),
    ],
)
def test_ledger_recomputation(copied_run, query, message):
    connection = sqlite3.connect(copied_run / "ledger.sqlite")
    try:
        with connection:
            connection.execute(query)
    finally:
        connection.close()
    result = verify_run(copied_run)
    assert result["status"] == "violations"
    assert any(message in error for error in result["violations"])
