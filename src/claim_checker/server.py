"""Local HTTP server that reads .env and serves fact-check requests for the Chrome extension."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from claim_checker.config import DEFAULT_HOST, DEFAULT_PORT, FREE_TEXT_MODELS, MODEL_ID, get_api_key
from claim_checker.fact_checker import fact_check_page, fact_check_page_stream, get_top_models
from claim_checker.metrics import ScanRecorder, metrics_dir

logger = logging.getLogger(__name__)

_TOP_MODELS_CACHE_TTL = 60.0
_cached_top_models: list[str] = list(FREE_TEXT_MODELS[:2])
_cached_top_models_at: float = 0.0


def _get_top_models() -> list[str]:
    """Return cached top 2 available free models, refreshing periodically."""
    global _cached_top_models, _cached_top_models_at
    now = time.monotonic()
    if not _cached_top_models_at or (now - _cached_top_models_at) >= _TOP_MODELS_CACHE_TTL:
        models = get_top_models(2)
        if models:
            _cached_top_models = models
        _cached_top_models_at = now
    return list(_cached_top_models)


class FactCheckHandler(BaseHTTPRequestHandler):
    """HTTP handler for /health and /api/fact-check endpoints."""

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def _send_sse_headers(self) -> None:
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def _send_sse_event(self, payload: dict[str, Any]) -> None:
        line = f"data: {json.dumps(payload)}\n\n".encode("utf-8")
        self.wfile.write(line)
        self.wfile.flush()

    def do_OPTIONS(self) -> None:
        self._send_json(204, {})

    def do_GET(self) -> None:
        if self.path == "/health":
            top_models = _get_top_models()
            self._send_json(
                200,
                {
                    "status": "ok",
                    "model": top_models[0] if top_models else MODEL_ID,
                    "models": top_models,
                },
            )
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path not in ("/api/fact-check", "/api/fact-check/stream"):
            self._send_json(404, {"error": "Not found"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            logger.info("POST %s received (%d bytes).", self.path, content_length)
            raw_body = self.rfile.read(content_length)
            data = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            logger.warning("Invalid JSON request body: %s", exc)
            self._send_json(400, {"error": "Invalid JSON request body."})
            return

        page_text = (data.get("pageText") or "").strip()
        page_title = (data.get("pageTitle") or "").strip()
        page_url = (data.get("pageUrl") or "").strip()
        selected_model = (data.get("model") or "").strip() or MODEL_ID

        if not page_text:
            logger.warning("Rejected request: missing pageText.")
            self._send_json(400, {"error": "Missing required field: pageText."})
            return

        if self.path == "/api/fact-check/stream":
            self._send_sse_headers()
            started = time.monotonic()
            recorder = ScanRecorder(page_url)
            try:
                for event in fact_check_page_stream(
                    page_text=page_text,
                    page_title=page_title,
                    page_url=page_url,
                    model=selected_model,
                    recorder=recorder,
                ):
                    if event.get("type") == "done":
                        recorder.save(success=True)
                    self._send_sse_event(event)
                logger.info("Streaming fact-check finished in %.2fs.", time.monotonic() - started)
            except ConnectionError:
                # The popup was closed mid-scan: neither a success nor a model failure.
                logger.info("Client disconnected; scan not recorded.")
            except Exception as exc:
                recorder.save(success=False)
                elapsed = time.monotonic() - started
                logger.error("Streaming fact-check failed after %.2fs: %s", elapsed, exc)
                try:
                    self._send_sse_event({"type": "error", "error": str(exc)})
                except Exception:
                    pass
            return

        started = time.monotonic()
        recorder = ScanRecorder(page_url)
        try:
            result = fact_check_page(
                page_text=page_text,
                page_title=page_title,
                page_url=page_url,
                model=selected_model,
                recorder=recorder,
            )
        except Exception as exc:
            recorder.save(success=False)
            elapsed = time.monotonic() - started
            logger.error("Fact-check failed after %.2fs: %s", elapsed, exc)
            self._send_json(500, {"error": str(exc)})
            return

        recorder.save(success=True)
        elapsed = time.monotonic() - started
        logger.info(
            "Fact-check succeeded in %.2fs (model=%s, score=%s).",
            elapsed,
            result.get("model"),
            result.get("overall_score"),
        )
        self._send_json(200, {"ok": True, "result": result})

    def log_message(self, format: str, *args: Any) -> None:
        # Clean concise server logs
        print(f"[claim-checker] {self.address_string()} - {format % args}")


def run_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Validate .env key and start the local fact-check HTTP server."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )
    get_api_key()
    server = ThreadingHTTPServer((host, port), FactCheckHandler)
    logger.info("Scan metrics are saved to %s", metrics_dir())
    logger.info("Claim Checker server running at http://%s:%s (primary model: %s)", host, port, MODEL_ID)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Claim Checker server...")
    finally:
        server.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the local Claim Checker backend server using .env."
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Bind host (default: {DEFAULT_HOST})")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Bind port (default: {DEFAULT_PORT})")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
