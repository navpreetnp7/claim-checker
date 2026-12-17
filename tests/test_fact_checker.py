"""Unit tests for claim_checker."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from claim_checker.config import FREE_TEXT_MODELS
from claim_checker.fact_checker import (
    FactCheckResponse,
    build_fact_check_prompt,
    extract_grounding_metadata,
    fact_check_page,
    fact_check_page_stream,
    generate_response,
    get_available_text_models,
    get_top_models,
    parse_json_response,
    validate_fact_check_response,
)


class FactCheckerTests(unittest.TestCase):
    def test_parse_json_response_plain(self) -> None:
        raw = '{"overall_score": 8.5, "summary": "Accurate", "claims": []}'
        parsed = parse_json_response(raw)
        self.assertEqual(parsed["overall_score"], 8.5)
        self.assertEqual(parsed["claims"], [])

    def test_parse_json_response_with_markdown_fences(self) -> None:
        raw = '```json\n{"overall_score": 7, "summary": "Mostly true", "claims": []}\n```'
        parsed = parse_json_response(raw)
        self.assertEqual(parsed["overall_score"], 7)

    def test_extract_grounding_metadata_deduplicates_urls(self) -> None:
        response = SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    grounding_metadata=SimpleNamespace(
                        grounding_chunks=[
                            SimpleNamespace(
                                web=SimpleNamespace(title="Source A", uri="https://a.example.com")
                            ),
                            SimpleNamespace(
                                web=SimpleNamespace(title="Source A Dup", uri="https://a.example.com")
                            ),
                            SimpleNamespace(
                                web=SimpleNamespace(title="Source B", uri="https://b.example.com")
                            ),
                        ],
                        web_search_queries=["test query"],
                    )
                )
            ]
        )
        sources, queries = extract_grounding_metadata(response)
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0]["url"], "https://a.example.com")
        self.assertEqual(sources[1]["title"], "Source B")
        self.assertEqual(queries, ["test query"])

    def test_build_fact_check_prompt_includes_context(self) -> None:
        prompt = build_fact_check_prompt("Test Page", "https://example.com", "Earth orbits the Sun.")
        self.assertIn("Test Page", prompt)
        self.assertIn("https://example.com", prompt)
        self.assertIn("Earth orbits the Sun.", prompt)

    def test_get_available_text_models_filters_to_free_text_models(self) -> None:
        fake_models = [
            SimpleNamespace(name="models/gemini-embedding-001", supported_actions=["embedContent"]),
            SimpleNamespace(name="models/gemini-2.5-flash-image", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/gemini-nano-banana-3", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/deep-research-preview-04-2026", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/gemini-2.5-pro", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/gemini-4-argon", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/antigravity-preview-latest", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/gemini-3.6-flash", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/gemma-4-31b-it", supported_actions=["generateContent"]),
        ]
        fake_client = SimpleNamespace(models=SimpleNamespace(list=lambda: fake_models))

        models = get_available_text_models(fake_client, primary_model="gemini-3.5-flash-lite")
        self.assertEqual(
            models,
            ["gemini-3.5-flash-lite", "gemini-3.6-flash", "gemma-4-31b-it"],
        )

    def test_get_available_text_models_falls_back_when_list_fails(self) -> None:
        def raise_list() -> list[SimpleNamespace]:
            raise RuntimeError("list failed")

        fake_client = SimpleNamespace(models=SimpleNamespace(list=raise_list))
        models = get_available_text_models(fake_client, primary_model="gemini-3.5-flash-lite")
        self.assertEqual(models[0], "gemini-3.5-flash-lite")
        self.assertEqual(models, list(FREE_TEXT_MODELS))

    def test_generate_response_falls_back_on_quota_404_and_other_errors(self) -> None:
        attempted: list[str] = []

        def fake_generate_content(*, model: str, contents: str, **kwargs: object) -> SimpleNamespace:
            attempted.append(model)
            if model == "gemini-3.5-flash-lite":
                exc = RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")
                setattr(exc, "code", 429)
                raise exc
            if model == "gemini-3.6-flash":
                exc = RuntimeError("404 NOT_FOUND: model not found")
                setattr(exc, "code", 404)
                raise exc
            return SimpleNamespace(text="Fallback response")

        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
                    SimpleNamespace(name="models/gemini-3.6-flash", supported_actions=["generateContent"]),
                    SimpleNamespace(name="models/gemini-3.7-flash", supported_actions=["generateContent"]),
                ],
                generate_content=fake_generate_content,
            )
        )

        with patch("claim_checker.fact_checker._create_client", return_value=fake_client):
            result = generate_response("Hello")

        self.assertEqual(result, "Fallback response")
        self.assertEqual(
            attempted,
            ["gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.7-flash"],
        )

    def test_generate_response_raises_runtime_error_when_all_models_fail(self) -> None:
        attempted: list[str] = []

        def fake_generate_content(*, model: str, contents: str, **kwargs: object) -> SimpleNamespace:
            attempted.append(model)
            raise RuntimeError(f"404 not found for {model}")

        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
                    SimpleNamespace(name="models/gemini-3.6-flash", supported_actions=["generateContent"]),
                ],
                generate_content=fake_generate_content,
            )
        )

        with patch("claim_checker.fact_checker._create_client", return_value=fake_client):
            with self.assertRaises(RuntimeError) as ctx:
                generate_response("Hello")

        self.assertIn("All available free text models failed", str(ctx.exception))
        self.assertEqual(attempted, ["gemini-3.5-flash-lite", "gemini-3.6-flash"])

    def test_fact_check_page_reports_successful_fallback_model(self) -> None:
        def fake_generate_content(*, model: str, contents: str, **kwargs: object) -> SimpleNamespace:
            if model == "gemini-3.5-flash-lite":
                exc = RuntimeError("404 NOT_FOUND")
                setattr(exc, "code", 404)
                raise exc
            return SimpleNamespace(
                text='{"overall_score": 9.0, "summary": "Accurate", "claims": []}',
                candidates=[],
            )

        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
                    SimpleNamespace(name="models/gemini-3.6-flash", supported_actions=["generateContent"]),
                ],
                generate_content=fake_generate_content,
            )
        )

        with patch("claim_checker.fact_checker._create_client", return_value=fake_client):
            result = fact_check_page("Earth orbits the Sun.", page_title="Space", page_url="https://example.com")

        self.assertEqual(result["model"], "gemini-3.6-flash")
        self.assertEqual(result["groundingSources"], [])
        self.assertEqual(result["overall_score"], 9.0)

    def test_fact_check_page_passes_json_schema_config(self) -> None:
        seen_configs: list[object] = []

        def fake_generate_content(*, model: str, contents: str, config: object = None, **kwargs: object) -> SimpleNamespace:
            seen_configs.append(config)
            return SimpleNamespace(
                text='{"overall_score": 8.0, "summary": "Checked", "claims": []}',
                candidates=[],
            )

        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
                ],
                generate_content=fake_generate_content,
            )
        )

        with patch("claim_checker.fact_checker._create_client", return_value=fake_client):
            result = fact_check_page("Earth orbits the Sun.", page_title="Space", page_url="https://example.com")

        self.assertEqual(len(seen_configs), 1)
        self.assertFalse(getattr(seen_configs[0], "tools", None))
        self.assertEqual(getattr(seen_configs[0], "response_mime_type", None), "application/json")
        self.assertIs(getattr(seen_configs[0], "response_schema", None), FactCheckResponse)
        self.assertEqual(result["model"], "gemini-3.5-flash-lite")
        self.assertEqual(result["overall_score"], 8.0)

    def test_validate_fact_check_response_rejects_invalid_schema(self) -> None:
        with self.assertRaises(Exception):
            validate_fact_check_response('{"overall_score": 15, "summary": "Too high", "claims": []}')

        with self.assertRaises(Exception):
            validate_fact_check_response(
                '{"overall_score": 7, "summary": "Ok", "claims": [{"claim": "X", "needs_verification": "Y", "verdict": "BadLabel", "score": 5, "evidence_comparison": "Z"}]}'
            )

    def test_fact_check_page_retries_once_with_validation_error(self) -> None:
        prompts: list[str] = []

        def fake_generate_content(*, model: str, contents: str, config: object = None, **kwargs: object) -> SimpleNamespace:
            prompts.append(contents)
            if len(prompts) == 1:
                return SimpleNamespace(text='{"overall_score": 99, "claims": []}', candidates=[])
            return SimpleNamespace(
                text='{"overall_score": 8.5, "summary": "Fixed summary", "claims": []}',
                candidates=[],
            )

        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
                ],
                generate_content=fake_generate_content,
            )
        )

        with patch("claim_checker.fact_checker._create_client", return_value=fake_client):
            result = fact_check_page("Earth orbits the Sun.", page_title="Space", page_url="https://example.com")

        self.assertEqual(len(prompts), 2)
        self.assertIn("Validation error:", prompts[1])
        self.assertIn("overall_score", prompts[1])
        self.assertEqual(result["summary"], "Fixed summary")
        self.assertEqual(result["overall_score"], 8.5)

    def test_fact_check_page_raises_if_validation_fails_twice(self) -> None:
        calls = 0

        def fake_generate_content(*, model: str, contents: str, config: object = None, **kwargs: object) -> SimpleNamespace:
            nonlocal calls
            calls += 1
            return SimpleNamespace(text='{"overall_score": 99, "claims": []}', candidates=[])

        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
                ],
                generate_content=fake_generate_content,
            )
        )

        with patch("claim_checker.fact_checker._create_client", return_value=fake_client):
            with self.assertRaises(ValueError) as ctx:
                fact_check_page("Earth orbits the Sun.", page_title="Space", page_url="https://example.com")

        self.assertEqual(calls, 2)
        self.assertIn("Schema validation failed after retry", str(ctx.exception))

    def test_fact_check_page_stream_retries_once_on_validation_failure(self) -> None:
        prompts: list[str] = []

        def fake_generate_content_stream(*, model: str, contents: str, config: object = None, **kwargs: object):
            prompts.append(contents)
            if len(prompts) == 1:
                return iter([SimpleNamespace(text='{"overall_score": 50, "claims": []}')])
            return iter([SimpleNamespace(text='{"overall_score": 8.0, "summary": "Valid stream", "claims": []}')])

        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
                ],
                generate_content_stream=fake_generate_content_stream,
            )
        )

        with patch("claim_checker.fact_checker._create_client", return_value=fake_client):
            events = list(fact_check_page_stream("Earth orbits the Sun.", page_title="Space", page_url="https://example.com"))

        self.assertEqual(len(prompts), 2)
        self.assertIn("Validation error:", prompts[1])
        self.assertIn("reset", [e["type"] for e in events])
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual(events[-1]["result"]["summary"], "Valid stream")

    def test_get_top_models_returns_at_most_two_available_models(self) -> None:
        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
                    SimpleNamespace(name="models/gemini-3.1-flash-lite", supported_actions=["generateContent"]),
                    SimpleNamespace(name="models/gemini-3.6-flash", supported_actions=["generateContent"]),
                ]
            )
        )
        with patch("claim_checker.fact_checker._create_client", return_value=fake_client):
            top = get_top_models(2)

        self.assertEqual(top, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])

    def test_fact_check_page_stream_falls_back_and_emits_chunks_then_done(self) -> None:
        def fake_generate_content_stream(*, model: str, contents: str, config: object = None, **kwargs: object):
            if model == "gemini-3.5-flash-lite":
                exc = RuntimeError("429 RESOURCE_EXHAUSTED")
                setattr(exc, "code", 429)
                raise exc
            return iter(
                [
                    SimpleNamespace(text='{"overall_score": 8.5, '),
                    SimpleNamespace(text='"summary": "Streamed OK", "claims": []}'),
                ]
            )

        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
                    SimpleNamespace(name="models/gemini-3.6-flash", supported_actions=["generateContent"]),
                ],
                generate_content_stream=fake_generate_content_stream,
            )
        )

        with patch("claim_checker.fact_checker._create_client", return_value=fake_client):
            events = list(fact_check_page_stream("Earth orbits the Sun.", page_title="Space", page_url="https://example.com"))

        event_types = [e["type"] for e in events]
        self.assertEqual(event_types, ["status", "status", "chunk", "chunk", "done"])
        done_event = events[-1]
        self.assertEqual(done_event["result"]["model"], "gemini-3.6-flash")
        self.assertEqual(done_event["result"]["summary"], "Streamed OK")


if __name__ == "__main__":
    unittest.main()
