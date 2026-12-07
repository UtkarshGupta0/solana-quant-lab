import json
from decimal import Decimal
from pathlib import Path

from solana_quant.cli import main

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = ROOT / "configs/strategies"


def _compare(out, *options):
    assert main([
        "compare", "--fixture", str(ROOT / "tests/fixtures/replay/screening.jsonl"),
        "--exits", str(CONFIGS / "bramo-v1-exits.toml"), "--out", str(out),
        "--strategy", str(CONFIGS / "bramo-v1.toml"),
        *options,
    ]) == 0
    return json.loads((out / "comparison.json").read_text())["rows"]


def _screening_passed(out, row, mint):
    decisions = (out / row["artifacts"] / "decisions.jsonl").read_text().splitlines()
    return [
        record["passed"] for record in map(json.loads, decisions)
        if record["type"] == "screening" and record["mint"] == mint
    ]


def test_comparison_is_deterministic_and_includes_cash(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    options = ("--strategy", str(CONFIGS / "bramo-v1-creator25.toml"))
    rows = _compare(first, *options)
    _compare(second, *options)
    for name in ("comparison.json", "comparison.md"):
        assert (first / name).read_bytes() == (second / name).read_bytes()
    assert str(ROOT) not in (first / "comparison.json").read_text()
    assert [row["kind"] for row in rows] == ["strategy", "strategy", "cash_baseline"]
    strategy_run = first / rows[0]["artifacts"]
    ages = json.loads((strategy_run / "manifest.json").read_text())["parameters"]["max_age_seconds"]
    assert ages["mint_authority_revoked"] is None
    assert ages["freeze_authority_revoked"] is None
    assert ages["liquidity_usd"] == 60
    baseline = rows[-1]
    assert baseline["ending_cash"] == "1000.00000000"
    assert baseline["realized_pnl"] == "0.00000000"
    assert baseline["metrics"]["fill_count"] == 0
    assert (first / baseline["artifacts"] / "decisions.jsonl").read_bytes() == b""
    assert (first / "comparison.md").read_text().splitlines()[0] == (
        "Paper replay of a recorded fixture; results are not evidence of a live edge."
    )


def test_ablation_can_turn_screening_failure_into_pass(tmp_path):
    rows = _compare(
        tmp_path, "--ablate", "mint_authority_revoked", "--ablate", "freeze_authority_revoked",
    )
    base, mint_ablation, freeze_ablation, _ = rows
    assert mint_ablation["kind"] == freeze_ablation["kind"] == "ablation"
    assert mint_ablation["removed_gate"] == "mint_authority_revoked"
    assert freeze_ablation["removed_gate"] == "freeze_authority_revoked"
    assert _screening_passed(tmp_path, base, "synthetic-rejected") == [False]
    assert _screening_passed(tmp_path, mint_ablation, "synthetic-rejected") == [True]
    assert _screening_passed(tmp_path, freeze_ablation, "synthetic-rejected") == [False]


def test_fee_and_latency_sweep(tmp_path):
    rows = _compare(tmp_path, "--fee-pct", "0", "0.01", "--latency-s", "0", "1")
    for kind in ("strategy", "cash_baseline"):
        assert {(row["fee_pct"], row["latency_s"]) for row in rows if row["kind"] == kind} == {
            ("0", 0), ("0", 1), ("0.01", 0), ("0.01", 1),
        }
    assert len(rows) == 8
    for latency in (0, 1):
        low, high = [row for row in rows if row["kind"] == "strategy" and row["latency_s"] == latency]
        assert low["metrics"]["trade_count"] == high["metrics"]["trade_count"] == 1
        assert Decimal(high["realized_pnl"]) < Decimal(low["realized_pnl"])


def test_verify_compare_checks_child_summary_and_manifest(tmp_path, capsys):
    _compare(tmp_path)
    assert main(["verify-run", "--compare", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "ok", "violations": []}
    path = tmp_path / "comparison.json"
    report = json.loads(path.read_text())
    report["rows"][0]["fee_pct"] = "0.99"
    report["rows"][0]["metrics"]["trade_count"] = 123
    path.write_text(json.dumps(report))
    assert main(["verify-run", "--compare", str(tmp_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "violations"
    assert any("row 1 fee_pct" in error for error in result["violations"])
    assert any("row 1 metrics" in error for error in result["violations"])


def test_automatic_compare_verification_after_writing(monkeypatch, tmp_path, capsys):
    from solana_quant.evaluation.compare import run_comparison

    def corrupt(*args, **kwargs):
        run_comparison(*args, **kwargs)
        path = tmp_path / "comparison.json"
        report = json.loads(path.read_text())
        report["rows"][0]["ending_cash"] = "999999.00000000"
        path.write_text(json.dumps(report))

    monkeypatch.setattr("solana_quant.cli.run_comparison", corrupt)
    assert main([
        "compare", "--fixture", str(ROOT / "tests/fixtures/replay/screening.jsonl"),
        "--exits", str(CONFIGS / "bramo-v1-exits.toml"), "--out", str(tmp_path),
        "--strategy", str(CONFIGS / "bramo-v1.toml"),
    ]) == 1
    assert (tmp_path / "comparison.md").is_file()
    assert json.loads(capsys.readouterr().out)["status"] == "violations"
