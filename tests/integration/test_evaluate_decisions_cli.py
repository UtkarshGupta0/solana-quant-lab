import json
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from solana_quant.cli import main
from solana_quant.data import Event
from solana_quant.decision.bridge import ENTRY_FEATURES
from solana_quant.evaluation.replay_runner import WATCH_AND_EXECUTION_FIELDS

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
    ages = report["max_age_seconds"]
    assert ages.keys() == ENTRY_FEATURES | WATCH_AND_EXECUTION_FIELDS
    assert {field for field, age in ages.items() if age is None} == {
        "mint_authority_revoked", "freeze_authority_revoked",
    }
    assert {age for age in ages.values() if age is not None} == {60}
    assert len(report["backends"]) == 6
    assert report["backends"]["logistic"]["eligible"] == 2
    assert report["backends"]["bramo-v1-nowallets"]["policy_comparison"]["mean_difference"] == 0

    write_fixture(fixture, test_price=.5)
    changed = tmp_path / "changed"
    assert main([*args, str(changed)]) == 0
    assert (first / "labels.jsonl").read_bytes() != (changed / "labels.jsonl").read_bytes()
    assert json.loads((changed / "report.json").read_bytes())["logistic"] == report["logistic"]


def test_jev_live_and_offline_evaluations(tmp_path, monkeypatch, capsys):
    import os

    from solana_quant.decision.jev import HttpResponse, JevBackend

    fixture = tmp_path / "fixture.jsonl"
    write_fixture(fixture)
    # Supply hard-gate observations while leaving advisory data missing.
    records = [json.loads(line) for line in fixture.read_text().splitlines()]
    for record in records:
        record["payload"].update(mint_authority_revoked=True, freeze_authority_revoked=True)
    fixture.write_text("".join(json.dumps(record) + "\n" for record in records))

    args = [
        "evaluate-decisions", "--fixture", str(fixture), "--strategies", str(STRATEGIES),
        "--exits", str(STRATEGIES / "bramo-v1-exits.toml"), "--out",
    ]
    key = "credential-sentinel-evaluation"
    monkeypatch.setenv("TYPESAFE_API_KEY", key)
    env_getitem = type(os.environ).__getitem__
    attempts = []

    def guard_key(self, name):
        if name == "TYPESAFE_API_KEY":
            pytest.fail("offline evaluation read the Jev key")
        return env_getitem(self, name)

    def transport(url, body, headers, timeout):
        assert headers["Authorization"] == f"Bearer {key}"
        attempts.append(json.loads(body))
        return HttpResponse(200, json.dumps({
            "answers": {"entry": {"choice": "skip", "probabilities": {"skip": 1, "enter": 0}}},
            "usage": {"input_tokens": 2},
            "untrusted_text": key,
        }).encode())

    def no_socket(*args, **kwargs):
        pytest.fail("test attempted a network call")

    monkeypatch.setattr(socket, "socket", no_socket)
    monkeypatch.setattr("solana_quant.evaluation.decisions.JevBackend",
                        lambda **kwargs: JevBackend(transport, **kwargs))
    live, offline, default = (tmp_path / name for name in ("live", "offline", "default"))
    assert main([*args, str(live), "--enable-jev", "--jev-max-calls", "1"]) == 0
    assert len(attempts) == 1

    monkeypatch.setattr(type(os.environ), "__getitem__", guard_key)
    archive = live / "jev-attempts.jsonl"
    assert main([*args, str(offline), "--jev-archive", str(archive)]) == 0
    assert main([*args, str(default)]) == 0
    assert {path.name for path in offline.iterdir()} == {path.name for path in default.iterdir()}
    for path in offline.iterdir():
        assert path.read_bytes() == (live / path.name).read_bytes()
    for path in live.iterdir():
        assert key not in path.read_text()
    report = json.loads((live / "report.json").read_bytes())["backends"]
    assert report["jev"]["input_tokens"] == 2
    assert report["router"]["escalations"] == 2
    assert report["router"]["unnecessary_escalations"] == 2
    assert not {"jev", "router"} & json.loads((default / "report.json").read_bytes())["backends"].keys()

    for flags in (
        ["--enable-jev"], ["--jev-max-calls", "1"],
        ["--enable-jev", "--jev-max-calls", "-1"],
        ["--enable-jev", "--jev-archive", str(archive)],
        ["--jev-max-calls", "1", "--jev-archive", str(archive)],
    ):
        with pytest.raises(SystemExit, match="2") as error:
            main([*args, str(tmp_path / "invalid"), *flags])
        assert key not in str(error.value)
    captured = capsys.readouterr()
    assert key not in captured.out
    assert key not in captured.err
