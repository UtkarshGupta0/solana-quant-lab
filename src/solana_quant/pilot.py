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


def _requests(out):
    return sum(
        row["requests"]
        for name in ("feed", "holders", "bundle")
        for row in _rows(out / name / "runs.jsonl")
    )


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
            before = _requests(out)
            if before + estimate > config.helius_credit_budget:
                reason = "budget"
                break

            round_number += 1
            started = now()
            tracked = _tracked(out, started, config.track_s)
            tracked_file = tokens_dir / f"round-{round_number}.txt"
            _write_tokens(tracked_file, tracked)
            bundled = {
                row["mint"]
                for row in _rows(out / "bundle" / "events.jsonl")
                if row["source"] == "pump_bundle" and row["kind"] == "bundle"
            }
            pending_bundle = tracked - bundled
            bundle_file = tokens_dir / f"round-{round_number}-bundle.txt"
            if pending_bundle:
                _write_tokens(bundle_file, pending_bundle)

            children = {}
            try:
                for name, source in SOURCES.items():
                    if interrupted:
                        break
                    if name in ("dex", "holders") and not tracked:
                        continue
                    if name == "bundle" and not pending_bundle:
                        continue
                    argv = [
                        sys.executable, "-m", "solana_quant.cli", "collect", "--source", source,
                        "--config", str(config.collectors[name]), "--duration", str(config.round_s),
                        "--out", str(out / name),
                    ]
                    if name != "feed":
                        argv.extend(("--tokens", str(bundle_file if name == "bundle" else tracked_file)))
                    children[name] = spawn(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                while not interrupted and any(child.poll() is None for child in children.values()):
                    pause(0.1)
            finally:
                _terminate(children)

            codes = {name: child.returncode for name, child in children.items()}
            after = _requests(out)
            estimate = max(estimate, after - before)
            _append(receipts, {
                "round": round_number, "started": started.isoformat(), "finished": now().isoformat(),
                "tracked_count": len(tracked), "exit_codes": codes, "helius_requests": after,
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
