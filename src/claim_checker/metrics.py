"""Local scan metrics: raw log (runs.jsonl) plus a README-ready table (results.md)."""

from __future__ import annotations

import json
import logging
import math
import os
import statistics
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# Paid-tier standard prices, USD per 1M (input, output incl. thinking) tokens.
# Checked 2026-12-16: https://ai.google.dev/gemini-api/docs/pricing
# A model that is not listed shows "n/a" rather than a guessed cost.
PRICES: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash": (1.50, 9.00),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-3.6-flash": (0.75, 3.75),
    "gemini-3.7-flash": (0.75, 3.75),
    "gemini-3.8-flash": (0.75, 3.75),
    "gemma-4-31b-it": (0.0, 0.0),  # free tier only
    "gemma-4-26b-a4b-it": (0.0, 0.0),
}
# Introductory prices for these models end on 2026-12-31.
_PRICE_CHANGE = datetime(2027, 1, 1, tzinfo=timezone.utc)
_LATER_PRICES = {m: (1.50, 7.50) for m in ("gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash")}

_write_lock = threading.Lock()


def metrics_dir() -> Path:
    """Return the metrics folder (override with CLAIM_CHECKER_METRICS_DIR)."""
    return Path(os.environ.get("CLAIM_CHECKER_METRICS_DIR") or Path.home() / ".claim-checker")


def estimate_cost(
    model: str, input_tokens: int, output_tokens: int, when: datetime | None = None
) -> float | None:
    """Return the estimated USD cost of one call, or None if the price is unknown."""
    price = PRICES.get(model)
    if (when or datetime.now(timezone.utc)) >= _PRICE_CHANGE:
        price = _LATER_PRICES.get(model, price)
    if price is None:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000


class ScanRecorder:
    """Collect the model calls made during one scan, then save them."""

    def __init__(self, page_url: str = "") -> None:
        self._started = time.monotonic()
        # Only the hostname is kept: no full URL and no page text.
        try:
            self._site = urlsplit(page_url).hostname or ""
        except ValueError:
            self._site = ""
        self.attempts: list[dict[str, Any]] = []

    def add_attempt(self, model: str, ok: bool, latency: float, usage: Any = None) -> None:
        """Record one model call. `usage` is the SDK's usage_metadata, if any."""

        def count(name: str) -> int:
            value = getattr(usage, name, None)
            return value if isinstance(value, int) else 0

        input_tokens = count("prompt_token_count")
        output_tokens = count("candidates_token_count") + count("thoughts_token_count")
        if usage is not None:
            cost = estimate_cost(model, input_tokens, output_tokens)
        else:
            # A failed call with no usage is treated as unbilled; a successful one as unknown.
            cost = None if ok else 0.0

        self.attempts.append(
            {
                "model": model,
                "ok": ok,
                "latency_s": round(latency, 3),
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": cost,
                "valid_json": None,
            }
        )

    def mark_json(self, valid: bool) -> None:
        """Record whether the latest response parsed and matched the schema."""
        if self.attempts:
            self.attempts[-1]["valid_json"] = valid

    def save(self, success: bool) -> None:
        """Append this scan to runs.jsonl and rebuild results.md. Never raises."""
        costs = [a["cost_usd"] for a in self.attempts]
        record = {
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "site": self._site,
            "success": success,
            "latency_s": round(time.monotonic() - self._started, 3),
            "cost_usd": None if None in costs else sum(costs),
            "attempts": self.attempts,
        }
        try:
            with _write_lock:
                folder = metrics_dir()
                folder.mkdir(parents=True, exist_ok=True)
                log_path = folder / "runs.jsonl"
                with log_path.open("a", encoding="utf-8") as log:
                    log.write(json.dumps(record) + "\n")
                table = build_table(_read_runs(log_path))
                (folder / "results.md").write_text(table, encoding="utf-8")
        except Exception as exc:  # metrics must never break a scan
            logger.warning("Could not save scan metrics: %s", exc)


def _read_runs(path: Path) -> list[dict[str, Any]]:
    runs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            runs.append(json.loads(line))
        except json.JSONDecodeError:
            logger.warning("Skipping unreadable line in %s", path)
    return runs


def _rate(flags: list[bool]) -> str:
    if not flags:
        return "n/a"
    return f"{100 * sum(flags) / len(flags):.1f}% ({sum(flags)}/{len(flags)})"


def _row(name: str, items: list[dict[str, Any]], success: list[bool], valid: list[bool]) -> str:
    latencies = sorted(i["latency_s"] for i in items)
    p95 = latencies[math.ceil(0.95 * len(latencies)) - 1]
    costs = [i["cost_usd"] for i in items if i["cost_usd"] is not None]
    average = f"${sum(costs) / len(costs):.5f}" if costs else "n/a"
    total = f"${sum(costs):.4f}" if costs else "n/a"
    unpriced = len(items) - len(costs)
    if costs and unpriced:
        total += f" (+{unpriced} unpriced)"
    return (
        f"| {name} | {len(items)} | {_rate(success)} | {_rate(valid)} "
        f"| {statistics.median(latencies):.2f}s | {p95:.2f}s | {average} | {total} |"
    )


def build_table(runs: list[dict[str, Any]]) -> str:
    """Render the Markdown results: one row for scans, one per model for API calls."""
    if not runs:
        return "No scans recorded yet.\n"

    columns = "Success | Valid JSON | p50 latency | p95 latency | Avg cost | Total cost |"
    divider = "|---|--:|--:|--:|--:|--:|--:|--:|"

    first_responses = []
    for run in runs:
        for attempt in run["attempts"]:
            if attempt["valid_json"] is not None:
                first_responses.append(attempt["valid_json"])
                break

    sites = len({r["site"] for r in runs if r["site"]})
    lines = [
        f"{len(runs)} scans across {sites} sites, "
        f"{runs[0]['time'][:10]} to {runs[-1]['time'][:10]} (UTC).",
        "",
        f"| End to end | Scans | {columns}",
        divider,
        _row("All scans", runs, [r["success"] for r in runs], first_responses),
        "",
    ]

    by_model: dict[str, list[dict[str, Any]]] = {}
    for run in runs:
        for attempt in run["attempts"]:
            by_model.setdefault(attempt["model"], []).append(attempt)

    if by_model:
        lines += [f"| Model (per API call) | Calls | {columns}", divider]
        for model, calls in sorted(by_model.items()):
            valid = [c["valid_json"] for c in calls if c["valid_json"] is not None]
            lines.append(_row(model, calls, [c["ok"] for c in calls], valid))
        lines.append("")

    lines.append(
        "Valid JSON means the response parsed and matched the schema "
        "(end to end: first response of each scan). "
        "Cost is estimated from token counts at paid-tier list prices; "
        "free-tier usage is not billed."
    )
    return "\n".join(lines) + "\n"
