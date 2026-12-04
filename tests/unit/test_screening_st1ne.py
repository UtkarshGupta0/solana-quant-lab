from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from solana_quant.data import Event
from solana_quant.features import MarketState, MarketStateConfig
from solana_quant.screening import GateResult, load_config, screen

STRATEGIES = Path(__file__).resolve().parents[2] / "configs" / "strategies"
BASELINE = STRATEGIES / "st1ne-v1.toml"
STRICT = STRATEGIES / "st1ne-v1-strict.toml"
T = datetime(2026, 12, 4, tzinfo=UTC)
PASSING = {
    "liquidity_usd": 21000,
    "token_age_min": 359,
    "top10_pct": 34,
    "creator_pct": 4,
    "mint_authority_revoked": True,
}


def evaluate(payload, path, *, observed_at=T, max_age=None):
    event = Event("test", "snapshot", "mint", observed_at, observed_at, payload, 1)
    state = MarketState([event], MarketStateConfig(max_age or {}))
    return screen(state, event.mint, T, load_config(path))


def test_configs_load_with_exact_gates():
    assert STRICT.read_text() == (
        BASELINE.read_text()
        .replace('operator = ">="', 'operator = ">"')
        .replace('operator = "<="', 'operator = "<"')
    )
    for path, minimum, maximum in [(BASELINE, ">=", "<="), (STRICT, ">", "<")]:
        assert [
            (gate.field, gate.operator, gate.value, gate.unit)
            for gate in load_config(path).gates
        ] == [
            ("liquidity_usd", minimum, 20000, "USD"),
            ("token_age_min", maximum, 360, "min"),
            ("top10_pct", maximum, 35, "% of supply"),
            ("creator_pct", maximum, 5, "% of supply"),
            ("mint_authority_revoked", "==", True, "boolean"),
        ]
        assert evaluate(PASSING, path).passed


@pytest.mark.parametrize(
    ("field", "boundary"),
    [
        ("liquidity_usd", 20000),
        ("token_age_min", 360),
        ("top10_pct", 35.0),
        ("creator_pct", 5.0),
    ],
)
def test_numeric_boundaries(field, boundary):
    payload = PASSING | {field: boundary}
    assert evaluate(payload, BASELINE).passed

    verdict = evaluate(payload, STRICT)
    assert verdict.passed is False
    assert [result for result in verdict.gates if result.outcome != "pass"] == [
        GateResult(field, "fail", boundary),
    ]


@pytest.mark.parametrize("path", [BASELINE, STRICT], ids=["inclusive", "strict"])
def test_missing_mint_authority_abstains(path):
    payload = dict(PASSING)
    del payload["mint_authority_revoked"]

    verdict = evaluate(payload, path)
    assert verdict.passed is False
    assert [result for result in verdict.gates if result.outcome != "pass"] == [
        GateResult("mint_authority_revoked", "abstain", reason="field_not_observed"),
    ]


@pytest.mark.parametrize("path", [BASELINE, STRICT], ids=["inclusive", "strict"])
def test_stale_liquidity_abstains(path):
    verdict = evaluate(
        PASSING,
        path,
        observed_at=T - timedelta(seconds=2),
        max_age={"liquidity_usd": timedelta(seconds=1)},
    )
    assert verdict.passed is False
    assert [result for result in verdict.gates if result.outcome != "pass"] == [
        GateResult("liquidity_usd", "abstain", reason="max_age_exceeded"),
    ]
