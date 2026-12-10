"""quant-lab command line entry point."""

import argparse
import json
import os
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from solana_quant import __version__
from solana_quant.collect import helius_holders, helius_rpc, jupiter, pump_bundle, pump_feed, solana_rpc
from solana_quant.collect.collector import CollectionConfig, SystemClock, collect, read_lookups
from solana_quant.data.prepare import prepare_data
from solana_quant.evaluation.compare import run_comparison
from solana_quant.evaluation.decisions import run_evaluation
from solana_quant.evaluation.freshness import load_max_age_config
from solana_quant.evaluation.reconcile import verify_comparison, verify_run
from solana_quant.evaluation.replay_runner import (
    DEFAULT_CASH,
    DEFAULT_EXECUTION,
    DEFAULT_MAX_AGE_SECONDS,
    DEFAULT_SLIPPAGE,
    run_replay,
)
from solana_quant.pilot import PilotConfig, run_pilot
from solana_quant.simulator.execution import ExecutionParams


def _decimal_arg(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("expected a decimal number") from error


def _max_age_config_arg(value: str) -> Mapping[str, timedelta]:
    try:
        return load_max_age_config(Path(value))
    except (ValueError, OSError) as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quant-lab", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    prepare = commands.add_parser("prepare-data", help="convert collected events to a replay fixture")
    prepare.add_argument("--events", required=True, action="append", type=Path, help="collector JSONL input")
    prepare.add_argument("--out", required=True, type=Path, help="output JSONL fixture")
    prepare.add_argument("--wallets", type=Path, metavar="FILE", help="time-versioned qualifying wallet TOML")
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
    verify = commands.add_parser("verify-run", help="reconcile existing replay or compare artifacts")
    target = verify.add_mutually_exclusive_group(required=True)
    target.add_argument("--run", type=Path)
    target.add_argument("--compare", type=Path)
    compare = commands.add_parser(
        "compare", help="compare strategies on a recorded fixture",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    compare.add_argument("--fixture", required=True, type=Path, help="versioned JSONL input")
    compare.add_argument("--exits", required=True, type=Path, help="watcher TOML rules")
    compare.add_argument("--out", required=True, type=Path, help="directory for comparison artifacts")
    compare.add_argument("--strategy", required=True, action="append", type=Path, help="screening TOML rules")
    compare.add_argument("--ablate", action="append", help="remove one named gate per variant")
    compare.add_argument("--fee-pct", action="extend", nargs="+", type=_decimal_arg, help="fee fractions to test")
    compare.add_argument("--latency-s", action="extend", nargs="+", type=float, help="fill latencies in seconds")
    compare.add_argument("--starting-cash", type=_decimal_arg, default=DEFAULT_CASH, help="initial quote balance")
    compare.add_argument(
        "--max-slippage-pct", type=_decimal_arg, default=DEFAULT_SLIPPAGE,
        help="maximum slippage fraction (0.01 means 1%%)",
    )
    evaluate = commands.add_parser("evaluate-decisions", help="evaluate entry decisions")
    evaluate.add_argument("--fixture", required=True, type=Path, help="versioned JSONL input")
    evaluate.add_argument("--strategies", required=True, type=Path, help="directory of screening TOML rules")
    evaluate.add_argument("--exits", required=True, type=Path, help="watcher TOML rules")
    evaluate.add_argument("--out", required=True, type=Path, help="new output directory")
    jev_mode = evaluate.add_mutually_exclusive_group()
    jev_mode.add_argument("--enable-jev", action="store_true", help="enable live Jev inference")
    jev_mode.add_argument("--jev-archive", type=Path, help="replay a Jev attempt archive offline")
    evaluate.add_argument("--jev-max-calls", type=int, help="maximum live HTTP attempts, including retries")
    for command in (replay, compare, evaluate):
        command.add_argument(
            "--max-age-config", metavar="PATH", type=_max_age_config_arg,
            help="TOML file with per-field max_age_seconds overrides",
        )
    collection = commands.add_parser("collect", help="poll market data, mint authorities, or largest token accounts")
    collection.add_argument(
        "--source", choices=(
            "dexscreener", jupiter.SOURCE, solana_rpc.SOURCE, helius_rpc.SOURCE,
            helius_holders.SOURCE, pump_feed.SOURCE, pump_bundle.SOURCE,
        ),
        default="dexscreener",
    )
    collection.add_argument("--config", required=True, type=Path, help="collector TOML settings")
    collection.add_argument(
        "--tokens", type=Path,
        help=(
            "one mint per line for Solana or Helius RPC, token or pair:ADDRESS for DexScreener, "
            "or INPUT_MINT OUTPUT_MINT AMOUNT for Jupiter"
        ),
    )
    collection.add_argument("--out", required=True, type=Path, help="directory for append-only JSONL outputs")
    collection.add_argument("--duration", type=float, metavar="S", help="shorten the configured run to S seconds")
    collection.add_argument("--dry-run", action="store_true", help="print the polling order without making requests")
    pilot = commands.add_parser("pilot", help="run a round-based research collection pilot")
    pilot.add_argument("--config", required=True, type=Path, help="pilot TOML settings")
    pilot.add_argument("--out", required=True, type=Path, help="directory for pilot outputs")
    args = parser.parse_args(argv)
    if args.command == "prepare-data":
        try:
            written, skipped = prepare_data(args.events, args.out, wallets=args.wallets)
        except (ValueError, OSError) as error:
            prepare.error(str(error))
        for label, counts in (("written", written), ("skipped", skipped)):
            for (source, kind), count in sorted(counts.items()):
                print(f"{label} {source} {kind}: {count}")
    elif args.command == "verify-run":
        result = verify_run(args.run) if args.run is not None else verify_comparison(args.compare)
        print(json.dumps(result))
        return int(result["status"] != "ok")
    elif args.command == "replay":
        try:
            run_replay(
                args.fixture, args.strategy, args.exits, args.out,
                starting_cash=args.starting_cash,
                execution=ExecutionParams(
                    timedelta(seconds=args.latency_seconds), args.max_pool_fraction, args.fee_pct,
                ),
                max_slippage_pct=args.max_slippage_pct,
                max_age_seconds=args.max_age_seconds, max_age=args.max_age_config,
            )
        except (ValueError, OSError, OverflowError) as error:
            replay.error(str(error))
        result = verify_run(args.out)
        if result["status"] != "ok":
            print(json.dumps(result))
            return 1
    elif args.command == "compare":
        try:
            run_comparison(
                args.fixture, args.strategy, args.exits, args.out,
                ablate=args.ablate or (),
                fee_pcts=args.fee_pct or (DEFAULT_EXECUTION.fee_pct,),
                latencies=args.latency_s or (DEFAULT_EXECUTION.latency.total_seconds(),),
                starting_cash=args.starting_cash,
                max_slippage_pct=args.max_slippage_pct, max_age=args.max_age_config,
            )
        except (ValueError, OSError, OverflowError) as error:
            compare.error(str(error))
        result = verify_comparison(args.out)
        if result["status"] != "ok":
            print(json.dumps(result))
            return 1
    elif args.command == "evaluate-decisions":
        if args.enable_jev != (args.jev_max_calls is not None):
            evaluate.error("--enable-jev and --jev-max-calls are required together")
        try:
            run_evaluation(
                args.fixture, args.strategies, args.exits, args.out,
                jev_max_calls=args.jev_max_calls, jev_archive=args.jev_archive,
                max_age=args.max_age_config,
            )
        except (ValueError, OSError, TypeError, OverflowError) as error:
            evaluate.error(str(error))
    elif args.command == "pilot":
        try:
            reason = run_pilot(PilotConfig.load(args.config), args.out)
        except (ValueError, OSError) as error:
            pilot.error(str(error))
        return {"collector_failed": 1, "interrupted": 130}.get(reason, 0)
    elif args.command == "collect":
        try:
            out = args.out
            decoder = None
            sequence = None
            transport_options = {}
            endpoint = None
            skipped_count = None
            if args.source == pump_feed.SOURCE:
                if args.tokens is not None:
                    raise ValueError("--tokens is not accepted for pump_feed")
            elif args.tokens is None:
                raise ValueError("the following arguments are required: --tokens")
            if args.source == jupiter.SOURCE:
                config = jupiter.JupiterConfig.load(args.config)
                lookups = jupiter.read_jupiter_lookups(args.tokens)
                decoder = jupiter.quote_events
                internal = Path.cwd() / "data" / "internal"
                out = out.resolve()
                if not out.is_relative_to(internal) or any(
                    not (out / name).resolve().is_relative_to(internal)
                    for name in ("raw.jsonl", "events.jsonl", "runs.jsonl")
                ):
                    raise ValueError("Jupiter --out must resolve inside data/internal")
            elif args.source == solana_rpc.SOURCE:
                config = solana_rpc.SolanaRpcConfig.load(args.config)
                lookups = solana_rpc.read_solana_rpc_lookups(args.tokens)
                decoder = solana_rpc.mint_authority_events
            elif args.source in (helius_rpc.SOURCE, helius_holders.SOURCE, pump_feed.SOURCE, pump_bundle.SOURCE):
                if not args.dry_run:
                    api_key = os.environ.get(helius_rpc.API_KEY_ENV)
                    if not api_key:
                        raise ValueError(f"{helius_rpc.API_KEY_ENV} must be set for Helius RPC collection")
                    transport_options["api_key"] = api_key
                if args.source == pump_feed.SOURCE:
                    config = pump_feed.PumpFeedConfig.load(args.config)
                    lookups = pump_feed.FEEDS
                    if not args.dry_run:
                        feed = pump_feed.PumpFeed(config, out)
                        sequence = feed.poll
                        skipped_count = feed.skipped_count
                elif args.source == pump_bundle.SOURCE:
                    config = pump_bundle.PumpBundleConfig.load(args.config)
                    bundle = pump_bundle.PumpBundle(config, out)
                    lookups = bundle.lookups(args.tokens)
                    sequence = bundle.poll
                else:
                    config = helius_rpc.HeliusRpcConfig.load(args.config)
                    lookups = helius_rpc.read_helius_rpc_lookups(args.tokens)
                    if args.source == helius_holders.SOURCE:
                        lookups = helius_holders.rotate_lookups(lookups, out)
                        sequence = helius_holders.holder_snapshot
                    else:
                        decoder = helius_rpc.largest_accounts_events
                endpoint = helius_rpc.URL
            else:
                config = CollectionConfig.load(args.config)
                lookups = read_lookups(args.tokens)
            if args.dry_run:
                for lookup in lookups:
                    if isinstance(lookup, (solana_rpc.SolanaRpcLookup, helius_rpc.HeliusRpcLookup)):
                        print(f"{lookup.method} {lookup.url} {lookup.body.decode('utf-8')}")
                    else:
                        print(f"GET {lookup.url}")
            else:
                from solana_quant.collect.http_transport import HttpTransport

                collect(
                    config, lookups, out, source=args.source, decoder=decoder, sequence=sequence,
                    transport=HttpTransport(
                        config.allowed_hosts, user_agent=config.user_agent, **transport_options,
                    ),
                    clock=SystemClock(), duration=args.duration, endpoint=endpoint, skipped_count=skipped_count,
                    once=args.source == pump_bundle.SOURCE,
                )
        except (ValueError, OSError, OverflowError, RuntimeError) as error:
            collection.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
