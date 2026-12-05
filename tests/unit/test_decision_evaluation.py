from datetime import UTC, datetime, timedelta
from decimal import Decimal
from math import log
from pathlib import Path

import pytest

from solana_quant import screening, watcher
from solana_quant.data import Event
from solana_quant.decision import Decision, LogisticBackend
from solana_quant.evaluation.decisions import (
    Counterfactuals,
    Outcome,
    build_requests,
    metrics,
    policy_comparison,
    split_mints,
)
from solana_quant.features import MarketState, MarketStateConfig
from solana_quant.simulator.execution import ExecutionParams

STRATEGIES = Path(__file__).resolve().parents[2] / "configs" / "strategies"
START = datetime(2026, 1, 1, tzinfo=UTC)


def timestamp(minutes):
    return START + timedelta(minutes=minutes)


def snapshot(minutes, price=1, *, mint="A", holder=False, **fields):
    time = timestamp(minutes)
    return Event(
        "helius_holders" if holder else "dexscreener", "holder_snapshot" if holder else "snapshot",
        mint, time, time,
        {"price_usd": price, "liquidity_usd": 20000, "reserve_token": 10000,
         "reserve_quote": price * 10000, "token_age_min": minutes + 10, **fields}, 1,
    )


def setup(events):
    ages = dict.fromkeys(("reserve_quote", "reserve_token"), timedelta(seconds=60))
    market = MarketState(events, MarketStateConfig(ages))
    reference = screening.load_config(STRATEGIES / "bramo-v1-nowallets.toml")
    return market, list(build_requests(events, market, reference))


def trade(events):
    market, requests = setup(events)
    exits = watcher.load_config(STRATEGIES / "bramo-v1-exits.toml")
    return Counterfactuals(events, market, exits).label(requests[0])


def test_online_thinning_and_no_future_observations():
    events = [
        snapshot(-1, holder=True), snapshot(0, holder=True), snapshot(0, holder=True),
        snapshot(4, holder=True), snapshot(5), snapshot(6, holder=True), snapshot(11, holder=True),
    ]
    expected = setup(events)[1]
    assert [row.as_of for row in expected] == [timestamp(t) for t in (0, 6, 11)]
    assert setup(list(reversed(events)))[1] == expected
    assert setup([*events, snapshot(.1, price=100)])[1][0] == expected[0]


@pytest.mark.parametrize(("price", "expected"), [(2, 1), (.5, 0)])
def test_watcher_exit_and_label_isolation(price, expected):
    events = [snapshot(0, holder=True), snapshot(1, price, creator_sells_since_entry=1)]
    primary = trade(events).primary
    assert primary.label == expected
    assert (primary.net_pnl > 0) == bool(expected)
    assert primary.label_time == timestamp(1)
    assert primary.reason is None
    assert trade([*events, snapshot(2, 100)]).primary == primary


def test_watcher_closure_time_includes_configured_latency():
    events = [
        snapshot(0, holder=True), snapshot(.5), snapshot(1, 2, creator_sells_since_entry=1),
        snapshot(1.5, 2, creator_sells_since_entry=1), snapshot(2, .1),
    ]
    market, requests = setup(events)
    exits = watcher.load_config(STRATEGIES / "bramo-v1-exits.toml")
    execution = ExecutionParams(timedelta(seconds=30), Decimal(".01"), Decimal(".003"))
    primary = Counterfactuals(events, market, exits, execution).label(requests[0]).primary
    assert primary.label == 1
    assert primary.label_time == timestamp(1.5)
    assert Counterfactuals(events[:3], market, exits, execution).label(requests[0]).primary.reason == "censored"


def test_no_fill_residual_and_censored():
    no_fill = trade([snapshot(0, holder=True, reserve_token=0)]).primary
    assert no_fill == Outcome(None, START, "no_fill")
    censored = trade([snapshot(0, holder=True), snapshot(30)]).primary
    assert censored == Outcome(None, None, "censored")

    # The horizon settlement can sell only 10 of the roughly 25 tokens held.
    residual = trade([snapshot(0, holder=True), snapshot(360, reserve_token=1000, reserve_quote=1000)]).primary
    assert residual.reason == "residual"
    assert residual.label == 0
    assert residual.label_time == timestamp(360)
    assert Decimal(-16) < residual.net_pnl < Decimal(-15)


