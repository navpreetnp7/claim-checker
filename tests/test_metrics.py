"""Tests for local scan metrics."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from claim_checker.fact_checker import fact_check_page, fact_check_page_stream
from claim_checker.metrics import ScanRecorder, estimate_cost

GOOD = '{"overall_score": 8, "summary": "ok", "claims": []}'
USAGE = SimpleNamespace(
    prompt_token_count=1000, candidates_token_count=200, thoughts_token_count=100
)


def reply(text):
    return SimpleNamespace(text=text, usage_metadata=USAGE)


class MetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        env = patch.dict(os.environ, {"CLAIM_CHECKER_METRICS_DIR": folder.name})
        env.start()
        self.addCleanup(env.stop)

    def _client(self, **methods):
        models = SimpleNamespace(list=lambda: [], **methods)
        return patch(
            "claim_checker.fact_checker._create_client",
            return_value=SimpleNamespace(models=models),
        )

    def _saved(self):
        lines = (self.folder / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        return json.loads(lines[-1])

    def test_retry_records_both_calls(self) -> None:
        replies = iter([reply("not json"), reply(GOOD)])
        recorder = ScanRecorder("https://example.com/private?q=1")
        with self._client(generate_content=lambda **_: next(replies)):
            fact_check_page("text", recorder=recorder)
        recorder.save(success=True)
        run = self._saved()
        self.assertEqual([a["valid_json"] for a in run["attempts"]], [False, True])
        self.assertEqual(run["site"], "example.com")
        self.assertAlmostEqual(run["cost_usd"], 2 * (1000 * 0.30 + 300 * 2.50) / 1e6)
        table = (self.folder / "results.md").read_text(encoding="utf-8")
        self.assertIn("100.0% (1/1) | 0.0% (0/1)", table)
        self.assertIn("50.0% (1/2)", table)

    def test_stream_fallback_records_failed_call(self) -> None:
        def stream(model, **_):
            if model == "gemini-3.5-flash-lite":
                raise RuntimeError("429")
            return iter([reply(GOOD)])

        recorder = ScanRecorder()
        with self._client(generate_content_stream=stream):
            list(fact_check_page_stream("text", recorder=recorder))
        self.assertEqual([a["ok"] for a in recorder.attempts], [False, True])
        self.assertEqual(recorder.attempts[1]["output_tokens"], 300)

    def test_failed_scan_is_counted(self) -> None:
        ScanRecorder().save(success=False)
        table = (self.folder / "results.md").read_text(encoding="utf-8")
        self.assertIn("0.0% (0/1) | n/a", table)

    def test_prices(self) -> None:
        self.assertIsNone(estimate_cost("unknown-model", 1, 1))
        before = datetime(2026, 12, 31, tzinfo=timezone.utc)
        after = datetime(2027, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(estimate_cost("gemini-3.8-flash", 10**6, 0, before), 0.75)
        self.assertEqual(estimate_cost("gemini-3.8-flash", 10**6, 0, after), 1.50)


if __name__ == "__main__":
    unittest.main()
