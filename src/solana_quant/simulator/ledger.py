"""SQLite accounting for simulated fills."""

import sqlite3
from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN
from pathlib import Path
from typing import Literal

_ZERO = Decimal(0)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS balances (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    starting_cash TEXT NOT NULL,
    cash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fills (
    fill_id TEXT NOT NULL UNIQUE,
    mint TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    qty TEXT NOT NULL,
    price TEXT NOT NULL,
    fee TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    rule_version TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
    mint TEXT PRIMARY KEY,
    qty TEXT NOT NULL,
    cost_basis TEXT NOT NULL,
    realized_pnl TEXT NOT NULL
);
"""


def _decimal(value: Decimal | str | int) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, str, int)):
        raise TypeError("expected Decimal, str, or int")
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError("expected a finite decimal")
    return result if result else _ZERO


def _add(left: Decimal, right: Decimal) -> Decimal:
    if not left:
        return right
    if not right:
        return left
    # Align both coefficients and leave room for a carry.
    precision = max(left.adjusted(), right.adjusted()) - min(
        left.as_tuple().exponent, right.as_tuple().exponent
    ) + 2
    return Context(prec=precision).add(left, right)


def _subtract(left: Decimal, right: Decimal) -> Decimal:
    return _add(left, right.copy_negate())


def _multiply(left: Decimal, right: Decimal) -> Decimal:
    if not left or not right:
        return _ZERO
    precision = len(left.as_tuple().digits) + len(right.as_tuple().digits)
    return Context(prec=precision).multiply(left, right)


def _divide(numerator: Decimal, denominator: Decimal, precision: int) -> Decimal:
    return Context(prec=max(50, precision), rounding=ROUND_HALF_EVEN).divide(numerator, denominator)


@dataclass(frozen=True)
class Fill:
    fill_id: str
    mint: str
    side: Literal["buy", "sell"]
    qty: Decimal
    price: Decimal
    fee: Decimal
    timestamp: str
    reason_code: str
    rule_version: str


@dataclass(frozen=True)
class Position:
    qty: Decimal = _ZERO
    cost_basis: Decimal = _ZERO
    realized_pnl: Decimal = _ZERO

    @property
    def average_cost(self) -> Decimal:
        """Fee-inclusive cost per unit, or zero for a closed position."""
        if not self.qty:
            return _ZERO
        return _divide(self.cost_basis, self.qty, len(self.cost_basis.as_tuple().digits))

    def unrealized_pnl(self, mark_price: Decimal | str | int) -> Decimal:
        mark = _decimal(mark_price)
        if mark < 0:
            raise ValueError("mark price must be nonnegative")
        return _subtract(_multiply(self.qty, mark), self.cost_basis)


class FillRejected(ValueError):
    """A fill would violate a cash or inventory constraint."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class Ledger:
    """Store fills and their resulting balances in one SQLite transaction.

    Supply starting_cash when creating a ledger. Reopening uses the persisted
    value and rejects a conflicting starting_cash. Close the ledger after use.
    """

    def __init__(self, path: str | Path, starting_cash: Decimal | str | int | None = None):
        initial = None if starting_cash is None else _decimal(starting_cash)
        if initial is not None and initial < 0:
            raise ValueError("starting_cash must be nonnegative")
        self._db = sqlite3.connect(path)
        try:
            self._db.executescript(_SCHEMA)
            with self._db:
                self._db.execute("BEGIN IMMEDIATE")
                row = self._db.execute("SELECT starting_cash FROM balances WHERE id = 1").fetchone()
                if row is None:
                    if initial is None:
                        raise ValueError("starting_cash is required for a new ledger")
                    self._db.execute("INSERT INTO balances VALUES (1, ?, ?)", (str(initial), str(initial)))
                elif initial is not None and initial != Decimal(row[0]):
                    raise ValueError("starting_cash differs from the persisted value")
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self._db.close()

    @property
    def cash(self) -> Decimal:
        return Decimal(self._db.execute("SELECT cash FROM balances WHERE id = 1").fetchone()[0])

    def position(self, mint: str) -> Position:
        row = self._db.execute(
            "SELECT qty, cost_basis, realized_pnl FROM positions WHERE mint = ?", (mint,)
        ).fetchone()
        return Position(*map(Decimal, row)) if row else Position()

    def record_fill(self, fill: Fill) -> Fill:
        """Return the persisted fill, including on replay of an existing ID."""
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute(
                """SELECT fill_id, mint, side, qty, price, fee, timestamp, reason_code, rule_version
                   FROM fills WHERE fill_id = ?""",
                (fill.fill_id,),
            ).fetchone()
            if row:
                return Fill(*row[:3], *map(Decimal, row[3:6]), *row[6:])

            qty, price, fee = map(_decimal, (fill.qty, fill.price, fill.fee))
            if qty <= 0 or price < 0 or fee < 0:
                raise ValueError("qty must be positive and price and fee must be nonnegative")
            if fill.side not in ("buy", "sell"):
                raise ValueError("side must be buy or sell")

            cash, position = self.cash, self.position(fill.mint)
            value = _multiply(qty, price)
            realized = position.realized_pnl
            if fill.side == "buy":
                debit = _add(value, fee)
                cash = _subtract(cash, debit)
                remaining = _add(position.qty, qty)
                basis = _add(position.cost_basis, debit)
            else:
                if qty > position.qty:
                    raise FillRejected("insufficient_quantity")
                proceeds = _subtract(value, fee)
                cash = _add(cash, proceeds)
                remaining = _subtract(position.qty, qty)
                # Allocate the smaller share first so rounding preserves small remainders.
                basis = _ZERO
                if remaining:
                    smaller_share = _divide(
                        _multiply(position.cost_basis, min(qty, remaining)), position.qty,
                        len(position.cost_basis.as_tuple().digits),
                    )
                    basis = smaller_share if remaining <= qty else _subtract(
                        position.cost_basis, smaller_share
                    )
                allocated = _subtract(position.cost_basis, basis)
                realized = _add(realized, _subtract(proceeds, allocated))

            if cash < 0:
                raise FillRejected("insufficient_cash")

            self._db.execute(
                """INSERT INTO fills (fill_id, mint, side, qty, price, fee, timestamp, reason_code, rule_version)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (fill.fill_id, fill.mint, fill.side, str(qty), str(price), str(fee),
                 fill.timestamp, fill.reason_code, fill.rule_version),
            )
            self._db.execute("UPDATE balances SET cash = ? WHERE id = 1", (str(cash),))
            self._db.execute(
                """INSERT INTO positions (mint, qty, cost_basis, realized_pnl) VALUES (?, ?, ?, ?)
                   ON CONFLICT(mint) DO UPDATE SET qty = excluded.qty, cost_basis = excluded.cost_basis,
                       realized_pnl = excluded.realized_pnl""",
                (fill.mint, str(remaining), str(basis), str(realized)),
            )
            return Fill(fill.fill_id, fill.mint, fill.side, qty, price, fee,
                        fill.timestamp, fill.reason_code, fill.rule_version)

    def reconcile(self) -> list[str]:
        """Compare persisted cash and inventory against an independent fill tally."""
        with self._db:
            self._db.execute("BEGIN")
            expected_cash, cash = map(_decimal, self._db.execute(
                "SELECT starting_cash, cash FROM balances WHERE id = 1"
            ).fetchone())
            quantities = {}
            violations = []
            for fill_id, mint, side, raw_qty, raw_price, raw_fee in self._db.execute(
                "SELECT fill_id, mint, side, qty, price, fee FROM fills"
            ):
                try:
                    qty, price, fee = map(_decimal, (raw_qty, raw_price, raw_fee))
                except (ValueError, ArithmeticError, TypeError):
                    violations.append(f"fill {fill_id}: invalid decimal")
                    continue
                if qty <= 0 or price < 0 or fee < 0:
                    violations.append(f"fill {fill_id}: invalid qty, price, or fee")
                    continue
                value = _multiply(qty, price)
                held = quantities.get(mint, _ZERO)
                if side == "buy":
                    expected_cash = _subtract(expected_cash, _add(value, fee))
                    quantities[mint] = _add(held, qty)
                else:
                    expected_cash = _add(expected_cash, _subtract(value, fee))
                    quantities[mint] = _subtract(held, qty)
            if cash != expected_cash:
                violations.append(f"cash: stored {cash}, expected {expected_cash}")
            stored = {
                mint: Decimal(qty) for mint, qty in self._db.execute("SELECT mint, qty FROM positions")
            }
            for mint in sorted(stored.keys() | quantities.keys()):
                actual, expected = stored.get(mint, _ZERO), quantities.get(mint, _ZERO)
                if actual != expected:
                    violations.append(f"qty for {mint}: stored {actual}, expected {expected}")
            return violations
