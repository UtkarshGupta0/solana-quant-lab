"""quant-lab command line entry point."""

import argparse
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from solana_quant import __version__
from solana_quant.evaluation.replay_runner import (
    DEFAULT_CASH,
    DEFAULT_EXECUTION,
    DEFAULT_MAX_AGE_SECONDS,
    DEFAULT_SLIPPAGE,
    run_replay,
)
from solana_quant.simulator.execution import ExecutionParams


def _decimal_arg(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("expected a decimal number") from error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quant-lab", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    replay = commands.add_parser(
        "replay", help="run an offline fixture", formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    replay.add_argument("--fixture", required=True, type=Path, help="versioned JSONL input")
    replay.add_argument("--strategy", required=True, type=Path, help="screening TOML rules")
    replay.add_argument("--exits", required=True, type=Path, help="watcher TOML rules")
    replay.add_argument("--out", required=True, type=Path, help="directory for fresh replay artifacts")
    replay.add_argument("--starting-cash", type=_decimal_arg, default=DEFAULT_CASH, help="initial quote balance")
    replay.add_argument(
        "--latency-seconds", type=float, default=DEFAULT_EXECUTION.latency.total_seconds(),
        help="seconds from decision to simulated fill",
    )
    replay.add_argument(
        "--max-pool-fraction", type=_decimal_arg, default=DEFAULT_EXECUTION.max_pool_fraction,
        help="maximum fill as a fraction of input reserves",
    )
    replay.add_argument(
        "--fee-pct", type=_decimal_arg, default=DEFAULT_EXECUTION.fee_pct,
        help="fee fraction (0.01 means 1%%)",
    )
    replay.add_argument(
        "--max-slippage-pct", type=_decimal_arg, default=DEFAULT_SLIPPAGE,
        help="maximum slippage fraction (0.01 means 1%%)",
    )
    replay.add_argument(
        "--max-age-seconds", type=int, default=DEFAULT_MAX_AGE_SECONDS,
        help="maximum age applied to each market field used in replay",
    )
    args = parser.parse_args(argv)
    if args.command == "replay":
        try:
            run_replay(
                args.fixture, args.strategy, args.exits, args.out,
                starting_cash=args.starting_cash,
                execution=ExecutionParams(
                    timedelta(seconds=args.latency_seconds), args.max_pool_fraction, args.fee_pct,
                ),
                max_slippage_pct=args.max_slippage_pct,
                max_age_seconds=args.max_age_seconds,
            )
        except (ValueError, OSError, OverflowError) as error:
            replay.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
