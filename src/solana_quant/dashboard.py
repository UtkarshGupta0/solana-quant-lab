"""Read-only state for the research dashboard (served by scripts/dashboard.py).

Reads pilot receipts, collector logs, comparison and evaluation artifacts, the orchestrator board and git
history; writes nothing. Event files are tailed incrementally, so a live pilot's large event logs are parsed
once. No network imports: the package keeps those in collect/http_transport.py.
"""

import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

from solana_quant.pilot import SOURCES, PilotConfig

ROOT = Path(__file__).resolve().parents[2]
_TRACKED_FILE = re.compile(r"round-\d+\.txt")
# Events are written with sorted keys, so kind and mint precede the (large) payload.
_KIND_MINT = re.compile(r'"kind":\s*"([a-z_]+)".*?"mint":\s*"([^"]+)"')


def _rows(path: Path) -> list[dict]:
    """Rows of a JSONL file; a partially written last line (live writer) is skipped."""
    rows = []
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue
    except FileNotFoundError:
        pass
    return rows


class _EventTail:
    """Incremental per-source mint sets and error counts for one events.jsonl."""

    def __init__(self, path: Path, name: str) -> None:
        self.path, self.name, self.offset = path, name, 0
        self.mints: dict[str, set[str]] = {}
        self.errors = 0

    def update(self) -> None:
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            return
        if size < self.offset:  # file replaced: start over
            self.__init__(self.path, self.name)
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            data = stream.read(size - self.offset)
        end = data.rfind(b"\n") + 1
        self.offset += end
        for raw in data[:end].splitlines():
            line = raw.decode("utf-8", "replace")
            if self.name == "bundle":
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                kind, mint = row.get("kind"), row.get("mint")
                if kind == "bundle" and (row.get("payload") or {}).get("complete"):
                    self.mints.setdefault("bundle_complete", set()).add(mint)
            else:
                match = _KIND_MINT.search(line, 0, 400)
                if not match:
                    continue
                kind, mint = match.groups()
            if kind == "collection_error":
                self.errors += 1
            else:
                self.mints.setdefault(kind, set()).add(mint)


def _fill_curve(ledger: Path) -> list[list]:
    """Cumulative realized P&L after each sell, average-cost basis (buy fees in cost, sell fees deducted)."""
    with sqlite3.connect(f"file:{ledger}?mode=ro", uri=True) as connection:
        fills = connection.execute(
            "SELECT mint, side, qty, price, fee, timestamp FROM fills ORDER BY timestamp, rowid"
        ).fetchall()
    held: dict[str, list[float]] = {}
    realized, curve = 0.0, []
    for mint, side, qty, price, fee, timestamp in fills:
        qty, price, fee = float(qty), float(price), float(fee)
        position = held.setdefault(mint, [0.0, 0.0])  # quantity, cost
        if side == "buy":
            position[0] += qty
            position[1] += qty * price + fee
        elif position[0] > 0:
            cost = position[1] * min(qty / position[0], 1.0)
            realized += qty * price - fee - cost
            position[0] -= qty
            position[1] -= cost
            curve.append([timestamp, round(realized, 6)])
    return curve


def _metric(metrics: dict, key: str):
    """A metric value; undefined metrics are stored as {"reason": ..., "value": None}."""
    value = metrics.get(key)
    return value.get("value") if isinstance(value, dict) else value


def _pilot_processes() -> dict[Path, Path]:
    """Map each running pilot's --out directory to its --config path (Linux /proc)."""
    found = {}
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
            cwd = Path(os.readlink(entry / "cwd"))
        except OSError:
            continue
        args = [part.decode(errors="replace") for part in argv if part]
        if "solana_quant.cli" not in args or "pilot" not in args:
            continue
        try:
            out = args[args.index("--out") + 1]
            config = args[args.index("--config") + 1]
        except (ValueError, IndexError):
            continue
        found[(cwd / out).resolve()] = (cwd / config).resolve()
    return found


