import importlib.util
import json
from datetime import datetime, timedelta
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "derive_wallets", Path(__file__).resolve().parents[2] / "scripts/derive_qualifying_wallets.py")
derive_wallets = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(derive_wallets)

T0 = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
SYSTEM = derive_wallets.SYSTEM_PROGRAM


def _at(minutes):
    return (T0 + timedelta(minutes=minutes)).isoformat()


def _write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def _holders(mint, owners, minutes=0, creator="DEV"):
    accounts = [{"owner": owner, "amount": "10", "exclusion": None, "owner_program": SYSTEM} for owner in owners]
    accounts += [{"owner": "POOL", "amount": "99", "exclusion": "pump_bonding_curve", "owner_program": SYSTEM},
                 {"owner": "PDA", "amount": "5", "exclusion": None, "owner_program": "OtherProgram"},
                 {"owner": creator, "amount": "5", "exclusion": None, "owner_program": SYSTEM}]
    return {"kind": "holder_snapshot", "mint": mint, "known_time": _at(minutes),
            "payload": {"creator": creator, "accounts": accounts}}


def _price(mint, minutes, price, pool="P", quote=derive_wallets.WSOL):
    return {"kind": "pair_snapshot", "mint": mint, "pool": pool, "known_time": _at(minutes),
            "payload": {"priceNative": str(price), "quoteToken": {"address": quote}}}


def test_rule_v1(tmp_path):
    run = tmp_path / "run"
    _write(run / "holders/events.jsonl", [
        _holders("WIN1", ["A", "B"]), _holders("WIN1", ["C"], minutes=5),  # later snapshot ignored
        _holders("WIN2", ["A", "B"]), _holders("LOSS", ["B"]), _holders("OPEN", ["A"]),
        _holders("WIN3", ["A"]),
    ])
    _write(run / "dex/events.jsonl", [
        _price("WIN1", 1, 1.0), _price("WIN1", 60, 1.5),               # +50% exactly: win
        _price("WIN2", 1, 2.0), _price("WIN2", 30, 3.2), _price("WIN2", 30, 9.0, quote="USDC"),
        _price("LOSS", 1, 1.0), _price("LOSS", 300, 1.4), _price("LOSS", 361, 0.5),  # resolvable loss
        _price("OPEN", 1, 1.0), _price("OPEN", 100, 1.1),               # not resolvable: ignored
        _price("WIN3", 1, 1.0), _price("WIN3", 400, 5.0),               # after 6 h: loss
        _price("WIN3", 2, 1.0, pool="THIN"),                            # less-observed pool ignored
    ])
    wallets, counts = derive_wallets.derive([run])
    assert counts["resolvable"] == 4 and counts["wins"] == 2
    # A: wins WIN1, WIN2; loss WIN3 -> 2/3 qualifies. B: WIN1, WIN2, LOSS -> 2/3 qualifies.
    # Creator, curve and non-system owners never count; C only appears in a later snapshot.
    assert {wallet["address"]: (wallet["wins"], wallet["resolvable"]) for wallet in wallets} == {
        "A": (2, 3), "B": (2, 3),
    }
