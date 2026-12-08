import hashlib
import json
import signal
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from solana_quant import cli
from solana_quant.collect.collector import CollectionConfig
from solana_quant.collect.helius_rpc import HeliusRpcConfig
from solana_quant.collect.pump_bundle import PumpBundleConfig
from solana_quant.collect.pump_feed import PumpFeedConfig
from solana_quant.collect.solana_rpc import SolanaRpcConfig
from solana_quant.pilot import PilotConfig, run_pilot

CONFIG = Path("configs/pilot/graduates-2026-12.toml")
NOW = datetime(2026, 12, 5, tzinfo=UTC)


def append(path, **row):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row) + "\n")


def feed_event(out, mint, age, kind="launch", source="pump_feed"):
    append(out / "feed/events.jsonl", mint=mint, kind=kind, source=source,
           event_time=(NOW - timedelta(seconds=age)).isoformat())


def receipts(out):
    return [json.loads(line) for line in (out / "pilot.jsonl").read_text().splitlines()]


class Child:
    def __init__(self, code=0):
        self.returncode = code
        self.terminated = False
        self.waited = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -signal.SIGTERM

    def wait(self, timeout=None):
        assert self.returncode is not None
        self.waited = True
        return self.returncode


@pytest.fixture
def config():
    return PilotConfig.load(CONFIG)


def test_shipped_config(config):
    assert (config.total_duration_s, config.round_s, config.track_s, config.helius_credit_budget) == (
        7200, 300, 7200, 35000,
    )
    assert config.sha256 == hashlib.sha256(CONFIG.read_bytes()).hexdigest()
    feed = PumpFeedConfig.load(config.collectors["feed"])
    assert (feed.launch_sample_mod, feed.migration_sample_mod) == (100, 1)
    dex = CollectionConfig.load(config.collectors["dex"])
    holders = HeliusRpcConfig.load(config.collectors["holders"])
    authority = SolanaRpcConfig.load(config.collectors["authority"])
    assert authority.allowed_hosts == ("api.mainnet.solana.com",)
    for collector, limits in (
        (dex, (100, 600, 300, 60)), (holders, (360, 2500, 300, 240)),
        (authority, (60, 120, 300, 300)),
    ):
        assert (
            collector.max_requests_per_minute, collector.max_requests,
            collector.max_duration_s, collector.min_poll_interval_s,
        ) == limits
    PumpBundleConfig.load(config.collectors["bundle"])


def test_shipped_24h_config():
    config = PilotConfig.load(CONFIG.with_name("graduates-24h-2026-12.toml"))
    assert (config.total_duration_s, config.round_s, config.track_s, config.helius_credit_budget) == (
        86400, 300, 28800, 650000,
    )
    assert config.collectors == PilotConfig.load(CONFIG.with_name("graduates-8h-2026-12.toml")).collectors


@pytest.mark.parametrize("key,value", [
    ("track_s", "true"), ("total_duration_s", "0"), ("round_s", "inf"),
    ("helius_credit_budget", "-1"), ("feed", '"missing.toml"'), ("dex", None),
    ("authority", None), ("authority", '"missing.toml"'),
])
def test_invalid_config(config, tmp_path, key, value):
    settings = CONFIG.read_text()
    for path in config.collectors.values():
        settings = settings.replace(f"../data/{path.name}", str(path))
    lines = [line for line in settings.splitlines() if not line.startswith(f"{key} =")]
    if value is not None:
        lines.append(f"{key} = {value}")
    path = tmp_path / "config.toml"
    path.write_text("\n".join(lines))
    with pytest.raises(ValueError, match=key):
        PilotConfig.load(path)


def test_tracking_parallel_launch_and_environment(config, tmp_path, monkeypatch):
    sentinel = "key-sentinel-pilot-6f3995"
    monkeypatch.setenv("SOLANA_RPC_API_KEY", sentinel)
    for mint, age, kind in [
        ("Z", 0, "migration"), ("A", 20, "launch"), ("A", 0, "launch"),
        ("expired", 21, "migration"), ("wrong-kind", 0, "error"),
    ]:
        feed_event(tmp_path, mint, age, kind)
    feed_event(tmp_path, "wrong-source", 0, source="other")
    append(tmp_path / "bundle/events.jsonl", source="pump_bundle", kind="bundle", mint="A")
    append(tmp_path / "bundle/events.jsonl", source="pump_bundle", kind="error", mint="Z")
    authority_events = tmp_path / "authority/events.jsonl"
    append(authority_events, source="solana_rpc", kind="mint_authority", mint="Z")
    append(authority_events, source="solana_rpc", kind="error", mint="A")
    append(authority_events, source="other", kind="mint_authority", mint="A")
    calls = {}
    children = []
    seconds = 0

    def spawn(argv, **kwargs):
        assert all(sentinel not in arg for arg in argv)
        assert "env" not in kwargs
        assert argv[1:4] == ["-m", "solana_quant.cli", "collect"]
        assert float(argv[argv.index("--duration") + 1]) == config.round_s
        source = argv[argv.index("--source") + 1]
        if source == "solana_rpc":
            assert Path(argv[argv.index("--tokens") + 1]) == tmp_path / "tokens/round-1-authority.txt"
        calls[source] = (
            Path(argv[argv.index("--tokens") + 1]).read_text() if "--tokens" in argv else None
        )
        child = Child(None)
        children.append(child)
        return child

    def pause(_seconds):
        nonlocal seconds
        assert len(children) == 5
        for child in children:
            child.returncode = 0
        seconds = 1

    assert run_pilot(replace(config, track_s=20, total_duration_s=1), tmp_path,
                     now=lambda: NOW, elapsed=lambda: seconds, pause=pause, spawn=spawn) == "duration"
    assert calls == {"pump_feed": None, "dexscreener": "A\nZ\n", "helius_holders": "A\nZ\n",
                     "pump_bundle": "Z\n", "solana_rpc": "A\n"}
    assert all(child.waited for child in children)
    rows = receipts(tmp_path)
    assert rows[0] == {
        "round": 1, "started": NOW.isoformat(), "finished": NOW.isoformat(), "tracked_count": 2,
        "exit_codes": dict.fromkeys(("feed", "dex", "holders", "bundle", "authority"), 0),
        "helius_requests": 0, "helius_credits_estimate": 0,
    }
    assert rows[1] == {"stop_reason": "duration", "config_sha256": config.sha256}
    assert all(sentinel not in path.read_text() for path in tmp_path.rglob("*") if path.is_file())


