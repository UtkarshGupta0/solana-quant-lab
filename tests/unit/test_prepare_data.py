import json
from datetime import datetime
from pathlib import Path

import pytest

from solana_quant.cli import main
from solana_quant.data.fixtures import load_fixture, replay
from solana_quant.features.state import MarketState, MarketStateConfig

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/dexscreener/events.jsonl"
TIME = "2026-12-04T00:00:00Z"
LATER = "2026-12-04T00:00:03Z"
TIME_MS = 1796342400000


def _event(payload, **overrides):
    return {
        "source": "dexscreener",
        "kind": "pair_snapshot",
        "mint": "synthetic",
        "pool": "pool-a",
        "event_time": TIME,
        "known_time": TIME,
        "schema_version": 1,
        "payload": payload,
        **overrides,
    }


def _write(path, *records):
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    return path


def _prepare(out, *paths):
    args = ["prepare-data", "--out", str(out)]
    for path in paths:
        args.extend(["--events", str(path)])
    return main(args)


def test_selects_pools_filters_sources_and_sorts(tmp_path, capsys):
    best = _event({"liquidity": {"usd": 200}}, known_time=LATER, slot=42)
    other_mint = _event({}, mint="synthetic-other", known_time=LATER)
    first = _write(
        tmp_path / "first.jsonl",
        _event({"liquidity": {"usd": 200}}, pool="pool-z", known_time=LATER),
        _event({}, kind="collection_error"),
        _event({"liquidity": {"usd": 0}, "priceUsd": 0}),
        other_mint,
    )
    second = _write(
        tmp_path / "second.jsonl",
        best,
        _event({"liquidity": {"usd": 199}}, pool="pool-0", known_time=LATER),
        _event({"liquidity": {}}, pool="pool-0", known_time=LATER),
        _event({}, source="jupiter", kind="quote"),
        _event({}, source="other", kind="pair_snapshot"),
        _event({}, kind="snapshot"),
    )
    out = tmp_path / "out.jsonl"
    assert _prepare(out, first, second) == 0
    assert set(capsys.readouterr().out.splitlines()) == {
        "written dexscreener snapshot: 3",
        "skipped dexscreener collection_error: 1",
        "skipped dexscreener pair_snapshot: 3",
        "skipped dexscreener snapshot: 1",
        "skipped jupiter quote: 1",
        "skipped other pair_snapshot: 1",
    }
    events = load_fixture(out)
    assert len(events) == 3
    assert {(e.source, e.kind, e.schema_version) for e in events} == {("dexscreener", "snapshot", 1)}
    assert list(replay(events)) == events
    assert events[0].payload == {"liquidity_usd": 0, "price_usd": 0}
    winner = next(e for e in events if e.slot == 42)
    assert winner.pool == "pool-a"
    assert winner.payload == {"liquidity_usd": 200}
    assert winner.event_time == datetime.fromisoformat(TIME)
    assert winner.known_time == datetime.fromisoformat(LATER)
    original = out.read_bytes()
    assert _prepare(out, second, first) == 0
    assert out.read_bytes() == original


def test_field_mapping(tmp_path):
    out = tmp_path / "out.jsonl"
    assert _prepare(out, FIXTURE) == 0
    alpha, beta = load_fixture(out)
    assert alpha.mint == "synthetic-alpha"
    assert alpha.payload == {
        "price_usd": 0.25,
        "liquidity_usd": 42000,
        "vol_5m": 9000,
        "vol_1h": 30000,
        "buys_5m": 40,
        "sells_5m": 15,
        "price_change_1h_pct": 70,
        "token_age_min": 20,
        "reserve_token": 80000,
        "reserve_quote": 22000,
    }
    assert beta.mint == "synthetic-beta"


def test_same_pool_and_event_time_can_have_distinct_known_times(tmp_path):
    early = _event({"priceUsd": 1})
    late = _event({"priceUsd": 2}, known_time=LATER)
    source = _write(tmp_path / "source.jsonl", late, early)
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    first, second = load_fixture(out)
    assert first.known_time == datetime.fromisoformat(TIME)
    assert second.known_time == datetime.fromisoformat(LATER)
    assert first.event_time == second.event_time == datetime.fromisoformat(TIME)
    assert [event.payload["price_usd"] for event in (first, second)] == [1, 2]


@pytest.mark.parametrize("payload", [
    {},
    {"liquidity": None, "volume": [], "txns": {"m5": False}, "priceChange": "8"},
    {
        "priceUsd": "nan",
        "liquidity": {"usd": float("inf"), "base": True, "quote": 50},
        "volume": {"m5": "-42", "h1": float("-inf")},
        "txns": {"m5": {"buys": False, "sells": None}},
        "priceChange": {"h1": float("nan")},
        "pairCreatedAt": float("inf"),
    },
    {"priceUsd": "bad", "pairCreatedAt": TIME_MS + 1},
])
def test_invalid_or_missing_fields_are_omitted(tmp_path, payload):
    source = _write(tmp_path / "source.jsonl", _event(payload))
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    event, = load_fixture(out)
    assert event.payload == {}


