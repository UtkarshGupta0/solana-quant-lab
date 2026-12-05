"""Point-in-time evaluation of entry decision policies."""

import json
import tomllib
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from decimal import Context, Decimal
from math import ceil, log
from pathlib import Path
from random import Random
from statistics import mean

from solana_quant import screening, watcher
from solana_quant.data import Event, load_fixture, replay
from solana_quant.decision.bridge import ENTRY_FEATURES, entry_request
from solana_quant.decision.jev import ArchiveBackend, JevBackend
from solana_quant.decision.logistic import LogisticBackend
from solana_quant.decision.router import RouterBackend
from solana_quant.decision.rules import RulesBackend
from solana_quant.decision.types import Decision, DecisionRequest, EntryContext, _json_default
from solana_quant.evaluation.replay_runner import (
    BUY_SIZE,
    DEFAULT_CASH,
    DEFAULT_EXECUTION,
    DEFAULT_MAX_AGE_SECONDS,
    DEFAULT_SLIPPAGE,
    FILL_STATUSES,
    WATCH_AND_EXECUTION_FIELDS,
    _entry_snapshot,
)
from solana_quant.features import FieldValue, MarketState, MarketStateConfig, default_max_ages
from solana_quant.screening.config import is_number
from solana_quant.simulator.execution import ExecutionParams, ExecutionResult, Order, _reserves, simulate
from solana_quant.simulator.ledger import Ledger, _multiply, _subtract

BASELINE = "bramo-v1-nowallets"
HORIZON = timedelta(hours=6)
THIN_INTERVAL = timedelta(minutes=5)
SECONDARY = {"30m": timedelta(minutes=30), "2h": timedelta(hours=2)}


def _observed(market: MarketState, mint: str, t: datetime, name: str) -> object:
    field = market.require(mint, t, name)
    return field.value if isinstance(field, FieldValue) else None


def build_requests(
    events: Iterable[Event], market: MarketState, reference: screening.ScreeningConfig,
) -> Iterator[DecisionRequest]:
    last: dict[str, datetime] = {}
    for event in replay(events):
        # prepare-data normalizes holder_snapshot to snapshot and retains the source.
        if event.source != "helius_holders" or event.kind not in {"holder_snapshot", "snapshot"}:
            continue
        mint, t = event.mint, event.known_time
        if mint in last and t - last[mint] < THIN_INTERVAL:
            continue
        fields = market.as_of(mint, t)
        age = fields.get("token_age_min")
        if age is None or not is_number(age.value) or age.value < 10:
            continue
        last[mint] = t

        context = EntryContext(
            mint=mint, as_of=t, order_id=f"{event.dedup_key}:buy", ticket=BUY_SIZE,
            max_slippage_pct=DEFAULT_SLIPPAGE, held=False, pending=False, guard_allows=True,
            cash=DEFAULT_CASH, reserved_cash=Decimal(0), snapshot_valid=_entry_snapshot(market, mint, t) is not None,
            strategy_config=reference, verdict=screening.screen(market, mint, t, reference),
            mint_authority_revoked=_observed(market, mint, t, "mint_authority_revoked") is True,
            freeze_authority_revoked=_observed(market, mint, t, "freeze_authority_revoked") is True,
            liquidity_usd=_observed(market, mint, t, "liquidity_usd"),
        )
        yield entry_request(market, mint, t, context, ENTRY_FEATURES)


@dataclass(frozen=True)
class Outcome:
    label: int | None
    label_time: datetime | None
    reason: str | None
    net_pnl: Decimal | None = None

    @classmethod
    def realized(cls, pnl: Decimal, time: datetime, reason: str | None = None) -> "Outcome":
        return cls(int(pnl > 0), time, reason, pnl)


@dataclass(frozen=True)
class Label:
    primary: Outcome
    secondary: dict[str, Outcome]


