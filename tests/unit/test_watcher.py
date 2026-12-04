import hashlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from solana_quant.data import Event
from solana_quant.features import MarketState, MarketStateConfig
from solana_quant.watcher import ExitIntent, WatchedPosition, WatcherState, evaluate, load_config

CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs/strategies/bramo-v1-exits.toml"
ENTRY = datetime(2026, 12, 4, tzinfo=UTC)
POSITION = WatchedPosition("mint", ENTRY, Decimal("0.12"), Decimal(100))
DEFAULT_FIELDS = {
    "price_usd": "0.12",
    "liquidity_usd": 100,
    "creator_sells_since_entry": 0,
    "top10_single_holder_sale_pct_of_supply": 0,
    "buys_5m": 2,
    "sells_5m": 6,
}


@pytest.fixture
def config():
    return load_config(CONFIG_PATH)


def observation(t, payload):
    return Event("test", "snapshot", POSITION.mint, t, t, payload, 1)


def watch(*events, max_age=None):
    return WatcherState(MarketState(events, MarketStateConfig(max_age or {})))


def test_config_parameters_and_version(config, tmp_path):
    expected = {
        "liquidity_drop": (">=", 30, "percent_from_entry"),
        "creator_sale": (">", 0, "sales_since_entry"),
        "top10_holder_sale": (">", 5, "percent_of_supply"),
        "sell_pressure": (">", 3, "multiple_of_buys_5m"),
        "price_stop": ("<=", -25, "percent_from_entry"),
        "take_profit_1": (">=", 50, "percent_from_entry"),
        "take_profit_2": (">=", 150, "percent_from_entry"),
        "trailing_stop": ("<=", -30, "percent_from_peak"),
        "time_exit": (">=", 6, "hours_since_entry"),
        "daily_loss": (">=", 50, "account_units"),
        "max_open": (">=", 4, "positions"),
    }
    assert {name: (r.operator, r.value, r.unit) for name, r in config.rules.items()} == expected
    for rule in config.rules.values():
        assert rule.source == "docs/sources/bramo-article-2026-12-04.md"
    for name in ("take_profit_1", "take_profit_2"):
        assert config.rules[name].fraction_of_original == Decimal("0.4")
    assert config.rules["trailing_stop"].after_stage == 2
    time_rule = config.rules["time_exit"]
    assert (time_rule.peak_gain_operator, time_rule.peak_gain_pct, time_rule.peak_gain_unit) == (
        "<", 20, "percent_from_entry",
    )

    raw = CONFIG_PATH.read_bytes() + b"\n# version changes with raw bytes\n"
    path = tmp_path / "exits.toml"
    path.write_bytes(raw)
    assert load_config(path).rule_version == hashlib.sha256(raw).hexdigest()
    assert load_config(path).rule_version != config.rule_version


@pytest.mark.parametrize(
    "transform",
    [
        lambda text: text.replace("[max_open]", "[extra]"),
        lambda text: "extra = 1\n" + text,
        lambda text: text.replace("after_stage = 2", ""),
        lambda text: text.replace("after_stage = 2", "after_stage = 2\nextra = 1"),
        lambda text: text.replace("after_stage = 2", "after_stage = 1"),
        lambda text: text.replace("fraction_of_original = 0.4", "fraction_of_original = 0.5"),
    ],
)
def test_config_rejects_invalid_tables(tmp_path, transform):
    path = tmp_path / "invalid.toml"
    path.write_text(transform(CONFIG_PATH.read_text()))
    with pytest.raises(ValueError):
        load_config(path)


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        ({"liquidity_usd": 70}, "liquidity_drop"),
        ({"creator_sells_since_entry": 1}, "creator_sale"),
        ({"top10_single_holder_sale_pct_of_supply": "5.01"}, "top10_holder_sale"),
        ({"sells_5m": 7}, "sell_pressure"),
        ({"sells_5m": 1, "buys_5m": 0}, "sell_pressure"),
    ],
)
def test_abort_preempts_both_take_profits(config, updates, reason):
    fields = dict(DEFAULT_FIELDS, price_usd="0.30") | updates
    state = watch(observation(ENTRY, fields))
    result = evaluate(POSITION, state, ENTRY, config)
    assert result == evaluate(POSITION, state, ENTRY, config)
    assert result.intents == [ExitIntent(Decimal(1), reason, config.rule_version)]
    assert result.state.stages_taken == state.stages_taken == ()
    assert evaluate(POSITION, result.state, ENTRY, config).intents == []


