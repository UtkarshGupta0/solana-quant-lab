from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tomllib import loads

import pytest

from solana_quant.data import Event
from solana_quant.features import MarketState, MarketStateConfig
from solana_quant.screening import GateResult, load_config, screen

STRATEGIES = Path(__file__).resolve().parents[2] / "configs" / "strategies"
BASELINE = STRATEGIES / "bramo-v1.toml"
VARIANT = STRATEGIES / "bramo-v1-creator25.toml"
T = datetime(2026, 12, 4, tzinfo=UTC)
PASSING = {
    "token_age_min": 10,
    "liquidity_usd": 20000,
    "lp_locked_or_burned_pct": 90,
    "insider_bundle_pct": 20,
    "creator_pct": 5,
    "top10_pct": 30,
    "qualifying_wallets_holding": 3,
    "listed_wallet_sells_60m": 0,
    "vol_5m": 0.1,
    "vol_1h": 0.4,
    "buys_5m": 2,
    "sells_5m": 1,
    "price_change_1h_pct": 300,
    "mint_authority_revoked": True,
    "freeze_authority_revoked": True,
}


def evaluate(payload, config=None, *, observed_at=T, max_age=None):
    event = Event("test", "snapshot", "mint", observed_at, observed_at, payload, 1)
    state = MarketState([event], MarketStateConfig(max_age or {}))
    return screen(state, event.mint, T, config or load_config(BASELINE))


def test_all_pass_and_rule_version():
    config = load_config(BASELINE)
    verdict = evaluate(PASSING, config)
    assert verdict.passed
    assert verdict.rule_version == config.rule_version == sha256(BASELINE.read_bytes()).hexdigest()
    assert len(verdict.gates) == 13
    assert all(result.outcome == "pass" for result in verdict.gates)
    assert {gate.field: gate.lookback_min for gate in config.gates if gate.lookback_min} == {
        "listed_wallet_sells_60m": 60,
    }


@pytest.mark.parametrize(
    ("gate", "field", "failing"),
    [
        ("token_age_min", "token_age_min", 9.99),
        ("liquidity_usd", "liquidity_usd", 19999.99),
        ("lp_locked_or_burned_pct", "lp_locked_or_burned_pct", 89.99),
        ("insider_bundle_pct", "insider_bundle_pct", 20.01),
        ("creator_pct", "creator_pct", 5.01),
        ("top10_pct", "top10_pct", 30.01),
        ("qualifying_wallets_holding", "qualifying_wallets_holding", 2),
        ("listed_wallet_sells_60m", "listed_wallet_sells_60m", 1),
        ("heat", "vol_5m", 0.0999),
        ("net_buys_5m", "buys_5m", 0),
        ("price_change_1h_pct", "price_change_1h_pct", 300.01),
        ("mint_authority_revoked", "mint_authority_revoked", False),
        ("freeze_authority_revoked", "freeze_authority_revoked", False),
    ],
)
def test_each_gate_fails_independently(gate, field, failing):
    verdict = evaluate(PASSING | {field: failing})
    assert not verdict.passed
    assert [(result.gate, result.outcome) for result in verdict.gates if result.outcome != "pass"] == [
        (gate, "fail"),
    ]


def test_config_operator_decides_equality(tmp_path):
    path = tmp_path / "rules.toml"
    path.write_text(
        BASELINE.read_text()
        .replace('operator = ">="', 'operator = ">"')
        .replace('operator = "<="', 'operator = "<"')
        .replace('operator = ">"\nvalue = 0', 'operator = ">="\nvalue = 0')
    )
    tied = PASSING | {"buys_5m": PASSING["sells_5m"]}
    verdict = evaluate(tied)
    assert [result for result in verdict.gates if result.outcome != "pass"] == [
        GateResult("net_buys_5m", "fail", 0),
    ]
    changed = evaluate(tied, load_config(path))
    assert not changed.passed
    assert {result.gate for result in changed.gates if result.outcome == "pass"} == {
        "net_buys_5m", "mint_authority_revoked", "freeze_authority_revoked",
    }
    assert all(result.outcome != "abstain" for result in changed.gates)


