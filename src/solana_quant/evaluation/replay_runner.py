"""Replay events offline in replay order.

At each event's known_time, screen its mint if it is neither held nor
pending. A pass can submit a flat 25-unit simulated buy if DailyRiskGuard
permits entry. A buy needs a verifiable watcher snapshot at fill time and
a FILLED or PARTIAL outcome to open a position. Evaluate held positions with
the watcher on eligible events and route exit intents through simulate.
Failed exits leave the position and prior watcher state available for retry.

Defaults are 1,000 cash units, zero latency, 0.3% fees, a 1% pool cap,
5% slippage, and 60 seconds of freshness for fields other than the irreversible authorities.
Orders with positive latency settle in fill-time order before decisions at
that time. Pending buys reserve cash and an open-position slot. Pending
exits keep their positions held and suppress further exit intents. Replay
drains pending orders before writing the summary. For positive latency the
decision log also records order timing, settlement outcomes and cash state.
"""

import hashlib
import json
from collections import Counter, deque
from collections.abc import Mapping
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from decimal import Context, Decimal, InvalidOperation
from pathlib import Path

from solana_quant import __version__, screening, watcher
from solana_quant.data import load_fixture, replay
from solana_quant.decision import RulesBackend, admit, entry_request
from solana_quant.decision.types import _ReplayEntryContext
from solana_quant.evaluation.metrics import metrics
from solana_quant.evaluation.reconcile import DECISION_LOG_SCHEMA_VERSION
from solana_quant.evaluation.reporting import report_decimal
from solana_quant.features import FieldValue, MarketState, MarketStateConfig, default_max_ages
from solana_quant.screening.engine import DERIVED_INPUTS
from solana_quant.simulator.execution import (
    ExecutionParams,
    ExecutionResult,
    ExecutionStatus,
    Order,
    simulate,
)
from solana_quant.simulator.ledger import Fill, Ledger, Position, _add, _multiply, _subtract

BUY_SIZE = Decimal(25)
DEFAULT_CASH = Decimal(1000)
DEFAULT_EXECUTION = ExecutionParams(timedelta(0), Decimal("0.01"), Decimal("0.003"))
DEFAULT_SLIPPAGE = Decimal("0.05")
DEFAULT_MAX_AGE_SECONDS = 60
WATCH_AND_EXECUTION_FIELDS = {
    "price_usd", "liquidity_usd", "creator_sells_since_entry",
    "top10_single_holder_sale_pct_of_supply", "buys_5m", "sells_5m",
    "reserve_quote", "reserve_token",
}
FILL_STATUSES = {ExecutionStatus.FILLED, ExecutionStatus.PARTIAL}


@dataclass
class Holding:
    position: watcher.WatchedPosition
    original_qty: Decimal
    state: watcher.WatcherState


@dataclass(frozen=True)
class PendingOrder:
    order: Order
    fill_time: datetime
    exit_reason: str | None = None
    exit_state: watcher.WatcherState | None = None

    def timing(self) -> dict:
        return {
            "order_id": self.order.order_id,
            "decision_time": self.order.decision_time.isoformat(),
            "fill_time": self.fill_time.isoformat(),
        }


class ReplayLedger(Ledger):
    """Expose the recorded fill's exact price for settlement logging."""

    last_fill: Fill | None = None

    def record_fill(self, fill: Fill) -> Fill:
        self.last_fill = super().record_fill(fill)
        return self.last_fill


def _json(record: dict) -> str:
    return json.dumps(record, sort_keys=True, allow_nan=False) + "\n"


def _execution_record(result: ExecutionResult, ledger: ReplayLedger) -> dict:
    fill = ledger.last_fill if result.status in FILL_STATUSES else None
    return {
        "status": result.status,
        "reason": result.reason,
        "fill_id": fill.fill_id if fill else None,
        "fee": str(fill.fee) if fill else None,
        "exact_qty": str(fill.qty) if fill else None,
        "exact_price": str(fill.price) if fill else None,
        "eval_time": result.eval_time.isoformat(),
    }


