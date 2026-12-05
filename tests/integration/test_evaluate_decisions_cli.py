import json
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from solana_quant.cli import main
from solana_quant.data import Event

STRATEGIES = Path(__file__).resolve().parents[2] / "configs" / "strategies"


def write_fixture(path, test_price=2):
    base = datetime(2026, 1, 1, tzinfo=UTC)
    records = []
    for i in range(5):
        mint = f"mint-{i}"
        for offset in range(2):
            t = base + timedelta(minutes=10 * i + offset)
            source = "helius_holders" if offset == 0 else "dexscreener"
            price = 1 if not offset else (test_price if i >= 3 else 2)
            fields = {
                "price_usd": price, "liquidity_usd": 20000, "reserve_quote": 10000 * price,
                "reserve_token": 10000, "token_age_min": 12, "creator_sells_since_entry": offset,
            }
            if not offset and i >= 3:
                fields["vol_5m"] = test_price * 1000
            records.append(Event(source, "snapshot", mint, t, t, fields, 1))
    path.write_text("".join(event.to_canonical_json() + "\n" for event in reversed(records)), encoding="utf-8")


def test_offline_cli_archive_and_train_only_fit(tmp_path, monkeypatch):
    def network_call(*args, **kwargs):
        pytest.fail("offline evaluation attempted a network call")

    monkeypatch.setattr(socket, "socket", network_call)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("HELIUS_API_KEY", raising=False)
    fixture = tmp_path / "fixture.jsonl"
    write_fixture(fixture)
    args = [
        "evaluate-decisions", "--fixture", str(fixture), "--strategies", str(STRATEGIES),
        "--exits", str(STRATEGIES / "bramo-v1-exits.toml"), "--out",
    ]
    first, second = tmp_path / "first", tmp_path / "second"
    assert main([*args, str(first)]) == 0
    assert main([*args, str(second)]) == 0
    artifacts = {"requests.jsonl", "labels.jsonl", "decisions.jsonl", "report.json"}
    assert {file.name for file in first.iterdir()} == artifacts
    for name in artifacts:
        assert (first / name).read_bytes() == (second / name).read_bytes()
    with pytest.raises(SystemExit, match="2"):
        main([*args, str(first)])
    rows = [json.loads(line) for line in (first / "labels.jsonl").read_text().splitlines()]
    assert [row["split"] for row in rows] == ["train"] * 3 + ["test"] * 2
    assert all(row["label"] == 1 for row in rows)
    report = json.loads((first / "report.json").read_bytes())
    assert len(report["backends"]) == 6
    assert report["backends"]["logistic"]["eligible"] == 2
    assert report["backends"]["bramo-v1-nowallets"]["policy_comparison"]["mean_difference"] == 0

    write_fixture(fixture, test_price=.5)
    changed = tmp_path / "changed"
    assert main([*args, str(changed)]) == 0
    assert (first / "labels.jsonl").read_bytes() != (changed / "labels.jsonl").read_bytes()
    assert json.loads((changed / "report.json").read_bytes())["logistic"] == report["logistic"]