def test_budget_uses_largest_delta_and_skips_empty_collectors(config, tmp_path):
    append(tmp_path / "holders/runs.jsonl", requests=2)
    append(tmp_path / "bundle/runs.jsonl", requests=1)
    append(tmp_path / "dex/runs.jsonl", requests=100)
    append(tmp_path / "authority/runs.jsonl", requests=120)
    counts = iter([4, 1])

    def spawn(argv, **kwargs):
        assert argv[argv.index("--source") + 1] == "pump_feed"
        assert "--tokens" not in argv
        append(tmp_path / "feed/runs.jsonl", requests=next(counts))
        return Child()

    assert run_pilot(replace(config, helius_credit_budget=20), tmp_path, spawn=spawn) == "budget"
    rows = receipts(tmp_path)
    assert [row["helius_requests"] for row in rows[:-1]] == [7, 8]
    assert [row["helius_credits_estimate"] for row in rows[:-1]] == [16, 17]
    assert (tmp_path / "tokens/round-1.txt").read_text() == ""


def test_bundle_round_delta_is_weighted_for_budget_projection(config, tmp_path):
    feed_event(tmp_path, "mint", 0)
    bundles = []

    def spawn(argv, **kwargs):
        if argv[argv.index("--source") + 1] == "pump_bundle":
            bundles.append(1)
            append(tmp_path / "bundle/runs.jsonl", requests=2)
        return Child()

    assert run_pilot(
        replace(config, helius_credit_budget=39), tmp_path, now=lambda: NOW, spawn=spawn,
    ) == "budget"
    assert len(bundles) == 1
    round_receipt, _ = receipts(tmp_path)
    assert round_receipt["helius_requests"] == 2
    assert round_receipt["helius_credits_estimate"] == 20


def test_failure_streak_is_per_collector_and_survives_skips(config, tmp_path):
    feed_path = tmp_path / "feed/events.jsonl"
    feed_event(tmp_path, "mint", 0)
    append(tmp_path / "bundle/events.jsonl", source="pump_bundle", kind="bundle", mint="mint")
    append(tmp_path / "authority/events.jsonl", source="solana_rpc", kind="mint_authority", mint="mint")
    feed_codes = iter([1, 0, 1])
    holders_codes = iter([1, 1])
    times = iter([NOW, NOW + timedelta(seconds=1), NOW + timedelta(seconds=2)])

    def spawn(argv, **kwargs):
        source = argv[argv.index("--source") + 1]
        if source == "pump_feed":
            code = next(feed_codes)
            if code == 0:
                feed_path.unlink()
                append(feed_path, mint="mint", source="pump_feed", kind="launch",
                       event_time=(NOW + timedelta(seconds=2)).isoformat())
            return Child(code)
        if source == "helius_holders":
            return Child(next(holders_codes))
        assert source == "dexscreener"
        return Child()

    starts_and_finishes = iter(time for time in times for _ in range(2))
    assert run_pilot(replace(config, track_s=0.5), tmp_path, now=lambda: next(starts_and_finishes),
                     spawn=spawn) == "collector_failed"
    assert [row["exit_codes"] for row in receipts(tmp_path)[:-1]] == [
        {"feed": 1, "dex": 0, "holders": 1}, {"feed": 0}, {"feed": 1, "dex": 0, "holders": 1},
    ]
    assert not list((tmp_path / "tokens").glob("*-authority.txt"))


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_interruption_terminates_and_reaps_children(config, tmp_path, sig):
    feed_event(tmp_path, "mint", 0)
    children = []
    previous = signal.getsignal(sig)

    def spawn(argv, **kwargs):
        child = Child(None)
        children.append(child)
        return child

    def pause(_seconds):
        signal.getsignal(sig)(sig, None)

    assert run_pilot(config, tmp_path, now=lambda: NOW, pause=pause, spawn=spawn) == "interrupted"
    assert signal.getsignal(sig) == previous
    assert len(children) == 5
    assert all(child.terminated and child.waited for child in children)
    assert receipts(tmp_path)[-1] == {"stop_reason": "interrupted", "config_sha256": config.sha256}


def test_cli_dispatch(monkeypatch, tmp_path):
    def run(config, out):
        assert config.sha256 == hashlib.sha256(CONFIG.read_bytes()).hexdigest()
        assert out == tmp_path
        return "budget"

    monkeypatch.setattr(cli, "run_pilot", run)
    assert cli.main(["pilot", "--config", str(CONFIG), "--out", str(tmp_path)]) == 0