def _entry_snapshot(market: MarketState, mint: str, t: datetime) -> watcher.WatchedPosition | None:
    values = []
    for field in ("price_usd", "liquidity_usd"):
        observation = market.require(mint, t, field)
        if not isinstance(observation, FieldValue):
            return None
        try:
            value = Decimal(str(observation.value))
        except InvalidOperation:
            return None
        if not value.is_finite() or value <= 0:
            return None
        values.append(value)
    return watcher.WatchedPosition(mint, t, *values)


def run_replay(
    fixture: Path,
    strategy: str | Path | screening.ScreeningConfig | None,
    exits: Path,
    out: Path,
    *,
    starting_cash: Decimal = DEFAULT_CASH,
    execution: ExecutionParams = DEFAULT_EXECUTION,
    max_slippage_pct: Decimal = DEFAULT_SLIPPAGE,
    max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS,
    max_age: Mapping[str, timedelta | None] | None = None,
    comparison_variant: dict | None = None,
) -> None:
    """Write a replay into a fresh set of output files.

    Summary money and quantities are rounded to eight decimal places.
    Pass an in-memory screening config for ablations or None for a cash baseline.
    Trades count ledger fills. A gate's rejection count includes abstentions.
    A supplied max_age mapping overrides defaults for fields used by the run.
    """
    if not starting_cash.is_finite() or starting_cash < 0:
        raise ValueError("starting cash must be finite and nonnegative")
    if not max_slippage_pct.is_finite() or max_slippage_pct < 0:
        raise ValueError("max slippage must be finite and nonnegative")
    if not execution.max_pool_fraction.is_finite() or not 0 < execution.max_pool_fraction <= 1:
        raise ValueError("max pool fraction must be in (0, 1]")
    if not execution.fee_pct.is_finite() or not 0 <= execution.fee_pct < 1:
        raise ValueError("fee must be in [0, 1)")
    if execution.latency < timedelta(0) or max_age_seconds < 0:
        raise ValueError("latency and max age must be nonnegative")

    strategy_config = screening.load_config(strategy) if isinstance(strategy, (str, Path)) else strategy
    backend = (
        RulesBackend(strategy_config, _replay_empty_pass=True) if strategy_config is not None else None
    )
    gates_config = strategy_config.gates if strategy_config is not None else ()
    exit_config = watcher.load_config(exits)
    fields = WATCH_AND_EXECUTION_FIELDS | {
        field for gate in gates_config for field in DERIVED_INPUTS.get(gate.field, (gate.field,))
    }
    ages = default_max_ages(fields, max_age_seconds)
    if max_age is not None:
        ages.update((field, max_age[field]) for field in ages.keys() & max_age.keys())
    events = list(replay(load_fixture(fixture)))
    market_config = MarketStateConfig(ages)
    market = MarketState(events, market_config)
    manifest = {
        "decision_log_schema_version": DECISION_LOG_SCHEMA_VERSION,
        "fixture_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
        "strategy_sha256": strategy_config.rule_version if strategy_config is not None else None,
        "exits_sha256": exit_config.rule_version,
        "package_version": __version__,
        "parameters": {
            "starting_cash": str(starting_cash),
            "buy_size": str(BUY_SIZE),
            "latency_seconds": execution.latency.total_seconds(),
            "max_pool_fraction": str(execution.max_pool_fraction),
            "fee_pct": str(execution.fee_pct),
            "max_slippage_pct": str(max_slippage_pct),
            "max_age_seconds": market_config.max_age_seconds,
        },
    }

    if comparison_variant is not None:
        manifest["comparison_variant"] = comparison_variant

    out.mkdir(parents=True, exist_ok=True)
    ledger_path = out / "ledger.sqlite"
    decisions_path = out / "decisions.jsonl"
    summary_path = out / "summary.json"
    manifest_path = out / "manifest.json"
    for path in (ledger_path, decisions_path, summary_path, manifest_path):
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"replay output already exists: {path}")
    ledger_path.touch(exist_ok=False)

    guard = watcher.DailyRiskGuard(exit_config)
    rejected = Counter({gate.name: 0 for gate in gates_config})
    holdings: dict[str, Holding] = {}
    realized_pnl = Decimal(0)
    trades = 0
    fees_paid = Decimal(0)

    delayed = execution.latency > timedelta(0)
    # Replay events are ordered by known_time, and latency is constant.
    pending: deque[PendingOrder] = deque()
    pending_buys: set[str] = set()
    pending_exits: set[str] = set()
    reserved = Decimal(0)

    with (
        closing(ReplayLedger(ledger_path, starting_cash)) as ledger,
        decisions_path.open("x", encoding="utf-8") as log,
    ):
        def cash_state() -> dict:
            return {
                "cash": report_decimal(ledger.cash),
                "reserved_cash": report_decimal(reserved),
                "available_cash": report_decimal(_subtract(ledger.cash, reserved)),
                "open_positions": sorted(holdings),
                "realized_pnl": report_decimal(realized_pnl),
            }

        def apply_buy(mint: str, snapshot: watcher.WatchedPosition, result: ExecutionResult) -> None:
            nonlocal trades, fees_paid
            assert ledger.last_fill is not None
            fees_paid = _add(fees_paid, ledger.last_fill.fee)
            holdings[mint] = Holding(snapshot, result.qty, watcher.WatcherState(market))
            trades += 1

        def apply_exit(
            mint: str, before: Position, result: ExecutionResult, reason: str, state: watcher.WatcherState
        ) -> None:
            nonlocal trades, realized_pnl, fees_paid
            assert ledger.last_fill is not None
            fees_paid = _add(fees_paid, ledger.last_fill.fee)
            trades += 1
            after = ledger.position(mint)
            delta = _subtract(after.realized_pnl, before.realized_pnl)
            realized_pnl = _add(realized_pnl, delta)
            guard.record_realized_pnl(result.eval_time, delta)
            if not after.qty:
                del holdings[mint]
                return
            holding = holdings[mint]
            stages = holding.state.stages_taken
            if reason.startswith("take_profit_"):
                stages = tuple(sorted((*stages, int(reason.rsplit("_", 1)[1]))))
            holding.state = replace(
                holding.state,
                peak_price=state.peak_price,
                stages_taken=stages,
                remaining_fraction=Context(prec=50).divide(after.qty, holding.original_qty),
            )

        def settle(item: PendingOrder) -> None:
            nonlocal reserved
            order = item.order
            mint = order.mint
            snapshot = None
            before = ledger.position(mint)
            if order.side == "buy":
                pending_buys.remove(mint)
                reserved = _subtract(reserved, order.size)
                snapshot = _entry_snapshot(market, mint, item.fill_time)
            else:
                pending_exits.remove(mint)

            fill = None
            if order.side == "buy" and snapshot is None:
                outcome = {
                    "status": "BLOCKED", "reason": "invalid_entry_snapshot", "fill_id": None,
                    "fee": None, "exact_qty": None, "exact_price": None,
                    "eval_time": item.fill_time.isoformat(),
                }
            else:
                result = simulate(order, market, ledger, execution)
                outcome = _execution_record(result, ledger)
                if result.status in FILL_STATUSES:
                    fill = ledger.last_fill
                    if snapshot is not None:
                        apply_buy(mint, snapshot, result)
                    else:
                        assert item.exit_reason is not None and item.exit_state is not None
                        apply_exit(mint, before, result, item.exit_reason, item.exit_state)
            log.write(_json({
                "type": "settlement", "mint": mint, "side": order.side,
                "time": item.fill_time.isoformat(), **item.timing(),
                "execution": {
                    **outcome, "qty": report_decimal(fill.qty) if fill else None,
                    "price": report_decimal(fill.price) if fill else None,
                },
                **cash_state(),
            }))

        for event in events if backend is not None else ():
            mint, t = event.mint, event.known_time
            while pending and pending[0].fill_time <= t:
                settle(pending.popleft())
            if mint in pending_buys or mint in pending_exits:
                continue
            if mint not in holdings:
                verdict = backend.evaluate(market, mint, t)
                gates = []
                for gate in verdict.gates:
                    if gate.outcome != "pass":
                        rejected[gate.gate] += 1
                    gates.append({
                        "gate": gate.gate,
                        "outcome": gate.outcome,
                        "reason": gate.reason or ("threshold_not_met" if gate.outcome == "fail" else None),
                    })
                record = {
                    "type": "screening", "mint": mint, "time": t.isoformat(),
                    "passed": verdict.passed, "gates": gates, "rule_version": verdict.rule_version,
                }
                if verdict.passed:
                    snapshot = None
                    if not guard.allows_entry(t, len(holdings) + len(pending_buys)):
                        record["entry"] = {"status": "BLOCKED", "reason": "daily_risk_guard"}
                    elif delayed and _subtract(ledger.cash, reserved) < BUY_SIZE:
                        record["entry"] = {"status": "BLOCKED", "reason": "insufficient_cash"}
                    elif not delayed and (snapshot := _entry_snapshot(market, mint, t)) is None:
                        record["entry"] = {"status": "BLOCKED", "reason": "invalid_entry_snapshot"}
                    else:
                        context = _ReplayEntryContext(
                            mint=mint, as_of=t, order_id=f"{event.dedup_key}:buy", ticket=BUY_SIZE,
                            max_slippage_pct=max_slippage_pct, held=mint in holdings,
                            pending=mint in pending_buys or mint in pending_exits, guard_allows=True,
                            cash=ledger.cash, reserved_cash=reserved, snapshot_valid=snapshot is not None,
                            strategy_config=strategy_config, verdict=verdict, delayed=delayed,
                        )
                        request = entry_request(market, mint, t, context, fields)
                        order = admit(backend.decide(request), context)
                        if order is not None and delayed:
                            item = PendingOrder(order, t + execution.latency)
                            pending.append(item)
                            pending_buys.add(mint)
                            reserved = _add(reserved, order.size)
                            record["entry"] = {"status": "PENDING", **item.timing()}
                        elif order is not None:
                            assert snapshot is not None
                            result = simulate(order, market, ledger, execution)
                            record["entry"] = _execution_record(result, ledger)
                            if result.status in FILL_STATUSES:
                                apply_buy(mint, snapshot, result)
                if "entry" in record:
                    record["entry"].setdefault("fill_id", None)
                    record["entry"].setdefault("fee", None)
                if delayed:
                    record.update(cash_state())
                log.write(_json(record))
                continue

            holding = holdings[mint]
            if t < holding.position.entered_at:
                continue
            decision = watcher.evaluate(holding.position, holding.state, t, exit_config)
            if not decision.intents:
                holding.state = decision.state
                continue
            for index, intent in enumerate(decision.intents):
                before = ledger.position(mint)
                size = before.qty if decision.state.exit_requested else min(
                    before.qty, _multiply(holding.original_qty, intent.fraction_of_original)
                )
                order = Order(f"{event.dedup_key}:sell:{index}", mint, "sell", t, size, max_slippage_pct)
                record = {
                    "type": "exit_intent", "mint": mint, "time": t.isoformat(),
                    "reason": intent.reason, "rule_version": intent.rule_version,
                    "fraction_of_original": str(intent.fraction_of_original),
                }
                if delayed:
                    item = PendingOrder(order, t + execution.latency, intent.reason, decision.state)
                    pending.append(item)
                    pending_exits.add(mint)
                    record["execution"] = {"status": "PENDING", "fill_id": None, "fee": None, **item.timing()}
                    log.write(_json({**record, **cash_state()}))
                    break
                result = simulate(order, market, ledger, execution)
                log.write(_json({**record, "execution": _execution_record(result, ledger)}))
                if result.status in FILL_STATUSES:
                    apply_exit(mint, before, result, intent.reason, decision.state)
                    if mint not in holdings:
                        break

        while pending:
            settle(pending.popleft())

        summary = {
            "trades": trades,
            "fees_paid": report_decimal(fees_paid),
            "realized_pnl": report_decimal(realized_pnl),
            "ending_cash": report_decimal(ledger.cash),
            "open_positions": {
                mint: {
                    field: report_decimal(value)
                    for field, value in asdict(ledger.position(mint)).items()
                }
                for mint in holdings
            },
            "rejected_per_gate": dict(rejected),
        }

        if comparison_variant is not None:
            log.flush()
            with decisions_path.open(encoding="utf-8") as decisions:
                summary["metrics"] = {
                    key: report_decimal(value) if isinstance(value, Decimal) else value
                    for key, value in metrics(ledger, map(json.loads, decisions)).items()
                }

    for path, record in ((summary_path, summary), (manifest_path, manifest)):
        with path.open("x", encoding="utf-8") as stream:
            stream.write(_json(record))
