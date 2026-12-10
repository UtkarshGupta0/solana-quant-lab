from datetime import timedelta
from pathlib import Path

import pytest

from solana_quant.evaluation.freshness import load_max_age_config

CONFIG = Path(__file__).resolve().parents[2] / "configs/freshness/cadence-v1.toml"


def test_cadence_config():
    assert load_max_age_config(CONFIG) == {
        **dict.fromkeys((
            "liquidity_usd", "vol_5m", "vol_1h", "buys_5m", "sells_5m", "price_change_1h_pct",
            "price_usd", "reserve_quote", "reserve_token", "token_age_min",
        ), timedelta(seconds=300)),
        **dict.fromkeys((
            "creator_pct", "top10_pct", "insider_bundle_pct", "listed_wallet_sells_60m",
            "lp_locked_or_burned_pct", "qualifying_wallets_holding",
            "top10_single_holder_sale_pct_of_supply", "creator_sells_since_entry",
        ), timedelta(seconds=900)),
    }


@pytest.mark.parametrize(("toml", "message"), [
    ('[max_age_seconds]\nunknown = 30', "unknown max_age_seconds field"),
    ('[max_age_seconds]\nvol_5m = -1', "nonnegative integer"),
    ('[max_age_seconds]\nvol_5m = 30.0', "nonnegative integer"),
    ('[max_age_seconds]\nvol_5m = true', "nonnegative integer"),
    ('[max_age_seconds]\nvol_5m = "30"', "nonnegative integer"),
    ('max_age_seconds = []', "must be a TOML table"),
    ('', "must be a TOML table"),
    ('[max_age_seconds]\nmint_authority_revoked = 30', "is irreversible"),
    ('[max_age_seconds]\nfreeze_authority_revoked = 30', "is irreversible"),
    ('[max_age_seconds]\nvol_5m = 9223372036854775807', "exceeds the supported duration"),
])
def test_invalid_max_age_config(tmp_path, toml, message):
    path = tmp_path / "freshness.toml"
    path.write_text(toml, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_max_age_config(path)
