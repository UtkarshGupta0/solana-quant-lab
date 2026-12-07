"""Run the existing collectors in parallel rounds for a research pilot."""

import hashlib
import json
import signal
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, sleep

SOURCES = {
    "feed": "pump_feed",
    "dex": "dexscreener",
    "holders": "helius_holders",
    "bundle": "pump_bundle",
    "authority": "solana_rpc",
}


@dataclass(frozen=True)
class PilotConfig:
    total_duration_s: float
    round_s: float
    track_s: float
    helius_credit_budget: float
    collectors: dict[str, Path]
    sha256: str

    @classmethod
    def load(cls, path: Path) -> "PilotConfig":
        raw = path.read_bytes()
        settings = tomllib.loads(raw.decode("utf-8"))
        numbers = {}
        for key in ("total_duration_s", "round_s", "track_s", "helius_credit_budget"):
            value = settings.get(key)
            if type(value) not in (int, float) or not 0 < value <= sys.float_info.max:
                raise ValueError(f"{key} must be a positive finite number")
            numbers[key] = value
        collectors = {}
        for name in SOURCES:
            value = settings.get(name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must name an existing collector config file")
            collector = (path.parent / value).resolve()
            if not collector.is_file():
                raise ValueError(f"{name} must name an existing collector config file")
            collectors[name] = collector
        return cls(**numbers, collectors=collectors, sha256=hashlib.sha256(raw).hexdigest())


def _rows(path):
    try:
        stream = path.open(encoding="utf-8")
    except FileNotFoundError:
        return
    with stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def _tracked(out, started, track_s):
    cutoff = started.timestamp() - track_s
    return {
        row["mint"]
        for row in _rows(out / "feed" / "events.jsonl")
        if row["source"] == "pump_feed"
        and row["kind"] in ("launch", "migration")
        and datetime.fromisoformat(row["event_time"]).timestamp() >= cutoff
    }


def _helius_usage(out: Path) -> tuple[int, int]:
    requests = credits = 0
    for name, credit_weight in (("feed", 1), ("holders", 1), ("bundle", 10)):
        count = sum(row["requests"] for row in _rows(out / name / "runs.jsonl"))
        requests += count
        credits += count * credit_weight
    return requests, credits


def _append(path, receipt):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt) + "\n")


def _write_tokens(path, mints):
    path.write_text("".join(f"{mint}\n" for mint in sorted(mints)), encoding="utf-8")


def _terminate(children):
    for child in children.values():
        if child.poll() is None:
            child.terminate()
    for child in children.values():
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def _now():
    return datetime.now(UTC)


def run_pilot(
    config: PilotConfig, out: Path, *, now=_now, elapsed=monotonic, pause=sleep, spawn=subprocess.Popen,
) -> str:
    """Run a pilot in the main thread, returning the reason it stopped."""
    tokens_dir = out / "tokens"
    tokens_dir.mkdir(parents=True, exist_ok=True)
    receipts = out / "pilot.jsonl"
    deadline = elapsed() + config.total_duration_s
    interrupted = False

    def interrupt(_signum, _frame):
        nonlocal interrupted
        interrupted = True

    handlers = {sig: signal.signal(sig, interrupt) for sig in (signal.SIGINT, signal.SIGTERM)}
    estimate = 0
    failed = set()
    round_number = 0
    try:
        while not interrupted:
            if elapsed() >= deadline:
                reason = "duration"
                break
            _, credits_before = _helius_usage(out)
            if credits_before + estimate > config.helius_credit_budget:
                reason = "budget"
                break

            round_number += 1
            started = now()
            tracked = _tracked(out, started, config.track_s)
            tracked_file = tokens_dir / f"round-{round_number}.txt"
            _write_tokens(tracked_file, tracked)
            token_files = {"dex": tracked_file, "holders": tracked_file} if tracked else {}
            for name, kind in (("bundle", "bundle"), ("authority", "mint_authority")):
                observed = {
                    row["mint"]
                    for row in _rows(out / name / "events.jsonl")
                    if row["source"] == SOURCES[name] and row["kind"] == kind
                }
                pending = tracked - observed
                if pending:
                    path = tokens_dir / f"round-{round_number}-{name}.txt"
                    _write_tokens(path, pending)
                    token_files[name] = path

            children = {}
            try:
                for name, source in SOURCES.items():
                    if interrupted:
                        break
                    if name != "feed" and name not in token_files:
                        continue
                    argv = [
                        sys.executable, "-m", "solana_quant.cli", "collect", "--source", source,
                        "--config", str(config.collectors[name]), "--duration", str(config.round_s),
                        "--out", str(out / name),
                    ]
                    if name != "feed":
                        argv.extend(("--tokens", str(token_files[name])))
                    children[name] = spawn(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                while not interrupted and any(child.poll() is None for child in children.values()):
                    pause(0.1)
            finally:
                _terminate(children)

            codes = {name: child.returncode for name, child in children.items()}
            requests, credits = _helius_usage(out)
            estimate = max(estimate, credits - credits_before)
            _append(receipts, {
                "round": round_number, "started": started.isoformat(), "finished": now().isoformat(),
                "tracked_count": len(tracked), "exit_codes": codes, "helius_requests": requests,
                "helius_credits_estimate": credits,
            })
            if interrupted:
                break
            failures = {name for name, code in codes.items() if code != 0}
            if failures & failed:
                reason = "collector_failed"
                break
            failed = (failed - codes.keys()) | failures

        if interrupted:
            reason = "interrupted"
        _append(receipts, {"stop_reason": reason, "config_sha256": config.sha256})
        return reason
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