class Counterfactuals:
    """Price each request and horizon in a separate ledger."""

    def __init__(
        self, events: Iterable[Event], market: MarketState, exits: watcher.ExitConfig,
        execution: ExecutionParams = DEFAULT_EXECUTION,
    ) -> None:
        timeline: dict[str, list[datetime]] = defaultdict(list)
        self.end = None
        for event in replay(events):
            times = timeline[event.mint]
            if not times or times[-1] != event.known_time:
                times.append(event.known_time)
            self.end = event.known_time
        self.times = dict(timeline)
        self.market = market
        self.exits = exits
        self.execution = execution

    def label(self, request: DecisionRequest) -> Label:
        return Label(
            self._trade(request),
            {name: self._trade(request, delay) for name, delay in SECONDARY.items()},
        )

    def _trade(self, request: DecisionRequest, fixed_exit: timedelta | None = None) -> Outcome:
        mint, start = request.mint, request.as_of
        entered = start + self.execution.latency
        censored = Outcome(None, None, "censored")
        if self.end is None or entered > self.end:
            return censored
        snapshot = _entry_snapshot(self.market, mint, entered)
        if snapshot is None:
            return Outcome(None, entered, "no_fill")

        with closing(Ledger(":memory:", DEFAULT_CASH)) as ledger:
            buy = simulate(Order("buy", mint, "buy", start, BUY_SIZE, DEFAULT_SLIPPAGE),
                           self.market, ledger, self.execution)
            if buy.status not in FILL_STATUSES:
                return Outcome(None, entered, "no_fill")

            sell_index = 0

            def sell(t: datetime, size: Decimal, params: ExecutionParams = self.execution) -> ExecutionResult:
                nonlocal sell_index
                sell_index += 1
                order = Order(f"sell:{sell_index}", mint, "sell", t, size, DEFAULT_SLIPPAGE)
                return simulate(order, self.market, ledger, params)

            if fixed_exit is not None:
                t = start + fixed_exit
                if t < entered:
                    return Outcome(None, entered, "no_fill")
                if t + self.execution.latency > self.end:
                    return censored
                fill = sell(t, buy.qty)
                if fill.status not in FILL_STATUSES:
                    return Outcome(None, fill.eval_time, "no_fill")
                return Outcome.realized(ledger.position(mint).realized_pnl, fill.eval_time)

            horizon = start + HORIZON
            state = watcher.WatcherState(self.market)
            last_valid = entered
            busy_until = entered
            times = self.times.get(mint, ())
            # The terminal liquidation owns the horizon timestamp.
            for index in range(bisect_right(times, entered), bisect_left(times, horizon)):
                t = times[index]
                if not isinstance(_reserves(self.market, mint, t), str):
                    last_valid = t
                if t < busy_until or t + self.execution.latency > min(self.end, horizon):
                    continue
                decision = watcher.evaluate(snapshot, state, t, self.exits)
                state = replace(state, peak_price=decision.state.peak_price)
                for intent in decision.intents:
                    before = ledger.position(mint)
                    size = before.qty if decision.state.exit_requested else min(
                        before.qty, _multiply(buy.qty, intent.fraction_of_original),
                    )
                    fill = sell(t, size)
                    busy_until = fill.eval_time
                    if fill.status in FILL_STATUSES:
                        after = ledger.position(mint)
                        if not after.qty:
                            return Outcome.realized(_subtract(ledger.cash, DEFAULT_CASH), fill.eval_time)
                        stages = state.stages_taken
                        if intent.reason.startswith("take_profit_"):
                            stages = (*stages, int(intent.reason[-1]))
                        state = replace(
                            state, stages_taken=stages,
                            remaining_fraction=Context(prec=50).divide(after.qty, buy.qty),
                        )
                    if self.execution.latency:
                        break

            if self.end < horizon:
                return censored
            # The horizon closes the label using the last executable pool snapshot.
            # Price the liquidation at that snapshot without looking beyond the horizon.
            if not isinstance(_reserves(self.market, mint, horizon), str):
                last_valid = horizon
            sell(last_valid, ledger.position(mint).qty, replace(self.execution, latency=timedelta(0)))
            residual = "residual" if ledger.position(mint).qty else None
            return Outcome.realized(_subtract(ledger.cash, DEFAULT_CASH), horizon, residual)