@pytest.mark.parametrize(("price", "reasons"), [
    ("0.09", ["price_stop"]),
    ("0.0901", []),
    ("0.1799", []),
    ("0.18", ["take_profit_1"]),
    ("0.30", ["take_profit_1", "take_profit_2"]),
])
def test_entry_price_boundaries(config, price, reasons):
    fields = dict(DEFAULT_FIELDS, price_usd=price, top10_single_holder_sale_pct_of_supply=5)
    result = evaluate(POSITION, watch(observation(ENTRY, fields)), ENTRY, config)
    assert [intent.reason for intent in result.intents] == reasons


def test_take_profit_and_trailing_sequence(config):
    prices = ("0.18", "0.18", "0.126", "0.36", "0.36", "0.2521", "0.252")
    times = [ENTRY + timedelta(minutes=i) for i in range(len(prices))]
    initial = watch(
        observation(times[0], dict(DEFAULT_FIELDS, price_usd=prices[0])),
        *(observation(t, {"price_usd": price}) for t, price in zip(times[1:], prices[1:])),
    )
    state = initial
    observed = []
    for t in times:
        result = evaluate(POSITION, state, t, config)
        observed.append([(intent.reason, intent.fraction_of_original) for intent in result.intents])
        state = result.state
    assert observed == [
        [("take_profit_1", Decimal("0.4"))], [], [],
        [("take_profit_2", Decimal("0.4"))], [], [],
        [("trailing_stop", Decimal("0.2"))],
    ]
    assert state.peak_price == Decimal("0.36")
    assert state.stages_taken == (1, 2)
    assert initial.peak_price is None and initial.stages_taken == ()


def test_abort_exits_only_remaining_fraction(config):
    later = ENTRY + timedelta(minutes=1)
    state = watch(
        observation(ENTRY, dict(DEFAULT_FIELDS, price_usd="0.18")),
        observation(later, {"price_usd": "0.30", "liquidity_usd": 70}),
    )
    first = evaluate(POSITION, state, ENTRY, config)
    result = evaluate(POSITION, first.state, later, config)
    assert result.intents == [ExitIntent(Decimal("0.6"), "liquidity_drop", config.rule_version)]
    assert result.state.stages_taken == (1,)


@pytest.mark.parametrize(("peak", "reasons"), [
    ("0.1439", ["time_exit"]),
    ("0.144", []),
])
def test_time_exit_uses_observed_peak_and_exact_elapsed_boundary(config, peak, reasons):
    deadline = ENTRY + timedelta(hours=6)
    state = watch(
        observation(ENTRY, dict(DEFAULT_FIELDS, price_usd=peak)),
        observation(deadline - timedelta(seconds=1), {"price_usd": "0.12"}),
    )
    state = evaluate(POSITION, state, ENTRY, config).state
    early = evaluate(POSITION, state, deadline - timedelta(microseconds=1), config)
    assert early.intents == []
    result = evaluate(POSITION, early.state, deadline, config)
    assert [intent.reason for intent in result.intents] == reasons


@pytest.mark.parametrize("field", ["price_usd", "liquidity_usd"])
@pytest.mark.parametrize("stale", [False, True])
def test_required_observations_suppress_even_verified_abort(config, field, stale):
    fields = dict(DEFAULT_FIELDS, price_usd="0.30", creator_sells_since_entry=1)
    max_age = {}
    if stale:
        max_age[field] = timedelta(0)
    else:
        del fields[field]
    state = watch(observation(ENTRY, fields), max_age=max_age)
    result = evaluate(POSITION, state, ENTRY + timedelta(seconds=1), config)
    assert result.intents == []
    assert result.state.stages_taken == ()
    assert [(issue.reason, issue.field, issue.detail) for issue in result.issues] == [
        ("exit_unverifiable", field, "max_age_exceeded" if stale else "field_not_observed"),
    ]


def test_missing_optional_field_is_reported_alongside_verified_decision(config):
    fields = dict(DEFAULT_FIELDS, price_usd="0.18")
    del fields["creator_sells_since_entry"]
    state = watch(observation(ENTRY, fields))
    result = evaluate(POSITION, state, ENTRY, config)
    assert [i.reason for i in result.intents] == ["take_profit_1"]
    assert [issue.field for issue in result.issues] == ["creator_sells_since_entry"]


def test_trail_uses_peak_before_stage_two(config):
    later = ENTRY + timedelta(minutes=1)
    state = watch(
        observation(ENTRY, {"price_usd": "0.50"}),
        observation(later, dict(DEFAULT_FIELDS, price_usd="0.35")),
    )
    first = evaluate(POSITION, state, ENTRY, config)
    assert first.intents == []
    assert first.state.peak_price == Decimal("0.50")
    second = evaluate(POSITION, first.state, later, config)
    assert [i.reason for i in second.intents] == ["take_profit_1", "take_profit_2"]
    third = evaluate(POSITION, second.state, later, config)
    assert third.intents == [ExitIntent(Decimal("0.2"), "trailing_stop", config.rule_version)]
