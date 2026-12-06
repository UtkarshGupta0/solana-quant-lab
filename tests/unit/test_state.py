from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random

import pytest

from solana_quant.data import load_fixture
from solana_quant.features import (
    FieldValue,
    MarketState,
    MarketStateConfig,
    Missing,
    Stale,
    default_max_ages,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_as_of_keeps_previous_value_until_update_is_known():
    event = load_fixture(FIXTURES / "events_sorted.jsonl")[0]
    t = datetime(2026, 1, 1, 0, 0, 2, tzinfo=UTC)
    delayed = replace(
        event,
        source="delayed",
        known_time=t + timedelta(seconds=1),
        payload={"price_usd": 2, "liquidity_usd": 100},
    )
    initial = replace(event, payload={"price_usd": 1})
    state = MarketState([delayed, initial], MarketStateConfig({}))

    assert delayed.event_time < t < delayed.known_time
    assert state.as_of(event.mint, t) == {
        "price_usd": FieldValue(1, initial.known_time, initial.source, initial.event_time),
    }
    assert state.require(event.mint, t, "liquidity_usd") == Missing(
        "liquidity_usd", "field_not_observed"
    )
    assert state.as_of(event.mint, delayed.known_time) == {
        "price_usd": FieldValue(2, delayed.known_time, delayed.source, delayed.event_time),
        "liquidity_usd": FieldValue(100, delayed.known_time, delayed.source, delayed.event_time),
    }
    assert state.as_of("unknown-mint", t) == {}


def test_required_field_uses_inclusive_per_field_age_limit():
    event = replace(
        load_fixture(FIXTURES / "events_sorted.jsonl")[0],
        payload={"price_usd": 1, "liquidity_usd": 100},
    )
    max_age = timedelta(seconds=5)
    state = MarketState(
        [event],
        MarketStateConfig({"price_usd": max_age, "liquidity_usd": 2 * max_age}),
    )
    observation = FieldValue(1, event.known_time, event.source, event.event_time)
    assert state.require(event.mint, event.known_time, "price_usd") == observation
    boundary = event.known_time + max_age
    assert state.require(event.mint, boundary, "price_usd") == observation

    tick = timedelta(microseconds=1)
    assert state.require(event.mint, boundary + tick, "price_usd") == Stale(
        "price_usd", "max_age_exceeded", event.known_time, max_age + tick, max_age
    )
    assert state.require(event.mint, boundary + tick, "liquidity_usd") == FieldValue(
        100, event.known_time, event.source, event.event_time
    )


def test_as_of_preserves_fields_across_partial_updates():
    initial, update, _ = load_fixture(FIXTURES / "events_sorted.jsonl")
    initial = replace(initial, payload={"price_usd": 1, "liquidity_usd": 100})
    update = replace(
        update,
        known_time=update.known_time + timedelta(seconds=1),
        payload={"price_usd": 2},
    )
    state = MarketState([initial, update], MarketStateConfig({}))
    assert state.as_of(initial.mint, update.known_time) == {
        "price_usd": FieldValue(2, update.known_time, update.source, update.event_time),
        "liquidity_usd": FieldValue(100, initial.known_time, initial.source, initial.event_time),
    }


def test_as_of_is_invariant_to_shuffled_events_and_duplicates():
    ordered = load_fixture(FIXTURES / "events_sorted.jsonl")
    shuffled = load_fixture(FIXTURES / "events_shuffled.jsonl")
    duplicates = load_fixture(FIXTURES / "events_duplicates.jsonl")
    config = MarketStateConfig({})
    baseline = MarketState(ordered, config)
    t = ordered[0].known_time
    assert baseline.as_of(ordered[0].mint, t)["price"].value == 2

    rng = Random(42)
    with_duplicates = ordered + ordered
    streams = [shuffled, duplicates, *[rng.sample(with_duplicates, len(with_duplicates)) for _ in range(10)]]
    for stream in streams:
        state = MarketState(stream, config)
        for event in ordered:
            assert state.as_of(event.mint, event.known_time) == baseline.as_of(event.mint, event.known_time)


@pytest.mark.parametrize("field", ["mint_authority_revoked", "freeze_authority_revoked"])
def test_authority_age_limit_preserves_latest_known_observation(field):
    event = load_fixture(FIXTURES / "events_sorted.jsonl")[0]
    initial = replace(
        event,
        known_time=event.event_time + timedelta(seconds=10),
        payload={field: False, "liquidity_usd": 100},
    )
    updated = replace(
        initial,
        source="updated",
        known_time=initial.known_time + timedelta(hours=3),
        payload={field: True},
    )
    max_ages = default_max_ages(initial.payload, 60)
    state = MarketState([updated, initial], MarketStateConfig(max_ages))
    assert state.require(initial.mint, initial.event_time, field) == Missing(field, "field_not_observed")

    t = initial.known_time + timedelta(hours=2)
    assert state.require(initial.mint, t, field) == FieldValue(
        False, initial.known_time, initial.source, initial.event_time,
    )
    assert state.require(initial.mint, t, "liquidity_usd") == Stale(
        "liquidity_usd", "max_age_exceeded", initial.known_time, timedelta(hours=2), timedelta(seconds=60),
    )

    t = updated.known_time + timedelta(hours=2)
    assert state.require(initial.mint, t, field) == FieldValue(
        True, updated.known_time, updated.source, updated.event_time,
    )
    with pytest.raises(ValueError, match="max_age must be non-negative"):
        MarketStateConfig({**max_ages, "liquidity_usd": timedelta(seconds=-1)})
