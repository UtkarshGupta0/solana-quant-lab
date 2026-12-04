import hashlib
from dataclasses import replace
from pathlib import Path

import pytest

from solana_quant.data import FixtureError, load_fixture, replay, replay_digest

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.mark.parametrize(
    ("filename", "message"),
    [("bad_json.jsonl", "line 2"), ("bad_schema_version.jsonl", "line 2.*schema_version")],
)
def test_fixture_error_names_line(filename, message):
    with pytest.raises(FixtureError, match=message):
        load_fixture(FIXTURES / filename)


@pytest.mark.parametrize("line", ['{"schema_version":1}', '{"schema_version":true}', "[]"])
def test_invalid_fixture_fields(tmp_path, line):
    path = tmp_path / "invalid.jsonl"
    path.write_text(line, encoding="utf-8")
    with pytest.raises(FixtureError, match="line 1"):
        load_fixture(path)


def test_replay_deduplicates_and_keeps_first_occurrence():
    events = load_fixture(FIXTURES / "events_duplicates.jsonl")
    assert events[0] == events[1]
    output = list(replay(events))
    assert len(output) == len({event.dedup_key for event in output}) == 3
    changed = replace(events[0], payload={**events[0].payload, "price": 10})
    assert list(replay([events[0], changed])) == [events[0]]


def test_replay_orders_shuffled_events():
    ordered = load_fixture(FIXTURES / "events_sorted.jsonl")
    shuffled = load_fixture(FIXTURES / "events_shuffled.jsonl")
    assert shuffled != ordered
    assert list(replay(ordered)) == list(replay(shuffled)) == ordered
    keys = [
        (event.known_time, event.event_time, (event.slot is not None, event.slot or 0), event.dedup_key)
        for event in replay(shuffled)
    ]
    assert keys == sorted(keys)


def test_replay_digest_is_deterministic_and_payload_sensitive():
    path = FIXTURES / "events_shuffled.jsonl"
    first, second = load_fixture(path), load_fixture(path)
    assert list(replay(first)) == list(replay(second))
    stream = "\n".join(event.to_canonical_json() for event in replay(first))
    assert replay_digest(first) == replay_digest(second) == hashlib.sha256(stream.encode()).hexdigest()
    second[0] = replace(second[0], payload={**second[0].payload, "price": 20})
    assert first[0].dedup_key == second[0].dedup_key
    assert replay_digest(first) != replay_digest(second)


def test_replay_breaks_ties_by_event_time_then_dedup_key():
    event = load_fixture(FIXTURES / "events_sorted.jsonl")[0]
    same_time = replace(event, mint="synthetic-mint-C")
    earlier = replace(event, event_time=event.event_time.replace(year=2025))
    tied = sorted([event, same_time], key=lambda item: item.dedup_key)
    assert list(replay([*reversed(tied), earlier])) == [earlier, *tied]
