import ast
import subprocess
import sys
from pathlib import Path

from solana_quant.data import load_fixture
from solana_quant.data.provider import FixtureProvider, Provider

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_fixture_provider_uses_inclusive_known_time_window():
    path = FIXTURES / "events_shuffled.jsonl"
    records = load_fixture(path)
    start = min(event.known_time for event in records)
    end = max(event.known_time for event in records)

    provider: Provider = FixtureProvider("synthetic", path)
    assert isinstance(provider, Provider)
    assert provider.name == "synthetic"
    assert list(provider.events(start, end)) == records
    assert list(provider.events(start, start)) == [
        event for event in records if event.mint == "synthetic-mint-A"
    ]
    assert [event.mint for event in provider.events(end, end)] == ["synthetic-mint-B"]


def test_package_imports_no_network_modules(tmp_path):
    src = Path(__file__).resolve().parents[2] / "src"
    blocked = {"socket", "_socket", "http", "urllib"}
    for path in (src / "solana_quant").rglob("*.py"):
        if path == src / "solana_quant" / "collect" / "http_transport.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            if isinstance(node, ast.Import):
                assert all(alias.name.partition(".")[0] not in blocked for alias in node.names), path
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                assert node.module.partition(".")[0] not in blocked, path

    program = """
import importlib
import pathlib
import sys

# On Python 3.12 pathlib itself uses urllib.parse for path/URI handling.
baseline = {"urllib", "urllib.parse"} & sys.modules.keys()
blocked = set(sys.argv[2:])
sys.path.insert(0, sys.argv[1])
for module in (
    "solana_quant",
    "solana_quant.cli",
    "solana_quant.collect.dexscreener",
    "solana_quant.collect.collector",
    "solana_quant.data",
    "solana_quant.data.provider",
    "solana_quant.features",
):
    importlib.import_module(module)

loaded = sorted(name for name in sys.modules.keys() - baseline if name.partition(".")[0] in blocked)
assert not loaded, loaded
"""
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", program, str(src), *sorted(blocked)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
