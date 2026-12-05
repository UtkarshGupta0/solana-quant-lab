"""Bounded collection of public market snapshots."""

from solana_quant import __version__

WRAPPED_SOL_MINT = "So11111111111111111111111111111111111111112"
DEFAULT_USER_AGENT = f"solana-quant-lab/{__version__} (research; read-only)"


def reject_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")