@dataclass(frozen=True)
class Split:
    cutoff: datetime | None
    train: tuple[str, ...]
    test: tuple[str, ...]
    purged: tuple[str, ...]


def split_mints(first: dict[str, datetime], outcomes: dict[str, list[Outcome]]) -> Split:
    if not first:
        return Split(None, (), (), ())
    ordered = sorted(first, key=lambda mint: (first[mint], mint))
    cutoff = first[ordered[3 * len(ordered) // 5]]
    train, test, purged = [], [], []
    for mint in ordered:
        if first[mint] >= cutoff:
            test.append(mint)
        elif all(row.label_time is not None and row.label_time < cutoff for row in outcomes[mint]):
            train.append(mint)
        else:
            purged.append(mint)
    return Split(cutoff, tuple(train), tuple(test), tuple(purged))


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _percentile(samples: Sequence[float], p: float) -> float | None:
    return sorted(samples)[ceil(p * len(samples)) - 1] if samples else None


def _choice(decision: Decision) -> str | None:
    if decision.status == "ok" and decision.choice in ("enter", "skip"):
        return decision.choice
    return None


def metrics(rows: Sequence[tuple[Outcome, Decision]], purged_mints: int) -> dict:
    eligible = [(outcome.label, decision) for outcome, decision in rows if outcome.label is not None]
    positives = sum(label == 1 for label, _ in eligible)
    negatives = len(eligible) - positives
    true_positive = sum(label == 1 and _choice(d) == "enter" for label, d in eligible)
    true_negative = sum(label == 0 and _choice(d) == "skip" for label, d in eligible)
    false_positive = sum(label == 0 and _choice(d) == "enter" for label, d in eligible)
    entered = true_positive + false_positive
    probabilities = [
        (label, min(1 - 1e-6, max(1e-6, d.probabilities["enter"])))
        for label, d in eligible if _choice(d) is not None and "enter" in d.probabilities
    ]
    bins: list[list[tuple[int, float]]] = [[] for _ in range(5)]
    for label, p in probabilities:
        bins[int(p * 5)].append((label, p))
    attempt_latencies = [d.latency_s / d.attempts for _, d in rows if d.attempts]
    total_latencies = [d.latency_s for _, d in rows]
    return {
        "requests": len(rows),
        "eligible": len(eligible),
        "enter": sum(_choice(d) == "enter" for _, d in rows),
        "skip": sum(_choice(d) == "skip" for _, d in rows),
        "ineligible_by_reason": dict(Counter(outcome.reason for outcome, _ in rows if outcome.label is None)),
        "purged_mints": purged_mints,
        "accuracy": _ratio(true_positive + true_negative, len(eligible)),
        "balanced_accuracy": (
            (true_positive / positives + true_negative / negatives) / 2 if positives and negatives else None
        ),
        "negative_given_enter": {"value": _ratio(false_positive, entered), "denominator": entered},
        "enter_given_negative": {"value": _ratio(false_positive, negatives), "denominator": negatives},
        "brier": mean((p - label) ** 2 for label, p in probabilities) if probabilities else None,
        "log_loss": -mean(log(p if label else 1 - p) for label, p in probabilities) if probabilities else None,
        "reliability": [
            {"lower": i / 5, "upper": (i + 1) / 5, "count": len(bucket),
             "mean_probability": mean(p for _, p in bucket) if bucket else None,
             "positive_rate": _ratio(sum(label for label, _ in bucket), len(bucket))}
            for i, bucket in enumerate(bins)
        ],
        "latency_s": {
            name: {"p50": _percentile(values, .5), "p95": _percentile(values, .95)}
            for name, values in (("attempt", attempt_latencies), ("total", total_latencies))
        },
        "input_tokens": sum(d.input_tokens for _, d in rows),
        "cost_usd": sum((d.cost_usd for _, d in rows), 0.0),
        "fallback_by_reason": dict(Counter(d.detail or d.status for _, d in rows if _choice(d) is None)),
        "avoidable_abstentions": sum(_choice(d) is None for _, d in eligible),
    }


def policy_comparison(
    cohorts: Iterable[datetime], paired: Iterable[tuple[datetime, Decimal]],
) -> dict:
    def block(time: datetime) -> datetime:
        return time.replace(minute=time.minute // 30 * 30, second=0, microsecond=0)

    blocks: dict[datetime, list[Decimal]] = {block(time): [] for time in cohorts}
    for time, delta in paired:
        blocks[block(time)].append(delta)
    stats = [(sum(blocks[key], Decimal(0)), len(blocks[key])) for key in sorted(blocks)]
    total = sum((value for value, _ in stats), Decimal(0))
    count = sum(n for _, n in stats)
    report = {
        "mean_difference": float(total / count) if count else None,
        "eligible_requests": count,
        "test_cohorts": len(stats),
        "descriptive_only": len(stats) < 10,
    }
    if not report["descriptive_only"] and count:
        rng = Random(0)
        samples = []
        for _ in range(1000):
            sample = rng.choices(stats, k=len(stats))
            size = sum(n for _, n in sample)
            if size:
                samples.append(float(sum(value for value, _ in sample) / size))
        report["interval_95"] = [_percentile(samples, .025), _percentile(samples, .975)]
    return report


def _split_counts(outcomes: Iterable[Outcome]) -> dict:
    counts = Counter(outcome.reason or "closed" for outcome in outcomes)
    total = sum(counts.values())
    return {
        "requests": total,
        "eligible": counts["closed"] + counts["residual"],
        "reason_counts": {reason: counts[reason] for reason in ("no_fill", "censored", "residual")},
        "ineligible_rate": _ratio(counts["no_fill"] + counts["censored"], total),
        "censored_rate": _ratio(counts["censored"], total),
        "residual_rate": _ratio(counts["residual"], total),
    }


def _write(path: Path, records: Iterable[dict]) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False,
                                    default=_json_default) + "\n")


def run_evaluation(
    fixture: Path, strategies: Path, exits: Path, out: Path, *,
    jev_max_calls: int | None = None, jev_archive: Path | None = None,
    max_age: Mapping[str, timedelta | None] | None = None,
) -> None:
    """Evaluate frozen strategies and a train-only model, then archive the results."""
    if out.exists() or out.is_symlink():
        raise FileExistsError(f"evaluation output already exists: {out}")
    if jev_max_calls is not None and (jev_archive is not None or jev_max_calls < 0):
        raise ValueError("Jev requires either a non-negative live budget or an offline archive")
    configs = {}
    for path in sorted(strategies.glob("*.toml")):
        if path.resolve() == exits.resolve() or "price_stop" in tomllib.loads(path.read_text(encoding="utf-8")):
            continue
        configs[path.stem] = screening.load_config(path)
    if BASELINE not in configs:
        raise ValueError(f"strategies must include {BASELINE}.toml")
    exit_config = watcher.load_config(exits)
    events = load_fixture(fixture)
    ages = default_max_ages(ENTRY_FEATURES | WATCH_AND_EXECUTION_FIELDS, DEFAULT_MAX_AGE_SECONDS)
    if max_age is not None:
        ages.update(max_age)
    market_config = MarketStateConfig(ages)
    market = MarketState(events, market_config)
    requests = list(build_requests(events, market, configs[BASELINE]))
    counterfactuals = Counterfactuals(events, market, exit_config)

    first: dict[str, datetime] = {}
    outcomes: dict[str, list[Outcome]] = defaultdict(list)
    labeled = []
    for request in requests:
        label = counterfactuals.label(request)
        first.setdefault(request.mint, request.as_of)
        outcomes[request.mint].append(label.primary)
        labeled.append((request, label))

    split = split_mints(first, outcomes)
    mint_splits = {mint: part for part in ("train", "test", "purged") for mint in getattr(split, part)}
    train = [(request, label.primary.label) for request, label in labeled
             if mint_splits[request.mint] == "train" and label.primary.label is not None]
    test = [(request, label) for request, label in labeled if mint_splits[request.mint] == "test"]
    logistic = LogisticBackend(train)
    backends = {name: RulesBackend(config) for name, config in configs.items()}
    backends["logistic"] = logistic
    jev_enabled = jev_max_calls is not None or jev_archive is not None
    if jev_enabled and {"jev", "router"} & configs.keys():
        raise ValueError("strategy names jev and router are reserved when Jev is enabled")
    if jev_max_calls is not None:
        out.mkdir(parents=True)
        jev_archive = out / "jev-attempts.jsonl"
        live = JevBackend(max_calls=jev_max_calls, archive=jev_archive)
        for request, _ in test:
            live.decide(request)

    if jev_archive is not None:
        # Both policies share the archived result and its original attempt accounting.
        fallback = ArchiveBackend(jev_archive)
        backends["jev"] = fallback
        backends["router"] = RouterBackend(configs[BASELINE], fallback)

    predictions = {name: [backend.decide(request) for request, _ in test]
                   for name, backend in sorted(backends.items())}
    baseline = predictions[BASELINE]
    report = {
        "baseline": BASELINE,
        "max_age_seconds": market_config.max_age_seconds,
        "exits_version": exit_config.rule_version,
        "split": asdict(split),
        "split_counts": {
            part: _split_counts(outcome for mint in getattr(split, part) for outcome in outcomes[mint])
            for part in ("train", "test", "purged")
        },
        "logistic": {"features": logistic.features, "means": logistic.means,
                     "scales": logistic.scales, "weights": logistic.weights},
        "backends": {},
    }
    for name, decisions in predictions.items():
        paired = []
        for (request, label), decision, reference in zip(test, decisions, baseline, strict=True):
            if label.primary.net_pnl is not None:
                enter_delta = int(_choice(decision) == "enter") - int(_choice(reference) == "enter")
                paired.append((first[request.mint], label.primary.net_pnl * enter_delta))
        report["backends"][name] = {
            **metrics([(label.primary, d) for (_, label), d in zip(test, decisions, strict=True)], len(split.purged)),
            "policy_comparison": policy_comparison((first[mint] for mint in split.test), paired),
        }

    if jev_enabled:
        escalated = [
            (decision, rules) for decision, rules in zip(predictions["router"], baseline, strict=True)
            if decision.detail == "escalated"
        ]
        report["backends"]["router"].update(
            escalations=len(escalated),
            unnecessary_escalations=sum(decision.choice == rules.choice for decision, rules in escalated),
        )

    if jev_max_calls is None:
        out.mkdir(parents=True)
    _write(out / "requests.jsonl", (
        {**vars(request), "options": [asdict(option) for option in request.options]}
        for request in requests
    ))
    _write(out / "labels.jsonl", (
        {"request_hash": request.request_hash, "mint": request.mint, "as_of": request.as_of,
         "split": mint_splits[request.mint], **asdict(label.primary), "secondary": asdict(label)["secondary"]}
        for request, label in labeled
    ))
    _write(out / "decisions.jsonl", (
        {"request_hash": request.request_hash, "mint": request.mint, "as_of": request.as_of,
         "policy": name, **vars(decisions[index])}
        for index, (request, _) in enumerate(test) for name, decisions in predictions.items()
    ))
    _write(out / "report.json", [report])
