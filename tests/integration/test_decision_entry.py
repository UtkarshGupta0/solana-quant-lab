import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from solana_quant.data import Event
from solana_quant.decision import Decision, EntryContext, RulesBackend, entry_request
from solana_quant.evaluation.replay_runner import DEFAULT_EXECUTION, run_replay
from solana_quant.features import MarketState, MarketStateConfig
from solana_quant.screening import Gate, ScreeningConfig, screen

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("age", [5, 15])
def test_bridge_and_rules_use_only_point_in_time_features(age):
    event = Event(
        "test", "snapshot", "mint", NOW, NOW,
        {"token_age_min": age, "price_usd": 1, "liquidity_usd": 1000, "private": "excluded"}, 1,
    )
    t = NOW + timedelta(seconds=30)
    later = replace(
        event, known_time=t + timedelta(seconds=1), payload={"id": "later", "token_age_min": 20 - age},
    )
    freshness = MarketStateConfig({"price_usd": timedelta(seconds=10)})
    market = MarketState([event], freshness)
    config = ScreeningConfig((Gate("age", "token_age_min", ">=", 10, "min", "test"),), "v1")
    verdict = screen(market, "mint", t, config)
    context = EntryContext(
        "mint", t, "entry", Decimal(25), Decimal("0.05"), False, False, True,
        Decimal(100), Decimal(0), True, config, verdict, True, True, Decimal(1000),
    )
    features = ["token_age_min", "price_usd", "liquidity_usd", "private", "buys_5m"]
    request = entry_request(market, "mint", t, context, features)
    extended = MarketState([event, later], freshness)
    assert extended.require("mint", later.known_time, "token_age_min").value == 20 - age
    assert request == entry_request(extended, "mint", t, context, features)
    assert request.state["features"] == {
        "token_age_min": {"value": age, "reason": None},
        "price_usd": {"value": None, "reason": "max_age_exceeded"},
        "liquidity_usd": {"value": 1000, "reason": None},
        "buys_5m": {"value": None, "reason": "field_not_observed"},
    }
    assert request.state["gates"][0]["outcome"] == verdict.gates[0].outcome
    decision = RulesBackend(config).decide(request)
    assert decision.choice == ("enter" if verdict.passed else "skip")
    assert decision.probabilities == {"enter": float(verdict.passed), "skip": float(not verdict.passed)}
    assert decision.status == "ok"
    assert decision.cost_usd == decision.input_tokens == 0


@pytest.mark.parametrize("latency", [0, 1])
def test_replay_buy_requires_admission(tmp_path, monkeypatch, latency):
    def error(self, request):
        assert request.question == "entry.v1"
        return Decision("enter", {"enter": 1.0, "skip": 0.0}, "test", "v1", "error", 1, 0.0, 0, 0.0, None)

    monkeypatch.setattr(RulesBackend, "decide", error)
    run_replay(
        ROOT / "tests/fixtures/replay/screening.jsonl",
        ROOT / "configs/strategies/bramo-v1.toml",
        ROOT / "configs/strategies/bramo-v1-exits.toml",
        tmp_path,
        execution=replace(DEFAULT_EXECUTION, latency=timedelta(seconds=latency)),
    )
    assert json.loads((tmp_path / "summary.json").read_text())["trades"] == 0