class Dashboard:
    def __init__(self, runs: Path, repo: Path = ROOT, orchestrator: Path | None = None) -> None:
        self.runs, self.repo, self.orchestrator = runs.resolve(), repo, orchestrator
        self.tails: dict[tuple[str, str], _EventTail] = {}
        self.curves: dict[Path, tuple[float, list]] = {}
        self.slow: dict[str, tuple[float, object]] = {}
        self.lock = threading.Lock()

    def run_names(self) -> list[str]:
        runs = [path for path in self.runs.iterdir() if (path / "pilot.jsonl").is_file()] if self.runs.is_dir() else []
        return [path.name for path in sorted(runs, key=lambda path: (path / "pilot.jsonl").stat().st_mtime,
                                              reverse=True)]

    def state(self, name: str) -> dict:
        if name not in self.run_names():
            raise KeyError(name)
        run = self.runs / name
        with self.lock:
            return {
                "run": name, "generated": time.time(), "pilot": self._pilot(run),
                "collectors": self._collectors(run), "coverage": self._coverage(run),
                "comparison": self._comparison(run), "evaluation": self._evaluation(run),
                "orchestrator": self._cached("orchestrator", self._board),
                "git": self._cached("git", self._git),
            }

    def _pilot(self, run: Path) -> dict:
        receipts = _rows(run / "pilot.jsonl")
        rounds = [row for row in receipts if "round" in row]
        final = next((row for row in receipts if "stop_reason" in row), None)
        config_path = _pilot_processes().get(run.resolve())
        config = None
        if config_path is not None:
            config = PilotConfig.load(config_path)
        elif final is not None:
            for candidate in sorted((self.repo / "configs/pilot").glob("*.toml")):
                loaded = PilotConfig.load(candidate)
                if loaded.sha256 == final.get("config_sha256"):
                    config_path, config = candidate, loaded
                    break
        return {
            "running": config_path is not None and final is None,
            "stop_reason": final and final["stop_reason"],
            "config": config and {
                "name": config_path.name, "total_rounds": config.total_duration_s // config.round_s,
                "round_s": config.round_s, "track_s": config.track_s, "budget": config.helius_credit_budget,
            },
            "rounds": [{
                "round": row["round"], "started": row["started"], "finished": row.get("finished"),
                "tracked": row.get("tracked_count", 0),
                "credits": row.get("helius_credits_estimate", row.get("helius_requests", 0)),
                "requests": row.get("helius_requests", 0),
                "failed": sorted(name for name, code in row.get("exit_codes", {}).items() if code != 0),
            } for row in rounds],
        }

    def _collectors(self, run: Path) -> dict:
        return {name: [{
            "started": row.get("started_time"), "requests": row.get("requests", 0),
            "errors": row.get("errors", 0), "snapshots": row.get("snapshots", 0),
        } for row in _rows(run / name / "runs.jsonl")] for name in SOURCES}

    def _coverage(self, run: Path) -> dict:
        tracked: set[str] = set()
        tokens = run / "tokens"
        if tokens.is_dir():
            for path in tokens.iterdir():
                if _TRACKED_FILE.fullmatch(path.name):
                    tracked.update(line.strip() for line in path.read_text().splitlines() if line.strip())
        sets, errors = {}, {}
        for name in SOURCES:
            tail = self.tails.setdefault((run.name, name), _EventTail(run / name / "events.jsonl", name))
            tail.update()
            sets.update({f"{name}:{kind}": mints for kind, mints in tail.mints.items()})
            errors[name] = tail.errors
        wanted = {
            "authority": "authority:mint_authority", "bundle (complete)": "bundle:bundle_complete",
            "prices": "dex:pair_snapshot", "holders": "holders:holder_snapshot",
        }
        return {
            "tracked": len(tracked), "errors": errors,
            "sources": [{"name": label, "covered": len(tracked & sets.get(key, set()))}
                        for label, key in wanted.items()],
        }

    def _comparison(self, run: Path) -> dict | None:
        path = run / "compare/comparison.json"
        try:
            rows = json.loads(path.read_text())["rows"]
        except (FileNotFoundError, ValueError, KeyError):
            return None
        out = []
        for row in rows:
            metrics = row.get("metrics", {})
            ledger = run / "compare" / row.get("artifacts", "") / "ledger.sqlite"
            curve = []
            if metrics.get("fill_count") and ledger.is_file():
                mtime = ledger.stat().st_mtime
                cached = self.curves.get(ledger)
                if cached is None or cached[0] != mtime:
                    cached = self.curves[ledger] = (mtime, _fill_curve(ledger))
                curve = cached[1]
            out.append({
                "strategy": row.get("strategy"), "kind": row.get("kind"), "removed_gate": row.get("removed_gate"),
                "fee_pct": float(row.get("fee_pct", 0)), "latency_s": float(row.get("latency_s", 0)),
                "pnl": float(row.get("realized_pnl", 0)), "trades": metrics.get("trade_count", 0),
                "fills": metrics.get("fill_count", 0), "fees": float(metrics.get("fees_paid") or 0),
                "max_drawdown": float(metrics.get("max_drawdown") or 0),
                "hit_rate": _metric(metrics, "hit_rate"), "profit_factor": _metric(metrics, "profit_factor"), "curve": curve,
            })
        return {"rows": out}

    def _evaluation(self, run: Path) -> dict | None:
        try:
            report = json.loads((run / "eval/report.json").read_text())
        except (FileNotFoundError, ValueError):
            return None
        backends = []
        for name, values in report.get("backends", {}).items():
            policy = values.get("policy_comparison") or {}
            backends.append({
                "name": name, "enter": values.get("enter"), "eligible": values.get("eligible"),
                "balanced_accuracy": values.get("balanced_accuracy"), "brier": values.get("brier"),
                "negative_given_enter": (values.get("negative_given_enter") or {}).get("value"),
                "mean_difference": policy.get("mean_difference"), "interval": policy.get("interval_95"),
                "cohorts": policy.get("test_cohorts"), "descriptive_only": policy.get("descriptive_only"),
            })
        return {"baseline": report.get("baseline"), "split": report.get("split_counts"), "backends": backends}

    def _cached(self, key: str, compute, ttl: float = 30.0):
        stamp, value = self.slow.get(key, (0.0, None))
        if time.time() - stamp > ttl:
            value = compute()
            self.slow[key] = (time.time(), value)
        return value

    def _board(self) -> dict:
        if self.orchestrator is None or not self.orchestrator.exists():
            return {"error": "orchestrator not found", "objectives": []}
        try:
            result = subprocess.run(
                [str(self.orchestrator), "--json", "board"], capture_output=True, text=True, timeout=20, check=True,
            )
            tasks = json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            return {"error": f"orchestrator board failed: {type(error).__name__}", "objectives": []}
        objectives: dict[str, dict] = {}
        for task in tasks:
            if task.get("path") != str(self.repo):
                continue
            item = objectives.setdefault(task["oid"], {"id": task["oid"], "title": None, "statuses": []})
            item["statuses"].append(task.get("status"))
            if task.get("kind") == "build" and item["title"] is None:
                item["title"] = task.get("title")
        result = []
        for item in objectives.values():
            pending = [status for status in item.pop("statuses") if status != "Done"]
            result.append({**item, "status": pending[0] if pending else "Done"})
        return {"error": None, "objectives": result[-10:][::-1]}

    def _git(self) -> dict:
        def git(*args: str) -> str:
            return subprocess.run(
                ["git", "-C", str(self.repo), *args], capture_output=True, text=True, timeout=10, check=True,
            ).stdout
        try:
            log = git("log", "-12", "--format=%h%x09%cI%x09%s")
            unpushed = int(git("rev-list", "--count", "origin/main..main").strip() or 0)
        except (OSError, subprocess.SubprocessError, ValueError):
            return {"commits": [], "unpushed": None}
        commits = [dict(zip(("hash", "time", "subject"), line.split("\t", 2), strict=True))
                   for line in log.splitlines() if line.count("\t") >= 2]
        return {"commits": commits, "unpushed": unpushed}
