"""UTC-day entry limits for realized P&L and open positions."""

from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction

from .config import ExitConfig
from .evaluation import _utc


class DailyRiskGuard:
    """Record each realized P&L delta once, with gains positive and losses negative.

    The day's cumulative net P&L determines when the loss halt triggers.
    Once triggered, it stays active for that UTC date.
    """

    def __init__(self, config: ExitConfig) -> None:
        self._loss_rule = config.rules["daily_loss"]
        self._open_rule = config.rules["max_open"]
        self._pnl: dict[date, Fraction] = {}
        self._halted: set[date] = set()

    def record_realized_pnl(self, t: datetime, pnl: Decimal | int) -> None:
        day = _utc(t).date()
        total = self._pnl.get(day, Fraction(0)) + Fraction(pnl)
        self._pnl[day] = total
        if self._loss_rule.matches(-total):
            self._halted.add(day)

    def allows_entry(self, t: datetime, open_positions: int) -> bool:
        return _utc(t).date() not in self._halted and not self._open_rule.matches(open_positions)

    def allows_exit(self) -> bool:
        return True
