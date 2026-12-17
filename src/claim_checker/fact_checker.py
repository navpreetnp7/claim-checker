"""Core Gemini 3.5 Flash-Lite client and webpage fact-checking logic."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Iterator, Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field, ValidationError

from claim_checker.config import FREE_TEXT_MODELS, MODEL_ID, get_api_key
from claim_checker.metrics import ScanRecorder

logger = logging.getLogger(__name__)


class Citation(BaseModel):
    """Source citation supporting a fact-check claim."""

    title: str = Field(min_length=1)
    url: str = Field(min_length=1)


class ClaimCheck(BaseModel):
    """Fact-check evaluation for a single extracted claim."""

    claim: str = Field(min_length=1)
    needs_verification: str = Field(min_length=1)
    verdict: Literal[
        "Supported",
        "Mostly Accurate",
        "Partially True",
        "Misleading",
        "False",
        "Unverified",
    ]
    score: float = Field(ge=0, le=10)
    evidence_comparison: str = Field(min_length=1)
    citations: list[Citation] = Field(default_factory=list)


class FactCheckResponse(BaseModel):
    """Top-level schema for webpage fact-check responses."""

    overall_score: float = Field(ge=0, le=10)
    summary: str = Field(min_length=1)
    claims: list[ClaimCheck] = Field(default_factory=list)

_FREE_TEXT_MODEL_ALLOW_MARKERS = ("flash", "gemma")
_NON_TEXT_MODEL_MARKERS = ("image", "nano-banana", "embedding", "deep-research")


def _create_client() -> genai.Client:
    """Create a Gemini client using the API key from .env or environment."""
    logger.info("Loading Gemini API key and initializing client...")
    api_key = get_api_key()
    return genai.Client(api_key=api_key)


def _is_free_text_model_name(name: str) -> bool:
    """Return True if the model name corresponds to a free-tier text generation model."""
    lowered = name.lower()
    if any(marker in lowered for marker in _NON_TEXT_MODEL_MARKERS):
        return False
    return any(marker in lowered for marker in _FREE_TEXT_MODEL_ALLOW_MARKERS)


def get_available_text_models(
    client: genai.Client,
    primary_model: str | None = MODEL_ID,
) -> list[str]:
    """Return available free-tier text generation models ordered by priority."""
    logger.info("Listing available Gemini models from API...")
    discovered: list[str] = []
    try:
        for model_info in client.models.list():
            actions = getattr(model_info, "supported_actions", None) or []
            if actions and "generateContent" not in actions:
                continue
            raw_name = getattr(model_info, "name", "") or ""
            clean_name = raw_name.removeprefix("models/")
            if clean_name and _is_free_text_model_name(clean_name):
                discovered.append(clean_name)
        logger.info("Discovered %d free text model(s): %s", len(discovered), ", ".join(discovered))
    except Exception as exc:
        logger.warning("Failed to list models (%s: %s); falling back to FREE_TEXT_MODELS.", type(exc).__name__, exc)
        discovered = []

    ordered: list[str] = []
    seen: set[str] = set()

    def _add(name: str | None) -> None:
        if name and name not in seen:
            seen.add(name)
            ordered.append(name)

    if primary_model and _is_free_text_model_name(primary_model):
        _add(primary_model)

    if discovered:
        discovered_set = set(discovered)
        for name in FREE_TEXT_MODELS:
            if name in discovered_set:
                _add(name)
        for name in discovered:
            _add(name)
    else:
        for name in FREE_TEXT_MODELS:
            _add(name)

    return ordered


def get_top_models(limit: int = 2) -> list[str]:
    """Return the top `limit` available free-tier text models."""
    try:
        client = _create_client()
        models = get_available_text_models(client, primary_model=MODEL_ID)
    except Exception as exc:
        logger.warning("Could not query top models (%s); using FREE_TEXT_MODELS.", exc)
        models = list(FREE_TEXT_MODELS)
    return models[:limit]


def _generate_with_model_fallback(
    client: genai.Client,
    contents: str,
    model: str = MODEL_ID,
    config: types.GenerateContentConfig | None = None,
    models: list[str] | None = None,
    recorder: ScanRecorder | None = None,
) -> tuple[Any, str]:
    """Try available free text models in order until one succeeds without error."""
    candidates = models if models is not None else get_available_text_models(client, primary_model=model)
    total = len(candidates)
    logger.info("Model fallback order (%d models): %s", total, ", ".join(candidates))
    last_error: Exception | None = None

    for idx, candidate in enumerate(candidates, start=1):
        started = time.monotonic()
        logger.info("[%d/%d] Calling generate_content with model '%s'...", idx, total, candidate)
        try:
            kwargs: dict[str, Any] = {"model": candidate, "contents": contents}
            if config is not None:
                kwargs["config"] = config
            response = client.models.generate_content(**kwargs)
            elapsed = time.monotonic() - started
            if recorder:
                recorder.add_attempt(
                    candidate,
                    bool(getattr(response, "text", None)),
                    elapsed,
                    getattr(response, "usage_metadata", None),
                )
            logger.info("[%d/%d] Model '%s' succeeded in %.2fs.", idx, total, candidate, elapsed)
            return response, candidate
        except Exception as exc:
            elapsed = time.monotonic() - started
            logger.warning(
                "[%d/%d] Model '%s' failed after %.2fs (%s: %s).",
                idx,
                total,
                candidate,
                elapsed,
                type(exc).__name__,
                exc,
            )
            last_error = exc
            if recorder:
                recorder.add_attempt(candidate, False, elapsed)
            continue

    if last_error is not None:
        logger.error("All %d free text models failed. Last error: %s", total, last_error)
        raise RuntimeError(
            f"All available free text models failed. Last error: {last_error}"
        ) from last_error
    logger.error("No available free text models found.")
    raise RuntimeError("No available free text models found.")


def generate_response(prompt: str, model: str = MODEL_ID) -> str:
    """Send a plain text prompt to Gemini and return the generated text."""
    client = _create_client()
    response, _ = _generate_with_model_fallback(
        client=client,
        contents=prompt,
        model=model,
    )
    return response.text or ""


def build_fact_check_prompt(page_title: str, page_url: str, page_text: str) -> str:
    """Construct the structured fact-checking prompt for Gemini."""
    return f"""You are an expert, impartial fact-checker. Analyze the following webpage content and fact-check the key verifiable factual claims.

