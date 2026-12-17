"""Claim Checker package powered by Gemini 3.5 Flash-Lite."""

from claim_checker.config import DEFAULT_HOST, DEFAULT_PORT, MODEL_ID
from claim_checker.fact_checker import fact_check_page, generate_response

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "MODEL_ID",
    "fact_check_page",
    "generate_response",
]
