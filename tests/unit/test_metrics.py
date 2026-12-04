from contextlib import closing
from decimal import Decimal

from solana_quant.evaluation.metrics import metrics
from solana_quant.evaluation.reporting import report_decimal
from solana_quant.simulator.ledger import Fill, Ledger


def _fill(fill_id, side, price, fee):
    return Fill(
        fill_id, "mint", side, Decimal(1), Decimal(price), Decimal(fee),
        "2026-01-01T00:00:00+00:00", "test", "test",
    )


def test_metrics_without_realized_trades(tmp_path):
    with closing(Ledger(tmp_path / "ledger.sqlite", 100)) as ledger:
        ledger.record_fill(_fill("buy", "buy", 10, 1))
        result = metrics(ledger, [
            {"entry": {"status": "PARTIAL"}},
            {"entry": {"status": "REJECTED"}},
            {"execution": {"status": "NO_FILL"}},
            {"entry": {"status": "BLOCKED"}},
            {"passed": False},
        ])
    assert result["trade_count"] == 0
    for key in ("hit_rate", "payoff_ratio", "expectancy", "profit_factor"):
        assert result[key] == {"value": None, "reason": "no_trades"}
    assert result["max_drawdown"] == result["fees_paid"] == Decimal(1)
    assert result["fill_count"] == result["reject_count"] == result["no_fill_count"] == 1


def test_metrics_without_losses(tmp_path):
    with closing(Ledger(tmp_path / "ledger.sqlite", 100)) as ledger:
        ledger.record_fill(_fill("buy", "buy", 10, 1))
        ledger.record_fill(_fill("sell", "sell", 20, 2))
        result = metrics(ledger, [])
    assert result["trade_count"] == result["hit_rate"] == 1
    assert result["expectancy"] == 7
    assert result["fees_paid"] == 3
    assert result["max_drawdown"] == 1
    for key in ("payoff_ratio", "profit_factor"):
        assert result[key] == {"value": None, "reason": "no_losses"}


def test_metrics_with_wins_and_losses(tmp_path):
    with closing(Ledger(tmp_path / "ledger.sqlite", 100)) as ledger:
        ledger.record_fill(_fill("buy-1", "buy", 10, 1))
        ledger.record_fill(_fill("sell-1", "sell", 20, 1))
        ledger.record_fill(_fill("buy-2", "buy", 10, 1))
        ledger.record_fill(_fill("sell-2", "sell", 8, 1))
        result = metrics(ledger, [])
    assert result["trade_count"] == 2
    assert result["hit_rate"] == Decimal("0.5")
    assert result["payoff_ratio"] == result["profit_factor"] == result["expectancy"] == 2
    assert result["max_drawdown"] == 4


def test_report_decimal_rounds_ties_to_even():
    assert report_decimal(Decimal("1.000000005")) == "1.00000000"
    assert report_decimal(Decimal("1.000000015")) == "1.00000002"
