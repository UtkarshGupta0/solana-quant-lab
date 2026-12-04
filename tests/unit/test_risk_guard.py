from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from solana_quant.watcher import DailyRiskGuard, load_config

CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs/strategies/bramo-v1-exits.toml"


def test_daily_loss_limit_latches_until_utc_midnight():
    guard = DailyRiskGuard(load_config(CONFIG_PATH))
    rollover = datetime(2026, 12, 5, tzinfo=UTC).astimezone(timezone(timedelta(hours=5, minutes=30)))
    before = rollover - timedelta(microseconds=1)
    guard.record_realized_pnl(before, -20)
    guard.record_realized_pnl(before, Decimal("-29.99"))
    assert guard.allows_entry(before, 0)
    guard.record_realized_pnl(before, Decimal("-0.01"))
    assert not guard.allows_entry(before, 0)
    assert guard.allows_exit()
    guard.record_realized_pnl(before, 100)
    assert not guard.allows_entry(before, 0)
    assert guard.allows_entry(rollover, 0)
    guard.record_realized_pnl(rollover, -1)
    assert guard.allows_entry(rollover, 0)


def test_open_position_limit_blocks_entries_only():
    guard = DailyRiskGuard(load_config(CONFIG_PATH))
    t = datetime(2026, 12, 4, tzinfo=UTC)
    assert guard.allows_entry(t, 3)
    assert not guard.allows_entry(t, 4)
    assert not guard.allows_entry(t, 5)
    assert guard.allows_exit()
