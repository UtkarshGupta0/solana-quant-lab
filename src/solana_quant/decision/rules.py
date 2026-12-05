"""Deterministic baseline using the screening engine."""

from collections.abc import Mapping
from datetime import datetime
from typing import cast

from solana_quant.features import FieldValue, MarketState, Missing
from solana_quant.screening import ScreeningConfig, Verdict, screen

from .types import Decision, DecisionRequest


class _RequestMarket(MarketState):
    """Expose copied request observations through the screening read interface."""

    def __init__(self, features: Mapping[str, Mapping]) -> None:
        self._features = features

    def require(self, mint: str, t: datetime, field: str) -> FieldValue | Missing:
        observation = self._features.get(field)
        if observation is None:
            return Missing(field, "field_not_observed")
        if observation["reason"] is not None:
            return Missing(field, observation["reason"])
        return FieldValue(observation["value"], t, "decision_request", t)


class RulesBackend:
    def __init__(self, strategy_config: ScreeningConfig, *, _replay_empty_pass: bool = False) -> None:
        self._config = strategy_config
        self._replay_empty_pass = _replay_empty_pass

    def evaluate(self, market: MarketState, mint: str, t: datetime) -> Verdict:
        if self._replay_empty_pass and not self._config.gates:
            return Verdict(True, self._config.rule_version, ())
        return screen(market, mint, t, self._config)

    def verdict(self, request: DecisionRequest) -> Verdict:
        features = cast(Mapping[str, Mapping], request.state.get("features", {}))
        market = _RequestMarket(features)
        return self.evaluate(market, request.mint, request.as_of)

    def decide(self, request: DecisionRequest) -> Decision:
        return self.decision_from_verdict(self.verdict(request))

    def decision_from_verdict(self, verdict: Verdict) -> Decision:
        passed = verdict.passed
        return Decision(
            "enter" if passed else "skip", {"enter": float(passed), "skip": float(not passed)},
            "rules", self._config.rule_version, "ok", 1, 0.0, 0, 0.0, None,
        )
