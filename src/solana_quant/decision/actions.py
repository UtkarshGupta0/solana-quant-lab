"""Derive entry options from trusted replay state."""

from decimal import Decimal

from solana_quant.screening import GateResult, Verdict
from solana_quant.screening.config import is_number
from solana_quant.simulator.ledger import _subtract

from .types import EntryContext, Option, _ReplayEntryContext

SKIP = Option("skip", "Do not submit an entry order.")
ENTER = Option("enter", "Submit a simulated buy.")


def _strategy_passes(context: EntryContext) -> bool:
    config, verdict = context.strategy_config, context.verdict
    if config is None or not isinstance(verdict, Verdict) or verdict.passed is not True:
        return False
    return (
        verdict.rule_version == config.rule_version
        and len(verdict.gates) == len(config.gates)
        and all(
            isinstance(result, GateResult) and result.gate == gate.name and result.outcome == "pass"
            for gate, result in zip(config.gates, verdict.gates, strict=True)
        )
    )


def entry_options(context: EntryContext) -> tuple[Option, ...]:
    """Offer enter only when the context permits an order."""
    if context.held or context.pending or context.guard_allows is not True:
        return (SKIP,)
    if not _strategy_passes(context):
        return (SKIP,)

    if isinstance(context, _ReplayEntryContext):
        # Historical replays use the frozen strategy's gates, including ablations.
        # Delayed orders reserve the ticket and validate the snapshot at settlement.
        # Immediate orders validate the snapshot and let execution price the fill
        # before the ledger checks cash (a partial fill can cost less than a ticket).
        allowed = (
            _subtract(context.cash, context.reserved_cash) >= context.ticket
            if context.delayed else context.snapshot_valid
        )
    else:
        liquidity = context.liquidity_usd
        allowed = (
            context.snapshot_valid is True
            and context.cash.is_finite()
            and context.reserved_cash.is_finite()
            and context.reserved_cash >= 0
            and context.ticket.is_finite()
            and context.ticket > 0
            and _subtract(context.cash, context.reserved_cash) >= context.ticket
            and context.mint_authority_revoked is True
            and context.freeze_authority_revoked is True
            and (liquidity.is_finite() if isinstance(liquidity, Decimal) else is_number(liquidity))
            and liquidity > 0
        )
    return (SKIP, ENTER) if allowed else (SKIP,)