def test_missing_and_stale_observations_abstain():
    payload = dict(PASSING)
    del payload["vol_5m"]
    verdict = evaluate(
        payload, observed_at=T - timedelta(seconds=2), max_age={"liquidity_usd": timedelta(seconds=1)},
    )
    assert not verdict.passed
    assert [result for result in verdict.gates if result.outcome != "pass"] == [
        GateResult("liquidity_usd", "abstain", reason="max_age_exceeded"),
        GateResult("heat", "abstain", reason="field_not_observed"),
    ]


@pytest.mark.parametrize(
    ("field", "value", "gate", "reason"),
    [
        ("vol_1h", 0, "heat", "heat_baseline_zero"),
        ("vol_5m", True, "heat", "invalid_field_value"),
        ("sells_5m", "1", "net_buys_5m", "invalid_field_value"),
        ("listed_wallet_sells_60m", False, "listed_wallet_sells_60m", "invalid_field_value"),
        ("mint_authority_revoked", 1, "mint_authority_revoked", "invalid_field_value"),
    ],
)
def test_unusable_observations_abstain(field, value, gate, reason):
    verdict = evaluate(PASSING | {field: value})
    assert not verdict.passed
    assert [result for result in verdict.gates if result.outcome != "pass"] == [
        GateResult(gate, "abstain", reason=reason),
    ]


def test_creator_variant():
    baseline = load_config(BASELINE)
    variant = load_config(VARIANT)
    assert variant.rule_version != baseline.rule_version
    creator_gate = next(gate for gate in variant.gates if gate.field == "creator_pct")
    assert creator_gate.value == 25
    assert "B-32" in creator_gate.source
    assert variant.gates == tuple(
        replace(gate, value=25, source=creator_gate.source) if gate.field == "creator_pct" else gate
        for gate in baseline.gates
    )
    payload = PASSING | {"creator_pct": 10}
    original = evaluate(payload, baseline)
    alternate = evaluate(payload, variant)
    assert not original.passed
    assert alternate.passed
    assert alternate.gates == tuple(
        replace(result, outcome="pass") if result.gate == "creator_pct" else result
        for result in original.gates
    )
    assert evaluate(PASSING | {"creator_pct": 25}, variant).passed
    assert not evaluate(PASSING | {"creator_pct": 25.01}, variant).passed


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('operator = ">="', 'operator = "~="', "unknown operator"),
        ('unit = "min"\n', "", "missing unit"),
        ('field = "token_age_min"', 'field = "unknown"', "unknown field"),
        ("value = 10", "value = true", "finite number"),
        ("value = 10", "value = inf", "finite number"),
        ("value = true", "value = 1", "threshold must be true"),
        ("lookback_min = 60", "lookback_min = 59", "lookback_min must be 60"),
        ('name = "token_age_min"', 'name = "liquidity_usd"', "gate names must be unique"),
        ('unit = "min"', 'unit = "min"\noptional = true', "unexpected keys"),
    ],
)
def test_loader_rejects_malformed_entries(tmp_path, old, new, message):
    path = tmp_path / "invalid.toml"
    path.write_text(BASELINE.read_text().replace(old, new, 1))
    with pytest.raises(ValueError, match=message):
        load_config(path)


def test_config_version_tracks_raw_bytes(tmp_path):
    path = tmp_path / "with-comment.toml"
    raw = BASELINE.read_bytes() + b"\n# comment\n"
    path.write_bytes(raw)
    assert loads(raw.decode()) == loads(BASELINE.read_text())
    assert load_config(path).rule_version == sha256(raw).hexdigest()
    assert load_config(path).rule_version != load_config(BASELINE).rule_version
