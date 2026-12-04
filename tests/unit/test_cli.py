import pytest

from solana_quant.cli import main


def test_version_exits_cleanly():
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0


def test_no_args_returns_zero():
    assert main([]) == 0
