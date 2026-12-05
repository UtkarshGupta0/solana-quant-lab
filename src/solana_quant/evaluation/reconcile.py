"""Verify persisted replay and comparison artifacts without writing to disk."""

import json
import sqlite3
from collections import Counter
from contextlib import closing
from decimal import Decimal, DecimalException
from pathlib import Path

from solana_quant.evaluation.reporting import report_decimal
from solana_quant.simulator.ledger import Position, _add, _decimal, _divide, _multiply, _subtract

DECISION_LOG_SCHEMA_VERSION = 2
FILLED = {"FILLED", "PARTIAL"}
UNFILLED = {"PENDING", "BLOCKED", "REJECTED", "NO_FILL"}
ARTIFACT_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, DecimalException, sqlite3.Error)


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_ledger(path: Path) -> tuple:
    # SQLite can create shared-memory sidecars even on a mode=ro WAL connection.
    # Require a closed rollback-journal ledger before opening the connection.
    with path.open("rb") as stream:
        header = stream.read(20)
    if 2 in header[18:20] or any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm")):
        raise ValueError("ledger.sqlite uses WAL. Checkpoint it, switch to DELETE journal mode and close it.")
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        balances = db.execute("SELECT starting_cash, cash FROM balances WHERE id = 1").fetchone()
        fills = db.execute("SELECT fill_id, mint, side, qty, price, fee FROM fills ORDER BY rowid").fetchall()
        positions = db.execute("SELECT mint, qty, cost_basis, realized_pnl FROM positions").fetchall()
    if balances is None:
        raise ValueError("ledger.sqlite has no balance row")
    return balances, fills, positions


def _result(violations: list[str], pending=()) -> dict:
    status = "violations" if violations else "incomplete" if pending else "ok"
    return {"status": status, "violations": violations + [f"pending order {key}" for key in sorted(pending)]}


def _expect(violations: list[str], label: str, actual, expected) -> None:
    if actual != expected:
        violations.append(f"{label}: expected {expected!r}, got {actual!r}")


def _account(cash: Decimal, before: Position, side: str, qty: Decimal, price: Decimal, fee: Decimal):
    value = _multiply(qty, price)
    if side == "buy":
        debit = _add(value, fee)
        return _subtract(cash, debit), Position(
            _add(before.qty, qty), _add(before.cost_basis, debit), before.realized_pnl,
        )
    proceeds = _subtract(value, fee)
    remaining = _subtract(before.qty, qty)
    basis = Decimal(0)
    if remaining > 0:
        smaller = _divide(
            _multiply(before.cost_basis, min(qty, remaining)), before.qty,
            len(before.cost_basis.as_tuple().digits),
        )
        basis = smaller if remaining <= qty else _subtract(before.cost_basis, smaller)
    realized = _add(before.realized_pnl, _subtract(proceeds, _subtract(before.cost_basis, basis)))
    return _add(cash, proceeds), Position(remaining, basis, realized)


def _recompute(cash, fills, violations):
    positions = {}
    realized = fees = Decimal(0)
    snapshots = [(cash, realized, [])]
    if cash < 0:
        violations.append("negative starting cash")
    for fill_id, mint, side, *amounts in fills:
        qty, price, fee = map(_decimal, amounts)
        if qty <= 0 or price < 0 or fee < 0 or side not in {"buy", "sell"}:
            raise ValueError(f"invalid ledger fill {fill_id}")
        before = positions.get(mint, Position())
        cash, after = _account(cash, before, side, qty, price, fee)
        if cash < 0 or after.qty < 0:
            violations.append(f"negative cash or quantity after fill {fill_id}")
        positions[mint] = after
        realized = _add(realized, _subtract(after.realized_pnl, before.realized_pnl))
        fees = _add(fees, fee)
        snapshots.append((cash, realized, sorted(mint for mint, pos in positions.items() if pos.qty)))
    return cash, positions, realized, fees, snapshots