Webpage Title: {page_title or "Unknown"}
Webpage URL: {page_url or "Unknown"}

Instructions:
1. Scan the webpage text and extract the most important verifiable factual claims (up to 6 claims). Ignore navigation menus, ads, and pure subjective opinions. If the page has no verifiable factual claims, return an empty claims array.
2. For each claim:
   - Understand the claim accurately in context.
   - Explicitly identify what specific facts, numbers, dates, or assertions need verification.
   - Evaluate the claim against established, reliable factual knowledge.
   - Compare what is known from credible consensus/established facts against the claim.
   - Assign a score from 0 to 10 (integer or 1 decimal place):
     * 9-10: Fully supported by established facts
     * 7-8.9: Mostly accurate, minor nuance missing
     * 4-6.9: Mixed / partially true / missing important context
     * 1-3.9: Mostly false or misleading
     * 0-0.9: Completely false / contradicted by facts
   - Provide a short verdict label: "Supported", "Mostly Accurate", "Partially True", "Misleading", "False", or "Unverified".
   - Include citations (title and url) only if you are certain of real, exact authoritative URLs; otherwise return an empty citations array `[]`.
3. Compute an overall page credibility score out of 10 based on the checked claims and write a concise 1-2 sentence summary.

Respond ONLY with valid JSON (no markdown fences, no extra commentary) matching this exact schema:
{{
  "overall_score": 8.0,
  "summary": "Brief overall assessment of the page's factual accuracy.",
  "claims": [
    {{
      "claim": "Exact or concise statement of the claim from the page.",
      "needs_verification": "What specific fact, statistic, or assertion needs verification.",
      "verdict": "Supported",
      "score": 9,
      "evidence_comparison": "Concise comparison of what credible sources say vs. the claim.",
      "citations": [
        {{
          "title": "Source Title",
          "url": "https://example.com/source"
        }}
      ]
    }}
  ]
}}

Webpage Text:
\"\"\"
{page_text}
\"\"\""""


