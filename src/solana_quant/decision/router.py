"""Escalate requests with advisory abstentions to a fallback backend."""

from dataclasses import replace

from solana_quant.screening import ScreeningConfig

from .rules import RulesBackend
from .types import Backend, Decision, DecisionRequest

HARD_FIELDS = frozenset({"liquidity_usd", "mint_authority_revoked", "freeze_authority_revoked"})


class RouterBackend:
    def __init__(self, rules_config: ScreeningConfig, fallback: Backend) -> None:
        self._rules = RulesBackend(rules_config)
        self._hard_gates = {gate.name for gate in rules_config.gates if gate.field in HARD_FIELDS}
        self._fallback = fallback

    def decide(self, request: DecisionRequest) -> Decision:
        verdict = self._rules.verdict(request)
        abstaining = {gate.gate for gate in verdict.gates if gate.outcome == "abstain"}
        if abstaining and not (abstaining & self._hard_gates) and all(
            gate.outcome != "fail" for gate in verdict.gates
        ):
            return replace(self._fallback.decide(request), backend="router", detail="escalated")
        return replace(self._rules.decision_from_verdict(verdict), backend="router", detail="rules")
