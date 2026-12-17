"""CLI entry point for sending prompts to Gemini 3.5 Flash-Lite."""

import argparse
import logging
import sys

from claim_checker.fact_checker import generate_response


def main() -> int:
    """Run the Claim Checker prompt CLI."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stderr,
    )
    parser = argparse.ArgumentParser(
        description="Send a prompt to Gemini 3.5 Flash-Lite and print the output."
    )
    parser.add_argument(
        "prompt",
        nargs="*",
        help="Prompt text. If omitted, reads from stdin or prompts interactively.",
    )
    args = parser.parse_args()

    if args.prompt:
        prompt = " ".join(args.prompt)
    elif not sys.stdin.isatty():
        prompt = sys.stdin.read().strip()
    else:
        prompt = input("Enter your prompt: ").strip()

    if not prompt:
        print("Error: Prompt cannot be empty.", file=sys.stderr)
        return 1

    try:
        output = generate_response(prompt)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