@pytest.mark.parametrize(("payload", "expected"), [
    (
        {"priceUsd": 10, "liquidity": {"usd": 50, "base": 5}},
        {"price_usd": 10, "reserve_token": 5, "liquidity_usd": 50},
    ),
    (
        {"priceUsd": 10, "liquidity": {"usd": 50, "base": 6}},
        {"price_usd": 10, "reserve_token": 6, "liquidity_usd": 50},
    ),
    (
        {"priceUsd": 1e308, "liquidity": {"usd": 50, "base": -10}},
        {"price_usd": 1e308, "reserve_token": -10, "liquidity_usd": 50},
    ),
    ({"priceUsd": 2, "liquidity": {"usd": 50}}, {"price_usd": 2, "liquidity_usd": 50}),
    ({"priceUsd": 2, "liquidity": {"base": 5}}, {"price_usd": 2, "reserve_token": 5}),
    ({"liquidity": {"usd": 50, "base": 5}}, {"liquidity_usd": 50, "reserve_token": 5}),
    ({"pairCreatedAt": TIME_MS}, {"token_age_min": 0}),
])
def test_derived_field_boundaries(tmp_path, payload, expected):
    source = _write(tmp_path / "source.jsonl", _event(payload))
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    event, = load_fixture(out)
    assert event.payload == expected


@pytest.mark.parametrize("bad_line", [b"{", b"[]", b'{"source":"dexscreener"}', b"\xff"])
@pytest.mark.parametrize("existing", [False, True])
def test_malformed_input_leaves_no_partial_output(tmp_path, capsys, bad_line, existing):
    source = _write(tmp_path / "source.jsonl", _event({}))
    with source.open("ab") as stream:
        stream.write(bad_line + b"\n")
    out = tmp_path / "out.jsonl"
    if existing:
        out.write_bytes(b"previous fixture\n")
    before = set(tmp_path.iterdir())
    with pytest.raises(SystemExit) as error:
        _prepare(out, source)
    assert error.value.code == 2
    assert f"{source}, line 2" in capsys.readouterr().err
    assert set(tmp_path.iterdir()) == before
    if existing:
        assert out.read_bytes() == b"previous fixture\n"


def test_prepared_fixture_replays_and_abstains_on_missing_fields(tmp_path):
    fixture = tmp_path / "fixture.jsonl"
    assert _prepare(fixture, FIXTURE) == 0
    out = tmp_path / "replay"
    configs = ROOT / "configs/strategies"
    assert main([
        "replay", "--fixture", str(fixture), "--strategy", str(configs / "bramo-v1.toml"),
        "--exits", str(configs / "bramo-v1-exits.toml"), "--out", str(out),
    ]) == 0
    decisions = [json.loads(line) for line in (out / "decisions.jsonl").read_text().splitlines()]
    assert [row["mint"] for row in decisions] == ["synthetic-alpha", "synthetic-beta"]
    for row in decisions:
        assert row["type"] == "screening"
        assert row["passed"] is False
        assert "entry" not in row
        gates = {gate["gate"]: gate for gate in row["gates"]}
        for name in ("top10_pct", "mint_authority_revoked", "freeze_authority_revoked"):
            assert gates[name]["outcome"] == "abstain"
            assert gates[name]["reason"] == "field_not_observed"
        for name in ("token_age_min", "liquidity_usd", "heat", "net_buys_5m", "price_change_1h_pct"):
            assert gates[name]["outcome"] == "pass"
    summary = json.loads((out / "summary.json").read_text())
    assert summary["trades"] == 0
    assert summary["open_positions"] == {}


@pytest.mark.parametrize("dex_at_rpc_time", [False, True])
def test_rpc_authorities_join_dex_snapshots_at_known_time(tmp_path, capsys, dex_at_rpc_time):
    dex = _write(
        tmp_path / "dex.jsonl",
        _event({"priceUsd": "1.25"}, known_time=LATER if dex_at_rpc_time else TIME),
    )
    flags = {"mint_authority_revoked": True, "freeze_authority_revoked": False}
    rpc = _write(
        tmp_path / "rpc.jsonl",
        _event(
            {**flags, "decimals": 9, "supply": "1000"},
            source="solana_rpc", kind="mint_authority", pool=None, known_time=LATER,
        ),
    )
    fixture = tmp_path / "fixture.jsonl"
    assert _prepare(fixture, dex, rpc) == 0
    assert set(capsys.readouterr().out.splitlines()) == {
        "written dexscreener snapshot: 1",
        "written solana_rpc snapshot: 1",
    }
    events = load_fixture(fixture)
    assert len(events) == 2
    authority = next(event for event in events if event.source == "solana_rpc")
    assert authority.kind == "snapshot"
    assert authority.event_time == datetime.fromisoformat(TIME)
    assert authority.known_time == datetime.fromisoformat(LATER)
    assert authority.payload == flags

    state = MarketState(events, MarketStateConfig(max_age={}))
    assert flags.keys().isdisjoint(state.as_of("synthetic", authority.event_time))
    assert {
        field: value.value for field, value in state.as_of("synthetic", authority.known_time).items()
    } == {"price_usd": 1.25, **flags}