def _check_log(records, fills, snapshots, buy_size, delayed, violations):
    by_id = {fill[0]: fill for fill in fills}
    references = Counter()
    pending = {}
    reserved = Decimal(0)
    fill_index = 0
    for line, record in enumerate(records, 1):
        label = f"decisions.jsonl line {line}"
        kind, mint = record["type"], record["mint"]
        if kind == "screening":
            execution, side = record.get("entry"), "buy"
        elif kind == "exit_intent":
            execution, side = record["execution"], "sell"
        elif kind == "settlement":
            execution, side = record["execution"], record["side"]
        else:
            raise ValueError(f"{label}: unknown record type {kind}")
        if execution is not None:
            status, fill_id, fee = (execution[key] for key in ("status", "fill_id", "fee"))
            if kind == "settlement":
                order_id = record["order_id"]
                timing = (mint, side, record["decision_time"], record["fill_time"])
                _expect(violations, f"{label} pending order", pending.pop(order_id, None), timing)
                if side == "buy":
                    reserved = _subtract(reserved, buy_size)
            if status == "PENDING":
                order_id = execution["order_id"]
                if order_id in pending or kind == "settlement":
                    violations.append(f"{label}: unexpected PENDING order {order_id}")
                pending[order_id] = (mint, side, execution["decision_time"], execution["fill_time"])
                if side == "buy":
                    reserved = _add(reserved, buy_size)
            if status in FILLED:
                if not isinstance(fill_id, str) or fill_id not in by_id:
                    violations.append(f"{label}: dangling fill_id {fill_id!r}")
                else:
                    references[fill_id] += 1
                    _, ledger_mint, ledger_side, qty, price, ledger_fee = by_id[fill_id]
                    for key, actual, expected in (
                        ("mint", mint, ledger_mint), ("side", side, ledger_side),
                        ("exact_qty", execution["exact_qty"], qty),
                        ("exact_price", execution["exact_price"], price), ("fee", fee, ledger_fee),
                    ):
                        _expect(violations, f"{label} {key}", actual, expected)
                    for key, exact in (("qty", qty), ("price", price)):
                        if kind == "settlement" or key in execution:
                            _expect(violations, f"{label} displayed {key}",
                                    execution[key], report_decimal(Decimal(exact)))
                    expected_id = fills[fill_index][0] if fill_index < len(fills) else None
                    _expect(violations, f"{label} fill order", fill_id, expected_id)
                    fill_index = min(fill_index + 1, len(fills))
            else:
                if status not in UNFILLED:
                    violations.append(f"{label}: unknown status {status}")
                for key in ("fill_id", "fee", "qty", "price", "exact_qty", "exact_price"):
                    actual = execution[key] if kind == "settlement" and key in {"qty", "price"} else execution.get(key)
                    _expect(violations, f"{label} unfilled {key}", actual, None)
        if delayed or "cash" in record or kind == "settlement":
            cash, realized, mints = snapshots[fill_index]
            for key, expected in (
                ("cash", report_decimal(cash)), ("realized_pnl", report_decimal(realized)),
                ("reserved_cash", report_decimal(reserved)),
                ("available_cash", report_decimal(_subtract(cash, reserved))), ("open_positions", mints),
            ):
                _expect(violations, f"{label} {key}", record[key], expected)

    for fill_id in by_id:
        count = references[fill_id]
        if count != 1:
            violations.append(f"fill {fill_id} has {count} references, expected 1")
    return pending


def verify_run(run: Path) -> dict:
    """Check one replay's log, ledger and reports."""
    violations = []
    pending = {}
    try:
        (initial, balance), fills, stored = _read_ledger(run / "ledger.sqlite")
        manifest = _read_json(run / "manifest.json")
        summary = _read_json(run / "summary.json")
        version = manifest.get("decision_log_schema_version", 1)
        if version != DECISION_LOG_SCHEMA_VERSION:
            raise ValueError(f"unsupported decision-log schema version {version}. Replay to generate v2 artifacts.")
        params = manifest["parameters"]
        initial = _decimal(initial)
        cash, positions, realized, fees, snapshots = _recompute(initial, fills, violations)
        _expect(violations, "manifest starting_cash", Decimal(params["starting_cash"]), initial)
        _expect(violations, "ledger cash", Decimal(balance), cash)
        _expect(violations, "ledger positions",
                {mint: Position(*map(Decimal, values)) for mint, *values in stored}, positions)
        _expect(violations, "summary trades", summary["trades"], len(fills))
        _expect(violations, "summary ending_cash", summary["ending_cash"], report_decimal(cash))
        _expect(violations, "summary realized_pnl", summary["realized_pnl"], report_decimal(realized))
        _expect(violations, "summary fees_paid", summary["fees_paid"], report_decimal(fees))
        _expect(violations, "summary open_positions", summary["open_positions"], {
            mint: {key: report_decimal(getattr(pos, key)) for key in ("qty", "cost_basis", "realized_pnl")}
            for mint, pos in positions.items() if pos.qty
        })
        if "metrics" in summary:
            _expect(violations, "summary metrics fees_paid", summary["metrics"]["fees_paid"], report_decimal(fees))
        with (run / "decisions.jsonl").open(encoding="utf-8") as log:
            pending = _check_log(
                map(json.loads, log), fills, snapshots, _decimal(params["buy_size"]),
                params["latency_seconds"] > 0, violations,
            )
    except ARTIFACT_ERRORS as error:
        violations.append(f"cannot reconcile run artifacts: {error}")
    return _result(violations, pending)


def verify_comparison(directory: Path) -> dict:
    """Check each comparison row against its reconciled child artifacts."""
    violations = []
    incomplete = []
    try:
        rows = _read_json(directory / "comparison.json")["rows"]
        if not rows:
            violations.append("comparison has no rows")
        children = set()
        for index, row in enumerate(rows, 1):
            name = row["artifacts"]
            if name != f"run-{index:03d}":
                violations.append(f"comparison row {index}: unexpected child directory {name!r}")
                continue
            child = directory / name
            children.add(name)
            result = verify_run(child)
            target = incomplete if result["status"] == "incomplete" else violations
            target.extend(f"{name}: {message}" for message in result["violations"])
            summary = _read_json(child / "summary.json")
            manifest = _read_json(child / "manifest.json")
            params = manifest["parameters"]
            expected = {
                **manifest["comparison_variant"],
                "artifacts": name, "strategy_sha256": manifest["strategy_sha256"],
                "fee_pct": params["fee_pct"], "latency_s": params["latency_seconds"],
                "realized_pnl": summary["realized_pnl"], "ending_cash": summary["ending_cash"],
                "metrics": summary["metrics"],
            }
            _expect(violations, f"comparison row {index} fields", sorted(row), sorted(expected))
            for key in sorted(row.keys() & expected.keys()):
                _expect(violations, f"comparison row {index} {key}", row[key], expected[key])
        _expect(violations, "comparison child directories", children,
                {child.name for child in directory.glob("run-*") if child.is_dir()})
    except ARTIFACT_ERRORS as error:
        violations.append(f"cannot reconcile comparison artifacts: {error}")
    status = "violations" if violations else "incomplete" if incomplete else "ok"
    return {"status": status, "violations": violations + incomplete}
