from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from solana_quant.data import Event


def make_event(**overrides):
    time = datetime(2026, 1, 1, tzinfo=UTC)
    return Event(**({
        "source": "synthetic",
        "kind": "trade",
        "mint": "synthetic-mint-A",
        "event_time": time,
        "known_time": time,
        "payload": {"id": "trade-1", "price": 1},
        "schema_version": 1,
    } | overrides))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"mint": ""}, "mint"),
        ({"mint": "  "}, "mint"),
        ({"event_time": datetime(2026, 1, 1)}, "event_time"),
        ({"known_time": datetime(2026, 1, 1)}, "known_time"),
        ({"event_time": datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=1)))}, "event_time"),
        ({"known_time": datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=1)))}, "known_time"),
        ({"known_time": datetime(2025, 12, 31, tzinfo=UTC)}, "known_time"),
    ],
)
def test_invalid_event(overrides, message):
    with pytest.raises(ValueError, match=message):
        make_event(**overrides)


def test_dedup_key_and_serialization_are_canonical():
    event = make_event()
    equivalent = make_event(
        event_time=datetime.fromisoformat("2026-01-01T00:00:00.000000+00:00"),
        payload={"price": 1, "id": "trade-1"},
    )
    assert event.dedup_key == equivalent.dedup_key
    assert event.to_canonical_json() == equivalent.to_canonical_json()
    assert event.dedup_key != replace(event, payload={"id": "trade-2"}).dedup_key


def test_event_and_nested_payload_are_immutable():
    payload = {"orders": [{"price": 1}]}
    event = make_event(payload=payload)
    payload["orders"][0]["price"] = 2
    assert event.payload["orders"][0]["price"] == 1
    with pytest.raises(TypeError):
        event.payload["orders"][0]["price"] = 3
    with pytest.raises(FrozenInstanceError):
        event.slot = 1
