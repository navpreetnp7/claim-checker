"""Configuration helpers for Claim Checker."""

import os
from dotenv import load_dotenv

MODEL_ID = "gemini-3.5-flash-lite"
FREE_TEXT_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemini-2.5-flash",
    "gemini-omni-flash-preview",
    "gemma-4-31b-it",
    "gemma-4-26b-a4b-it",
)
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def get_api_key() -> str:
    """Load .env and return the configured Gemini API key."""
    load_dotenv()
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError(
            "Missing API key. Set GEMINI_API_KEY (or GOOGLE_API_KEY) in your environment or .env file."
        )
    return api_key