def test_helius_largest_accounts_are_counted_as_skipped(tmp_path, capsys):
    source = _write(
        tmp_path / "events.jsonl",
        _event({"priceUsd": 1}),
        _event(
            {"slot": 42, "accounts": [{"address": "account", "amount": "1000", "decimals": 9}]},
            source="helius_rpc", kind="largest_accounts", pool=None,
        ),
    )
    out = tmp_path / "fixture.jsonl"
    assert _prepare(out, source) == 0
    assert set(capsys.readouterr().out.splitlines()) == {
        "written dexscreener snapshot: 1",
        "skipped helius_rpc largest_accounts: 1",
    }
    event, = load_fixture(out)
    assert event.payload == {"price_usd": 1}


@pytest.mark.parametrize(("supply", "complete"), [("0", True), ("100", False)])
def test_holder_abstention_clears_earlier_estimate(tmp_path, supply, complete):
    def holder(supply, complete, time):
        return _event(
            {"supply": supply, "complete_list": complete, "accounts": [
                {"amount": "25", "exclusion": None},
                {"amount": "75", "exclusion": "pump_bonding_curve"},
            ]},
            source="helius_holders", kind="holder_snapshot", pool=None,
            event_time=time, known_time=time,
        )

    source = _write(tmp_path / "holders.jsonl", holder("100", True, TIME), holder(supply, complete, LATER))
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    events = load_fixture(out)
    state = MarketState(events, MarketStateConfig(max_age={}))
    assert state.as_of("synthetic", datetime.fromisoformat(TIME))["top10_pct"].value == 25
    assert state.as_of("synthetic", datetime.fromisoformat(LATER))["top10_pct"].value is None


def test_holder_percentage_uses_only_ten_largest_eligible_accounts(tmp_path):
    unit = 10**17
    event = _event(
        {"supply": str(180 * unit), "complete_list": False, "accounts": [
            {"amount": str(n * unit), "exclusion": None} for n in range(1, 15)
        ] + [
            {"amount": str(25 * unit), "exclusion": "pumpswap_pool"} for _ in range(6)
        ]},
        source="helius_holders", kind="holder_snapshot", pool=None,
    )
    source = _write(tmp_path / "holders.jsonl", event)
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    snapshot, = load_fixture(out)
    assert snapshot.payload == {"top10_pct": 52.77777777777778}


@pytest.mark.parametrize(("supply", "creator_fields", "expected"), [
    ("100", {}, {"top10_pct": None}),
    ("100", {"creator": None, "creator_amount": None}, {"top10_pct": None, "creator_pct": None}),
    ("0", {"creator": "creator-address", "creator_amount": "20"}, {"top10_pct": None, "creator_pct": None}),
    ("100", {"creator": "creator-address", "creator_amount": "20"}, {"top10_pct": None, "creator_pct": 20}),
])
def test_prepare_creator_percentage_with_insufficient_top10_data(tmp_path, supply, creator_fields, expected):
    event = _event(
        {"supply": supply, "complete_list": False, "accounts": [], **creator_fields},
        source="helius_holders", kind="holder_snapshot", pool=None,
    )
    source = _write(tmp_path / "holders.jsonl", event)
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    snapshot, = load_fixture(out)
    assert snapshot.payload == expected


_SOL = "So11111111111111111111111111111111111111112"
_USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
_HOLDER_TIME = "2026-12-04T00:01:00Z"


def _curve_holder(**curve_overrides):
    return _event({
        "supply": "100", "accounts": [], "complete_list": True,
        "curve": {
            "address": "pool-a", "quote_mint": _SOL, "complete": False,
            "real_quote_reserves": "2500000000", **curve_overrides,
        },
    }, source="helius_holders", kind="holder_snapshot", pool=None,
        event_time=_HOLDER_TIME, known_time=_HOLDER_TIME)


def _curve_price(native="0.0002", quote=_SOL, **event_overrides):
    return _event({
        "priceUsd": "0.02", "priceNative": native, "quoteToken": {"address": quote},
    }, **event_overrides)


