from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from solana_quant.decision import Decision, DecisionRequest, EntryContext, Option, admit, entry_options
from solana_quant.screening import Gate, GateResult, ScreeningConfig, Verdict

NOW = datetime(2026, 1, 1, tzinfo=UTC)
GATE = Gate("age", "token_age_min", ">=", 10, "min", "test")
VERDICT = Verdict(True, "v1", (GateResult("age", "pass", 12),))
CONTEXT = EntryContext(
    mint="mint", as_of=NOW, order_id="entry", ticket=Decimal(25),
    max_slippage_pct=Decimal("0.05"), held=False, pending=False, guard_allows=True,
    cash=Decimal(30), reserved_cash=Decimal(5), snapshot_valid=True,
    strategy_config=ScreeningConfig((GATE,), "v1"), verdict=VERDICT,
    mint_authority_revoked=True, freeze_authority_revoked=True, liquidity_usd=Decimal(1000),
)
ENTER = Decision("enter", {"enter": 1.0, "skip": 0.0}, "test", "v1", "ok", 1, 0.0, 0, 0.0, None)


@pytest.mark.parametrize("changes", [
    {"held": True}, {"pending": True}, {"guard_allows": False},
    {"reserved_cash": Decimal("5.001")}, {"snapshot_valid": False},
    {"mint_authority_revoked": False}, {"mint_authority_revoked": None},
    {"freeze_authority_revoked": False}, {"freeze_authority_revoked": None},
    {"liquidity_usd": None}, {"liquidity_usd": Decimal(0)}, {"liquidity_usd": Decimal("NaN")},
    {"strategy_config": None}, {"verdict": None},
    {"verdict": replace(VERDICT, gates=())},
    {"verdict": replace(VERDICT, passed=False)},
    {"verdict": replace(VERDICT, rule_version="other")},
    {"verdict": replace(VERDICT, gates=(GateResult("age", "abstain"),))},
    {"verdict": replace(VERDICT, gates=(GateResult("other", "pass"),))},
])
def test_entry_options_fail_closed(changes):
    assert {option.name for option in entry_options(CONTEXT)} == {"enter", "skip"}
    assert [option.name for option in entry_options(replace(CONTEXT, **changes))] == ["skip"]


@pytest.mark.parametrize(("changes", "reason"), [
    ({"status": "error"}, "decision_status"),
    ({"status": "abstain"}, "decision_status"),
    ({"probabilities": {"enter": float("nan"), "skip": 0.0}}, "invalid_probability"),
    ({"probabilities": {"enter": float("inf"), "skip": 0.0}}, "invalid_probability"),
    ({"probabilities": {"enter": 0.5, "skip": 0.4}}, "probability_sum"),
    ({"probabilities": {"enter": 1.0, "skip": 0.0, "sell": 0.0}}, "probability_keys"),
    ({"probabilities": {"enter": 1.0}}, "probability_keys"),
    ({"choice": "sell"}, "unavailable_choice"),
])
def test_admission_rejects_invalid_decisions(changes, reason, caplog):
    with caplog.at_level("DEBUG", logger="solana_quant.decision.admission"):
        assert admit(replace(ENTER, **changes), CONTEXT) is None
    assert reason in caplog.text


def test_admission_derives_options_from_trusted_context():
    fabricated = DecisionRequest("entry.v1", "mint", NOW, {}, entry_options(CONTEXT), "skip")
    untrusted_response = replace(ENTER, probabilities={option.name: float(option.name == "enter")
                                                      for option in fabricated.options})
    blocked = replace(CONTEXT, held=True)
    assert admit(untrusted_response, blocked) is None
    assert admit(replace(untrusted_response, probabilities={"skip": 1.0}), blocked) is None

    order = admit(ENTER, CONTEXT)
    assert order is not None
    assert (order.order_id, order.mint, order.side, order.size) == ("entry", "mint", "buy", Decimal(25))


def test_request_hash_canonicalizes_state_and_uses_option_names():
    request = DecisionRequest(
        "entry.v1", "mint", NOW, {"at": NOW, "quote": Decimal("25.00")}, (Option("skip", "a"),), "skip",
    )
    equal = replace(request, state={"quote": Decimal("25.00"), "at": NOW}, options=(Option("skip", "b"),))
    assert equal.request_hash == request.request_hash
    assert replace(request, state={"quote": Decimal("26.00"), "at": NOW}).request_hash != request.request_hash
