"""Compare screening strategies, their gate ablations, and cash offline."""

import hashlib
import json
from collections.abc import Sequence
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from itertools import product
from pathlib import Path

from solana_quant import screening
from solana_quant.evaluation.metrics import metrics
from solana_quant.evaluation.replay_runner import (
    DEFAULT_CASH,
    DEFAULT_EXECUTION,
    DEFAULT_SLIPPAGE,
    run_replay,
)
from solana_quant.evaluation.reporting import report_decimal
from solana_quant.simulator.ledger import Ledger


def run_comparison(
    fixture: Path,
    strategies: list[Path],
    exits: Path,
    out: Path,
    *,
    ablate: Sequence[str] = (),
    fee_pcts: Sequence[Decimal] = (DEFAULT_EXECUTION.fee_pct,),
    latencies: Sequence[float] = (DEFAULT_EXECUTION.latency.total_seconds(),),
    starting_cash: Decimal = DEFAULT_CASH,
    max_slippage_pct: Decimal = DEFAULT_SLIPPAGE,
) -> None:
    """Run each variant at every fee/latency combination, with cash at each setting."""
    variants = []
    known_gates = set()
    for path in strategies:
        config = screening.load_config(path)
        gate_names = {gate.name for gate in config.gates}
        known_gates.update(gate_names)
        variants.append(("strategy", path.name, None, config))
        for name in ablate:
            if name in gate_names:
                version = hashlib.sha256(f"{config.rule_version}\0ablate\0{name}".encode()).hexdigest()
                ablated = screening.ScreeningConfig(
                    tuple(gate for gate in config.gates if gate.name != name), version,
                )
                variants.append(("ablation", path.name, name, ablated))
    if unknown := set(ablate) - known_gates:
        raise ValueError(f"unknown ablation gates: {', '.join(sorted(unknown))}")
    variants.append(("cash_baseline", "Cash baseline", None, None))

    rows = []
    table = [
        "Results are from synthetic fixtures and are not evidence of a live edge.",
        "",
        "| Strategy | Removed gate | Fee fraction | Latency (s) | Trades | Realized P&L | Max drawdown |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    report_paths = [out / "comparison.json", out / "comparison.md"]
    for path in report_paths:
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"comparison output already exists: {path}")

    for index, (fee, seconds, (kind, strategy, gate, config)) in enumerate(
        product(fee_pcts, latencies, variants), 1,
    ):
        execution = replace(DEFAULT_EXECUTION, fee_pct=fee, latency=timedelta(seconds=seconds))
        run_dir = out / f"run-{index:03d}"
        run_dir.mkdir(parents=True)
        run_replay(
            fixture, config, exits, run_dir, starting_cash=starting_cash, execution=execution,
            max_slippage_pct=max_slippage_pct,
        )
        with (
            closing(Ledger(run_dir / "ledger.sqlite")) as ledger,
            (run_dir / "decisions.jsonl").open(encoding="utf-8") as log,
        ):
            stats = metrics(ledger, (json.loads(line) for line in log))
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        row = {
            "kind": kind,
            "strategy": strategy,
            "strategy_sha256": config.rule_version if config is not None else None,
            "removed_gate": gate,
            "fee_pct": str(fee),
            "latency_s": execution.latency.total_seconds(),
            "artifacts": run_dir.name,
            "realized_pnl": summary["realized_pnl"],
            "ending_cash": summary["ending_cash"],
            "metrics": {
                key: report_decimal(value) if isinstance(value, Decimal) else value
                for key, value in stats.items()
            },
        }
        rows.append(row)
        cells = (
            strategy, gate or "", row["fee_pct"], row["latency_s"], stats["trade_count"],
            row["realized_pnl"], row["metrics"]["max_drawdown"],
        )
        table.append("| " + " | ".join(str(cell).replace("|", r"\|") for cell in cells) + " |")

    table.extend((
        "",
        "Trades count sell fills, including partial exits. Drawdown is in quote units and uses",
        "the latest fill price for each open position, with equity sampled after each fill.",
    ))
    for path, content in zip(report_paths, (
        json.dumps({"rows": rows}, sort_keys=True, indent=2, allow_nan=False), "\n".join(table),
    ), strict=True):
        with path.open("x", encoding="utf-8") as stream:
            stream.write(content + "\n")