def test_horizon_uses_last_valid_snapshot_and_secondary_has_own_trade():
    result = trade([
        snapshot(0, holder=True), snapshot(30, 1.2), snapshot(120, .9),
        snapshot(360, reserve_quote=0),
    ])
    assert result.primary.label == 0
    assert result.primary.label_time == timestamp(360)
    assert result.primary.reason is None
    assert result.secondary["30m"].label == 1
    assert result.secondary["2h"].label == 0
    assert trade([snapshot(0, holder=True), snapshot(31, mint="other")]).secondary["30m"].reason == "no_fill"
    assert trade([snapshot(0, holder=True)]).secondary["30m"].reason == "censored"


def test_split_and_train_only_fit():
    first = {mint: timestamp(t) for t, mint in enumerate("ABCDE")}
    outcomes = {
        mint: [Outcome.realized(Decimal(1), timestamp(t))]
        for mint, t in zip("ABCDE", (1, 4, 3, 4, 5), strict=True)
    }
    split = split_mints(first, outcomes)
    assert split.cutoff == timestamp(3)
    assert split.train == ("A",)
    assert split.purged == ("B", "C")
    assert split.test == ("D", "E")
    models = []
    for price in (1, 100):
        _, requests = setup([snapshot(i, price if mint == "D" else 1, mint=mint, holder=True)
                             for i, mint in enumerate("ABCDE")])
        model = LogisticBackend([(r, outcomes[r.mint][0].label) for r in requests if r.mint in split.train])
        models.append((model.weights, model.means, model.scales))
        assert model.decide(requests[0]).probabilities["enter"] > .5
    assert models[0] == models[1]


def decision(choice, p):
    return Decision(choice, {"enter": p, "skip": 1 - p}, "sample", "1", "ok", 1, 0, 0, 0, None)


def test_metrics_with_hand_computed_values():
    rows = [
        (Outcome.realized(Decimal(1), START), decision("enter", .8)),
        (Outcome.realized(Decimal(-1), START), decision("enter", .6)),
        (Outcome.realized(Decimal(0), START), decision("skip", .1)),
        (Outcome(None, START, "no_fill"), decision("skip", .2)),
    ]
    report = metrics(rows, 2)
    assert (report["requests"], report["eligible"], report["enter"], report["skip"]) == (4, 3, 2, 2)
    assert report["accuracy"] == pytest.approx(2 / 3)
    assert report["balanced_accuracy"] == .75
    assert report["negative_given_enter"] == report["enter_given_negative"] == {"value": .5, "denominator": 2}
    assert report["brier"] == pytest.approx((.04 + .36 + .01) / 3)
    assert report["log_loss"] == pytest.approx(-(log(.8) + log(.4) + log(.9)) / 3)
    assert [row["count"] for row in report["reliability"]] == [1, 0, 0, 1, 1]
    assert report["ineligible_by_reason"] == {"no_fill": 1}
    assert report["purged_mints"] == 2

    empty = metrics([], 0)
    for name in ("accuracy", "balanced_accuracy", "brier", "log_loss"):
        assert empty[name] is None
    assert empty["negative_given_enter"] == {"value": None, "denominator": 0}
    assert empty["reliability"][0]["positive_rate"] is None
    assert empty["latency_s"]["total"]["p95"] is None


def test_bootstrap_is_deterministic_and_resamples_whole_cohorts():
    times = [timestamp(30 * i) for i in range(10)]
    paired = [(t, Decimal(i)) for i, t in enumerate(times)]
    report = policy_comparison(times, paired)
    assert report == policy_comparison(reversed(times), reversed(paired))
    assert report["mean_difference"] == 4.5
    assert report["interval_95"] == [2.8, 6.4]
    assert report["descriptive_only"] is False
    small = policy_comparison(times[:-1], paired[:-1])
    assert small["descriptive_only"] is True
    assert "interval_95" not in small