def parse_json_response(raw_text: str) -> dict[str, Any]:
    """Parse JSON from a model response, stripping optional markdown fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        first_newline = cleaned.find("\n")
        if first_newline != -1:
            cleaned = cleaned[first_newline + 1 :]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        first_brace = cleaned.find("{")
        last_brace = cleaned.lastIndexOf("}") if hasattr(cleaned, "lastIndexOf") else cleaned.rfind("}")
        if first_brace != -1 and last_brace > first_brace:
            return json.loads(cleaned[first_brace : last_brace + 1])
        raise ValueError("Model response was not valid JSON.")


def extract_grounding_metadata(response: Any) -> tuple[list[dict[str, str]], list[str]]:
    """Extract unique web source citations and search queries from Gemini grounding metadata."""
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return [], []

    metadata = getattr(candidates[0], "grounding_metadata", None)
    if not metadata:
        return [], []

    seen_urls: set[str] = set()
    sources: list[dict[str, str]] = []
    for chunk in getattr(metadata, "grounding_chunks", None) or []:
        web = getattr(chunk, "web", None)
        uri = getattr(web, "uri", None) if web else None
        if uri and uri not in seen_urls:
            seen_urls.add(uri)
            sources.append(
                {
                    "title": getattr(web, "title", None) or uri,
                    "url": uri,
                }
            )

    queries = list(getattr(metadata, "web_search_queries", None) or [])
    return sources, queries


def validate_fact_check_response(raw_text: str) -> dict[str, Any]:
    """Parse raw model output as JSON and validate it against FactCheckResponse."""
    parsed = parse_json_response(raw_text)
    validated = FactCheckResponse.model_validate(parsed)
    return validated.model_dump()


def _build_validation_retry_prompt(
    original_prompt: str,
    invalid_output: str,
    validation_error: Exception,
) -> str:
    """Build a retry prompt containing the validation error so the model can self-correct."""
    snippet = invalid_output[:2000]
    return (
        f"{original_prompt}\n\n"
        "IMPORTANT: Your previous response failed JSON schema validation.\n"
        f"Validation error:\n{validation_error}\n\n"
        f"Previous invalid response:\n{snippet}\n\n"
        "Return ONLY valid JSON that strictly matches the required schema."
    )


def _fact_check_config() -> types.GenerateContentConfig:
    """Return the structured JSON generation config for fact-checking."""
    return types.GenerateContentConfig(
        temperature=0.2,
        response_mime_type="application/json",
        response_schema=FactCheckResponse,
    )


def fact_check_page(
    page_text: str,
    page_title: str = "",
    page_url: str = "",
    model: str = MODEL_ID,
    recorder: ScanRecorder | None = None,
) -> dict[str, Any]:
    """Fact-check webpage text using a free-tier Gemini/Gemma text model."""
    if not page_text or not page_text.strip():
        raise ValueError("page_text cannot be empty.")

    logger.info(
        "Starting fact-check for '%s' (%s), text length=%d chars.",
        page_title or "Unknown",
        page_url or "Unknown",
        len(page_text),
    )
    client = _create_client()
    logger.info("Building fact-check prompt...")
    prompt = build_fact_check_prompt(page_title, page_url, page_text)
    config = _fact_check_config()

    logger.info("Sending fact-check request to free text model...")
    response, used_model = _generate_with_model_fallback(
        client=client,
        contents=prompt,
        model=model,
        config=config,
        recorder=recorder,
    )

    raw_text = (response.text or "").strip()
    if not raw_text:
        logger.error("Model '%s' returned an empty response.", used_model)
        raise RuntimeError("Gemini returned an empty response.")

    logger.info("Validating JSON schema (%d chars) from '%s'...", len(raw_text), used_model)
    try:
        parsed = validate_fact_check_response(raw_text)
        if recorder:
            recorder.mark_json(True)
    except (ValueError, ValidationError) as val_err:
        if recorder:
            recorder.mark_json(False)
        logger.warning(
            "Schema validation failed for '%s' (%s). Retrying once with error feedback...",
            used_model,
            val_err,
        )
        retry_prompt = _build_validation_retry_prompt(prompt, raw_text, val_err)
        response, used_model = _generate_with_model_fallback(
            client=client,
            contents=retry_prompt,
            model=used_model,
            config=config,
            recorder=recorder,
        )
        retry_raw_text = (response.text or "").strip()
        if not retry_raw_text:
            raise RuntimeError("Gemini returned an empty response on validation retry.")
        try:
            parsed = validate_fact_check_response(retry_raw_text)
            if recorder:
                recorder.mark_json(True)
        except (ValueError, ValidationError) as retry_err:
            if recorder:
                recorder.mark_json(False)
            raise ValueError(f"Schema validation failed after retry: {retry_err}") from retry_err

    logger.info(
        "Fact-check complete using '%s': %d claim(s).",
        used_model,
        len(parsed.get("claims") or []),
    )

    return {
        **parsed,
        "model": used_model,
        "groundingSources": [],
        "searchQueries": [],
        "checkedAt": datetime.now(timezone.utc).isoformat(),
        "pageUrl": page_url,
        "pageTitle": page_title,
    }


def _stream_single_attempt(
    client: genai.Client,
    prompt: str,
    candidates: list[str],
    config: types.GenerateContentConfig,
    recorder: ScanRecorder | None = None,
) -> Iterator[tuple[dict[str, Any], str | None, str | None]]:
    """Stream chunks from the first succeeding model, yielding (event, raw_text, used_model)."""
    total = len(candidates)
    last_error: Exception | None = None

    for idx, candidate in enumerate(candidates, start=1):
        started = time.monotonic()
        emitted_any = False
        chunks: list[str] = []
        usage: Any = None
        logger.info("[%d/%d] Starting generate_content_stream with model '%s'...", idx, total, candidate)
        yield ({"type": "status", "model": candidate, "message": f"Generating with {candidate}..."}, None, None)

        try:
            stream = client.models.generate_content_stream(
                model=candidate,
                contents=prompt,
                config=config,
            )
            for chunk in stream:
                usage = getattr(chunk, "usage_metadata", None) or usage
                text = getattr(chunk, "text", None) or ""
                if text:
                    emitted_any = True
                    chunks.append(text)
                    yield ({"type": "chunk", "model": candidate, "text": text}, None, None)

            raw_text = "".join(chunks).strip()
            if not raw_text:
                raise RuntimeError("Gemini returned an empty response.")

            elapsed = time.monotonic() - started
            if recorder:
                recorder.add_attempt(candidate, True, elapsed, usage)
            logger.info("[%d/%d] Streaming model '%s' completed in %.2fs.", idx, total, candidate, elapsed)
            yield ({"type": "_complete"}, raw_text, candidate)
            return
        except Exception as exc:
            elapsed = time.monotonic() - started
            logger.warning(
                "[%d/%d] Streaming model '%s' failed after %.2fs (%s: %s).",
                idx,
                total,
                candidate,
                elapsed,
                type(exc).__name__,
                exc,
            )
            last_error = exc
            if recorder:
                recorder.add_attempt(candidate, False, elapsed, usage)
            if emitted_any:
                yield ({"type": "reset"}, None, None)
            continue

    raise RuntimeError(
        f"All available free text models failed. Last error: {last_error}"
    ) from last_error


def fact_check_page_stream(
    page_text: str,
    page_title: str = "",
    page_url: str = "",
    model: str = MODEL_ID,
    recorder: ScanRecorder | None = None,
) -> Iterator[dict[str, Any]]:
    """Stream fact-check chunks from free-tier models, validate schema, and retry once on failure."""
    if not page_text or not page_text.strip():
        raise ValueError("page_text cannot be empty.")

    logger.info(
        "Starting streaming fact-check for '%s' (%s), text length=%d chars.",
        page_title or "Unknown",
        page_url or "Unknown",
        len(page_text),
    )
    client = _create_client()
    prompt = build_fact_check_prompt(page_title, page_url, page_text)
    config = _fact_check_config()
    candidates = get_available_text_models(client, primary_model=model)
    logger.info("Streaming model fallback order (%d models): %s", len(candidates), ", ".join(candidates))

    raw_text = ""
    used_model = model
    for event, completed_text, completed_model in _stream_single_attempt(
        client, prompt, candidates, config, recorder
    ):
        if event.get("type") == "_complete":
            raw_text = completed_text or ""
            used_model = completed_model or model
        else:
            yield event

    try:
        parsed = validate_fact_check_response(raw_text)
        if recorder:
            recorder.mark_json(True)
    except (ValueError, ValidationError) as val_err:
        if recorder:
            recorder.mark_json(False)
        logger.warning(
            "Streaming schema validation failed for '%s' (%s). Retrying once with error feedback...",
            used_model,
            val_err,
        )
        yield {"type": "reset"}
        yield {"type": "status", "model": used_model, "message": f"Validation failed, retrying {used_model}..."}

        retry_prompt = _build_validation_retry_prompt(prompt, raw_text, val_err)
        retry_candidates = [used_model] + [c for c in candidates if c != used_model]
        retry_raw_text = ""
        for event, completed_text, completed_model in _stream_single_attempt(
            client, retry_prompt, retry_candidates, config, recorder
        ):
            if event.get("type") == "_complete":
                retry_raw_text = completed_text or ""
                used_model = completed_model or used_model
            else:
                yield event

        try:
            parsed = validate_fact_check_response(retry_raw_text)
            if recorder:
                recorder.mark_json(True)
        except (ValueError, ValidationError) as retry_err:
            if recorder:
                recorder.mark_json(False)
            raise ValueError(f"Schema validation failed after retry: {retry_err}") from retry_err

    result = {
        **parsed,
        "model": used_model,
        "groundingSources": [],
        "searchQueries": [],
        "checkedAt": datetime.now(timezone.utc).isoformat(),
        "pageUrl": page_url,
        "pageTitle": page_title,
    }
    yield {"type": "done", "result": result}
