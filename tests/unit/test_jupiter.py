import base64
import hashlib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from test_collect import FakeClock, FakeTransport, records

from solana_quant.cli import main
from solana_quant.collect.http_transport import HttpTransport
from solana_quant.collect.jupiter import JupiterConfig, JupiterLookup

CONFIG = Path(__file__).resolve().parents[2] / "configs/data/jupiter.toml"
INPUT = "1" * 32
OUTPUT = "2" * 44
TARGET = JupiterLookup(INPUT, OUTPUT, 100)
OTHER = JupiterLookup(INPUT, OUTPUT, 200)
QUOTE = b'{"inAmount":"100","outAmount":"90","feeBps":3,"router":"synthetic"}'


@pytest.fixture
def cli_args(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("tokens.txt").write_text(f"# comment\n\n{INPUT} {OUTPUT} 100 # quote\n{INPUT} {OUTPUT} 0100\n")
    return [
        "collect", "--source", "jupiter", "--config", str(CONFIG),
        "--tokens", "tokens.txt", "--out", "data/internal/quotes",
    ]


@pytest.fixture
def forbid_transport(monkeypatch):
    def unexpected_transport(*args, **kwargs):
        pytest.fail("unexpected HTTP transport construction")

    monkeypatch.setattr("solana_quant.collect.http_transport.HttpTransport", unexpected_transport)


def test_jupiter_dry_run_deduplicates_in_file_order(cli_args, forbid_transport, capsys):
    with Path("tokens.txt").open("a") as tokens:
        tokens.write(f"{INPUT} {OUTPUT} 200\n{INPUT} {OUTPUT} 100\n")
    assert main([*cli_args, "--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines() == [f"GET {TARGET.url}", f"GET {OTHER.url}"]
    assert not Path("data/internal").exists()


@pytest.mark.parametrize(("line", "message"), [
    (f"{'0' * 32} {OUTPUT} 100", "invalid Jupiter mint"),
    (f"{INPUT} {'2' * 31} 100", "invalid Jupiter mint"),
    (f"{INPUT} {'2' * 45} 100", "invalid Jupiter mint"),
    (f"{INPUT} {OUTPUT} 0", "positive integer"),
    (f"{INPUT} {OUTPUT} -1", "positive integer"),
    (f"{INPUT} {OUTPUT} 1.5", "positive integer"),
    (f"{INPUT} {OUTPUT}", "expected INPUT_MINT OUTPUT_MINT AMOUNT"),
])
def test_jupiter_invalid_targets_fail_before_transport(cli_args, forbid_transport, capsys, line, message):
    with Path("tokens.txt").open("a") as tokens:
        tokens.write(f"{line}\n")
    with pytest.raises(SystemExit) as error:
        main(cli_args)
    assert error.value.code == 2
    assert message in capsys.readouterr().err


def test_jupiter_get_has_only_quote_parameters_and_user_agent():
    def open_request(request, *, timeout):
        url = urlsplit(request.full_url)
        assert url._replace(query="").geturl() == "https://api.jup.ag/swap/v2/order"
        assert parse_qs(url.query) == {"inputMint": [INPUT], "outputMint": [OUTPUT], "amount": ["100"]}
        assert request.get_method() == "GET"
        assert {name.lower() for name, _ in request.header_items()} == {"user-agent"}

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def read(self):
                return QUOTE

        return Response()

    assert HttpTransport(JupiterConfig.load(CONFIG).allowed_hosts, open_request).request(
        "GET", TARGET.url, timeout=1,
    ) == (200, QUOTE)


def test_source_config_rejects_extra_host():
    with pytest.raises(ValueError, match="allowed_hosts"):
        JupiterConfig(allowed_hosts=("api.jup.ag", "example.test"))


def test_source_config_accepts_mixed_case_public_host():
    config = JupiterConfig(allowed_hosts=(" API.Jup.AG ",))
    assert config.allowed_hosts == ("API.Jup.AG",)


def test_jupiter_config_ceiling(cli_args, forbid_transport, capsys):
    config = JupiterConfig.load(CONFIG)
    assert config.allowed_hosts == ("api.jup.ag",)
    assert config.max_requests_per_minute == 30
    Path("over-limit.toml").write_text(CONFIG.read_text().replace(
        "max_requests_per_minute = 30", "max_requests_per_minute = 31",
    ))
    cli_args[cli_args.index("--config") + 1] = "over-limit.toml"
    with pytest.raises(SystemExit) as error:
        main(cli_args)
    assert error.value.code == 2
    assert "must be at most 30" in capsys.readouterr().err
    with pytest.raises(ValueError, match="allowed_hosts"):
        JupiterConfig(allowed_hosts=("example.test",))


@pytest.mark.parametrize("out", ["outside", "data/internal/../outside", "data/internal/escape", "data/internal"])
def test_jupiter_rejects_output_escape(cli_args, forbid_transport, capsys, out):
    Path("outside").mkdir()
    internal = Path("data/internal")
    internal.parent.mkdir()
    if out == str(internal):
        internal.symlink_to(Path("outside").resolve(), target_is_directory=True)
    else:
        internal.mkdir()
        (internal / "escape").symlink_to(Path("outside").resolve(), target_is_directory=True)
    with pytest.raises(SystemExit) as error:
        main([*cli_args[:-1], out])
    assert error.value.code == 2
    assert "Jupiter --out must resolve inside data/internal" in capsys.readouterr().err
    assert not list(Path("outside").iterdir())


def test_jupiter_rejects_symlinked_output_file(cli_args, forbid_transport):
    out = Path(cli_args[-1])
    out.mkdir(parents=True)
    (out / "raw.jsonl").symlink_to(Path("outside.jsonl").resolve())
    with pytest.raises(SystemExit) as error:
        main(cli_args)
    assert error.value.code == 2
    assert not Path("outside.jsonl").exists()


def run_jupiter(cli_args, monkeypatch, responses):
    clock = FakeClock()
    transport = FakeTransport(clock, responses)
    monkeypatch.setattr("solana_quant.cli.SystemClock", lambda: clock)

    def make_transport(allowed_hosts, *, user_agent):
        assert allowed_hosts == ("api.jup.ag",)
        return transport

    monkeypatch.setattr("solana_quant.collect.http_transport.HttpTransport", make_transport)
    assert main(cli_args) == 0
    return transport, Path(cli_args[-1])


@pytest.mark.parametrize("body", [
    b'{"errorCode":1,"inAmount":"100","outAmount":"90"}',
    b'{"errorMessage":"no route","inAmount":"100","outAmount":"90"}',
    b'{"inAmount":"100"}',
    b'{"inAmount":100,"outAmount":"90"}',
    b'{"inAmount":"100","outAmount":"9.0"}',
    b'{"inAmount":"100","outAmount":"90","ignored":NaN}',
    b"[]",
    b"{",
])
def test_jupiter_invalid_success_body_only_emits_error(cli_args, monkeypatch, body):
    args = [*cli_args[:1], "--duration", "1", *cli_args[1:]]
    _, out = run_jupiter(args, monkeypatch, [(200, body)])
    event, = records(out / "events.jsonl")
    assert (event["source"], event["kind"], event["mint"], event["pool"]) == (
        "jupiter", "collection_error", OUTPUT, None,
    )
    assert "invalid jupiter response" in event["payload"]["error"]


def test_jupiter_shared_collection_loop(cli_args, monkeypatch):
    with Path("tokens.txt").open("a") as tokens:
        tokens.write(f"{INPUT} {OUTPUT} 200\n")
    responses = [(429, b"limited"), (200, QUOTE), (403, b"forbidden"), (403, b""), (403, b"")]
    transport, out = run_jupiter(cli_args, monkeypatch, responses)
    assert transport.calls == [
        ("GET", TARGET.url, 0, 300), ("GET", TARGET.url, 30, 270),
        ("GET", OTHER.url, 32, 268), ("GET", TARGET.url, 60, 240), ("GET", OTHER.url, 62, 238),
    ]
    receipt, = records(out / "runs.jsonl")
    assert receipt["stop_reason"] == "forbidden"
    assert [receipt[key] for key in ("requests", "responses", "retries", "snapshots", "errors")] == [5, 5, 1, 1, 4]
    for row, (status, body), call in zip(records(out / "raw.jsonl"), responses, transport.calls, strict=True):
        assert (row["run_id"], row["status"], row["url"]) == (receipt["run_id"], status, call[1])
        assert base64.b64decode(row["body_base64"]) == body
        assert row["sha256"] == hashlib.sha256(body).hexdigest()
    events = records(out / "events.jsonl")
    assert [row["kind"] for row in events] == ["collection_error", "quote"] + ["collection_error"] * 3
    quote = events[1]
    assert (quote["source"], quote["mint"], quote["pool"]) == ("jupiter", OUTPUT, None)
    assert quote["event_time"] == quote["known_time"] == "2026-12-04T00:00:30.000000+00:00"
    assert quote["payload"] == {
        "input_mint": INPUT, "output_mint": OUTPUT, "in_amount": "100", "out_amount": "90",
        "fee_bps": 3, "router": "synthetic", "internal_only": True,
    }