@pytest.mark.parametrize(("pair", "curve", "expected"), [
    (_curve_price(), {}, 250),
    (_curve_price(known_time=_HOLDER_TIME), {}, 250),
    (None, {"quote_mint": _USDC, "real_quote_reserves": "12500001"}, 12.500001),
    (_curve_price(), {"complete": True}, None),
    (_curve_price(), {"quote_mint": "unknown"}, None),
    (_curve_price(event_time="2026-12-03T23:59:59Z", known_time="2026-12-03T23:59:59Z"), {}, None),
    (_curve_price(known_time="2026-12-04T00:01:01Z"), {}, None),
    (_curve_price(pool="other"), {}, None),
    (_curve_price(mint="other"), {}, None),
    (_curve_price(quote=_USDC), {}, None),
    (_curve_price(native="0"), {}, None),
    (_curve_price(native="Infinity"), {}, None),
    (_curve_price(native="1_0"), {}, None),
    (_curve_price(native="0.000000000000000000000000000000000000000002"), {}, 2.5e40),
])
def test_curve_liquidity(tmp_path, pair, curve, expected):
    records = [_curve_holder(**curve)]
    if pair is not None:
        records.append(pair)
    source = _write(tmp_path / "source.jsonl", *records)
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    holder = next(event for event in load_fixture(out) if event.source == "helius_holders")
    assert holder.payload == ({"top10_pct": 0} if expected is None else {
        "top10_pct": 0, "liquidity_usd": expected,
    })


def test_latest_qualifying_curve_price_survives_pool_selection(tmp_path):
    source = _write(
        tmp_path / "source.jsonl", _curve_holder(),
        _curve_price(native="0.0001", known_time=LATER),
        _event({"priceUsd": "1"}, pool="pool-0", known_time=LATER),
        _curve_price(),
        _curve_price(native="0", known_time=_HOLDER_TIME),
    )
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    snapshots = load_fixture(out)
    latest_price_time = datetime.fromisoformat(LATER)
    assert [event.pool for event in snapshots if event.known_time == latest_price_time] == ["pool-0"]
    holder = next(event for event in snapshots if event.source == "helius_holders")
    assert holder.payload["liquidity_usd"] == 500


def test_holder_curve_preserves_observed_dex_liquidity(tmp_path):
    source = _write(
        tmp_path / "source.jsonl",
        _event({"liquidity": {"usd": 200}}),
        _curve_holder(quote_mint=_USDC),
        _curve_holder(complete=True),
    )
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    dex, *holders = load_fixture(out)
    assert dex.payload == {"liquidity_usd": 200}
    assert len(holders) == 2
    assert all("liquidity_usd" not in holder.payload for holder in holders)


def test_pair_quote_metadata_preserves_prepared_bytes(tmp_path):
    enriched = []
    for line in FIXTURE.read_text().splitlines():
        record = json.loads(line)
        if record["kind"] == "pair_snapshot":
            record["payload"].update(priceNative="0.0002", quoteToken={"address": _SOL})
        enriched.append(record)
    source = _write(tmp_path / "enriched.jsonl", *enriched)
    baseline = tmp_path / "baseline.jsonl"
    out = tmp_path / "out.jsonl"
    assert _prepare(baseline, FIXTURE) == _prepare(out, source) == 0
    assert out.read_bytes() == baseline.read_bytes()


@pytest.mark.parametrize(("volume", "txns", "expected"), [
    ({}, {"buys": 0, "sells": 0.0}, 0),
    ({}, {"buys": 1, "sells": 0}, None),
    ({}, None, None),
    ({}, [], None),
    ({}, {"buys": "0", "sells": 0}, None),
    ({}, {"buys": False, "sells": 0}, None),
    ({}, {"buys": 0}, None),
    ({"m5": 12.5, "h1": 25}, {"buys": 0, "sells": 0}, (12.5, 25)),
    ({"m5": None, "h1": "0"}, {"buys": 0, "sells": 0}, None),
])
def test_volume_inferred_only_for_absent_keys_with_zero_transactions(tmp_path, volume, txns, expected):
    payload = {"volume": volume}
    if txns is not None:
        payload["txns"] = {"m5": txns, "h1": txns}
    source = _write(tmp_path / "source.jsonl", _event(payload))
    out = tmp_path / "out.jsonl"
    assert _prepare(out, source) == 0
    event, = load_fixture(out)
    if expected is None:
        assert "vol_5m" not in event.payload
        assert "vol_1h" not in event.payload
    else:
        volumes = expected if isinstance(expected, tuple) else (expected, expected)
        assert (event.payload["vol_5m"], event.payload["vol_1h"]) == volumes
    assert "price_change_1h_pct" not in event.payload
