from datetime import datetime

import pytest

from solana_quant.data.wallets import load_wallets

ADDRESS = "A" * 32
ADDED = "2026-01-01T00:00:00Z"
REMOVED = "2026-01-01T01:00:00Z"


def _row(*, address=f'"{ADDRESS}"', source='"test"', added=ADDED, removed=None):
    fields = {"address": address, "source": source, "added": added, "removed": removed}
    entries = (f"{key} = {value}\n" for key, value in fields.items() if value is not None)
    return "[[wallets]]\n" + "".join(entries)


def test_activity_boundaries_and_readmission(tmp_path):
    path = tmp_path / "wallets.toml"
    path.write_text(_row(added=f'"{ADDED}"', removed=REMOVED) + _row(added="2026-01-01T02:00:00+00:00"))
    wallets = load_wallets(path)
    for time, active in [
        ("2025-12-31T23:59:59Z", set()),
        (ADDED, {ADDRESS}),
        ("2026-01-01T00:59:59Z", {ADDRESS}),
        (REMOVED, set()),
        ("2026-01-01T02:00:00Z", {ADDRESS}),
    ]:
        assert wallets.active_at(datetime.fromisoformat(time)) == active


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("[[wallets]", "Expected"),
        ("[wallets]", "array"),
        ("wallets = [1]", "expected a"),
        (_row(address=None), "address"),
        (_row(address="42"), "address"),
        (_row(address='"' + "A" * 31 + '"'), "address"),
        (_row(address='"' + "A" * 45 + '"'), "address"),
        (_row(address='"' + "A" * 31 + '0"'), "address"),
        (_row(source=None), "source"),
        (_row(source="42"), "source"),
        (_row(source='"  "'), "source"),
        (_row(added=None), "added"),
        (_row(added='"2026-01-01"'), "added"),
        (_row(added='"2026-02-31T00:00:00Z"'), "added"),
        (_row(added="2026-01-01T00:00:00"), "added"),
        (_row(added="2026-01-01T00:00:00+01:00"), "added"),
        (_row(removed="2026-01-01T02:00:00"), "removed"),
        (_row(removed="2026-01-01T02:00:00-01:00"), "removed"),
        (_row(removed=ADDED), "later than"),
        (_row(removed="2025-12-31T23:59:59Z"), "later than"),
        (_row() + _row(), "overlapping"),
        (_row(removed=REMOVED) + _row(added="2026-01-01T00:59:59Z"), "overlapping"),
    ],
)
def test_invalid_wallet_lists(tmp_path, content, message):
    path = tmp_path / "wallets.toml"
    path.write_text(content)
    with pytest.raises(ValueError, match=message):
        load_wallets(path)


def test_adjacent_intervals(tmp_path):
    path = tmp_path / "wallets.toml"
    path.write_text(_row(added=REMOVED) + _row(removed=REMOVED))
    assert load_wallets(path).active_at(datetime.fromisoformat(REMOVED)) == {ADDRESS}
