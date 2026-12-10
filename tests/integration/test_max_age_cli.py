import json
from pathlib import Path

import pytest

from solana_quant.cli import main
from solana_quant.features import IRREVERSIBLE_FIELDS

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = ROOT / "configs/strategies"
COMMAND_ARGS = {
    "replay": ["--strategy", str(CONFIGS / "bramo-v1.toml")],
    "compare": ["--strategy", str(CONFIGS / "bramo-v1.toml")],
    "evaluate-decisions": ["--strategies", str(CONFIGS)],
}


def _args(command, out):
    return [
        command, "--fixture", str(ROOT / "tests/fixtures/replay/screening.jsonl"),
        "--exits", str(CONFIGS / "bramo-v1-exits.toml"), "--out", str(out),
        *COMMAND_ARGS[command],
    ]


def _ages(command, out):
    if command == "compare":
        row = json.loads((out / "comparison.json").read_text())["rows"][0]
        out = out / row["artifacts"]
    if command == "evaluate-decisions":
        return json.loads((out / "report.json").read_text())["max_age_seconds"]
    return json.loads((out / "manifest.json").read_text())["parameters"]["max_age_seconds"]


@pytest.mark.parametrize("command", COMMAND_ARGS)
def test_effective_max_age_config(command, tmp_path):
    default, configured = tmp_path / "default", tmp_path / "configured"
    assert main(_args(command, default)) == 0
    defaults = _ages(command, default)
    assert IRREVERSIBLE_FIELDS <= defaults.keys()
    assert defaults == {field: None if field in IRREVERSIBLE_FIELDS else 60 for field in defaults}

    path = tmp_path / "freshness.toml"
    path.write_text("[max_age_seconds]\nliquidity_usd = 300\ntop10_pct = 900\n")
    extra = ["--max-age-seconds", "45"] if command == "replay" else []
    assert main([*_args(command, configured), "--max-age-config", str(path), *extra]) == 0
    if extra:
        defaults = {field: 45 if age == 60 else age for field, age in defaults.items()}
    assert _ages(command, configured) == {**defaults, "liquidity_usd": 300, "top10_pct": 900}
    if command == "compare":
        baseline = json.loads((configured / "run-002/manifest.json").read_text())
        ages = baseline["parameters"]["max_age_seconds"]
        assert ages["liquidity_usd"] == 300
        assert "top10_pct" not in ages


@pytest.mark.parametrize("command", COMMAND_ARGS)
def test_invalid_max_age_config_fails_before_writing(command, tmp_path, capsys):
    path = tmp_path / "freshness.toml"
    path.write_text("[max_age_seconds]\nliquidity_usd = true\n")
    out = tmp_path / "out"
    with pytest.raises(SystemExit, match="2"):
        main([*_args(command, out), "--max-age-config", str(path)])
    assert "argument --max-age-config:" in capsys.readouterr().err
    assert not out.exists()
