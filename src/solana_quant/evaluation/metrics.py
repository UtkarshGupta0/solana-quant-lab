"""Metrics for a completed replay ledger and its decoded decision records."""

from collections import Counter
from collections.abc import Iterable, Mapping
from contextlib import closing
from decimal import Context, Decimal

from solana_quant.simulator.ledger import Fill, Ledger, _add, _multiply, _subtract


def _sum(values: Iterable[Decimal]) -> Decimal:
    total = Decimal(0)
    for value in values:
        total = _add(total, value)
    return total


def metrics(ledger: Ledger, decisions: Iterable[Mapping]) -> dict:
    """Return trade statistics and execution outcome counts.

    A realized trade is a sell fill, including partial exits. Breakeven sells
    enter the hit-rate and expectancy denominators. Drawdown is the largest
    peak-to-trough decline in quote units, starting at initial cash. After
    each fill in ledger order, mark remaining positions at their mint's
    latest fill price. This curve samples equity at fills only.
    Execution rejects and no-fills count simulator outcomes in the decisions.
    """
    counts = Counter(
        execution["status"]
        for decision in decisions
        if (execution := decision.get("entry") or decision.get("execution"))
    )
    # The ledger has no public fill iterator. Read its persisted insertion order
    # and reuse its accounting for fee-inclusive realized P&L on each sell.
    (starting_cash,) = ledger._db.execute("SELECT starting_cash FROM balances").fetchone()
    fills = ledger._db.execute(
        "SELECT fill_id, mint, side, qty, price, fee, timestamp, reason_code, rule_version"
        " FROM fills ORDER BY rowid"
    )
    pnl = []
    fees = Decimal(0)
    peak = Decimal(starting_cash)
    drawdown = Decimal(0)
    marks = {}
    with closing(Ledger(":memory:", starting_cash)) as accounting:
        for row in fills:
            fill = Fill(*row[:3], *map(Decimal, row[3:6]), *row[6:])
            before = accounting.position(fill.mint)
            accounting.record_fill(fill)
            after = accounting.position(fill.mint)
            fees = _add(fees, fill.fee)
            if fill.side == "sell":
                pnl.append(_subtract(after.realized_pnl, before.realized_pnl))
            if after.qty:
                marks[fill.mint] = _multiply(after.qty, fill.price)
            else:
                marks.pop(fill.mint, None)
            equity = _add(accounting.cash, _sum(marks.values()))
            peak = max(peak, equity)
            drawdown = max(drawdown, _subtract(peak, equity))

    wins = [value for value in pnl if value > 0]
    losses = [value.copy_abs() for value in pnl if value < 0]
    gross_profit, gross_loss = _sum(wins), _sum(losses)
    divide = Context(prec=50).divide
    no_trades = {"value": None, "reason": "no_trades"}
    no_losses = {"value": None, "reason": "no_losses"}
    if not pnl:
        payoff_ratio = no_trades
    elif not losses:
        payoff_ratio = no_losses
    elif not wins:
        payoff_ratio = {"value": None, "reason": "no_wins"}
    else:
        payoff_ratio = divide(
            _multiply(gross_profit, Decimal(len(losses))),
            _multiply(gross_loss, Decimal(len(wins))),
        )
    profit_factor = divide(gross_profit, gross_loss) if losses else (no_losses if pnl else no_trades)
    return {
        "trade_count": len(pnl),
        "hit_rate": divide(Decimal(len(wins)), Decimal(len(pnl))) if pnl else no_trades,
        "payoff_ratio": payoff_ratio,
        "expectancy": divide(_sum(pnl), Decimal(len(pnl))) if pnl else no_trades,
        "profit_factor": profit_factor,
        "max_drawdown": drawdown,
        "fees_paid": fees,
        "fill_count": counts["FILLED"] + counts["PARTIAL"],
        "reject_count": counts["REJECTED"],
        "no_fill_count": counts["NO_FILL"],
    }
