# claim-checker

AI-powered webpage fact-checker and prompt CLI built on **Gemini 3.5 Flash-Lite** (`gemini-3.5-flash-lite`) with **Google Search grounding**.

## Features

- **Chrome Extension (`extension/`)**: Click the toolbar icon on any `http://` or `https://` page to scan visible text, extract verifiable factual claims, search credible web sources, compare evidence, score each claim out of 10 (plus an overall page score out of 10), and display clickable citations.
- **Local `.env` Backend (`claim-checker-server`)**: Reads `GEMINI_API_KEY` from `.env` and serves `/health` and `/api/fact-check` locally so your API key stays on your machine and never needs to be pasted into the browser.
- **Prompt CLI (`claim-checker`)**: Send prompts to `gemini-3.5-flash-lite` from command-line arguments, piped `stdin`, or interactive input.

## Results

19 scans across 5 sites, 2026-12-17 to 2026-12-17 (UTC).

| End to end | Scans |        Success |     Valid JSON | p50 latency | p95 latency | Avg cost | Total cost |
| ---------- | ----: | -------------: | -------------: | ----------: | ----------: | -------: | ---------: |
| All scans  |    19 | 100.0% (19/19) | 100.0% (19/19) |       2.14s |       8.94s | $0.00155 |    $0.0295 |

| Model (per API call)  | Calls |        Success |     Valid JSON | p50 latency | p95 latency | Avg cost | Total cost |
| --------------------- | ----: | -------------: | -------------: | ----------: | ----------: | -------: | ---------: |
| gemini-3.1-flash-lite |     9 |   100.0% (9/9) |   100.0% (9/9) |       2.77s |       8.72s | $0.00148 |    $0.0133 |
| gemini-3.5-flash-lite |    10 | 100.0% (10/10) | 100.0% (10/10) |       1.70s |       1.81s | $0.00161 |    $0.0161 |

Valid JSON means the response parsed and matched the schema (end to end: first response of each scan). Cost is estimated from token counts at paid-tier list prices; free-tier usage is not billed.

## Project Structure

```text
claim-checker/
├── .env                  # Your local GEMINI_API_KEY (git-ignored)
├── .env.example          # Environment template
├── pyproject.toml        # Package & console script configuration
├── requirements.txt      # Python dependencies
├── src/claim_checker/
│   ├── __init__.py
│   ├── config.py         # .env loading & model/server defaults
│   ├── fact_checker.py   # Gemini 3.5 Flash-Lite + Google Search grounding
│   ├── cli.py            # Prompt CLI
│   └── server.py         # Local HTTP server for the Chrome extension
├── extension/            # Chrome Extension (Manifest V3)
│   ├── manifest.json
│   ├── background.js
│   ├── popup.html
│   ├── popup.css
│   ├── popup.js
│   └── icons/
└── tests/
    └── test_fact_checker.py
```

## Setup

1. Install dependencies and the `claim-checker` package in editable mode:

   ```powershell
   python -m pip install -r requirements.txt
   python -m pip install -e . --no-deps
   ```

2. Ensure `.env` contains your Gemini API key (see `.env.example`):

   ```env
   GEMINI_API_KEY=your_gemini_api_key_here
   ```

## Usage

### 1. Start the Local Backend Server (for the Chrome Extension)

```powershell
claim-checker-server
```

The server listens on `http://127.0.0.1:8765` by default and reads `GEMINI_API_KEY` from `.env`.

### 2. Load the Chrome Extension

1. Open `chrome://extensions` in Chrome.
2. Enable **Developer mode**.
3. Click **Load unpacked** and select the `extension/` directory.
4. Open any webpage, click **Claim Checker**, verify the badge shows `.env Connected`, and click **Scan & Fact-Check Page**.

### 3. Use the Prompt CLI

```powershell
claim-checker "Explain how fact-checking works in 2 sentences."
```

Or run `claim-checker` with no arguments for interactive input.

## Scan Metrics

The local server records every scan in `~/.claim-checker/` (`%USERPROFILE%\.claim-checker\` on Windows):

- `results.md`: summary tables, rebuilt after each scan. Copy them into this README.
- `runs.jsonl`: one line per scan with the site hostname, success, latency, tokens, estimated cost and each model call. No page text or full URLs.

Set `CLAIM_CHECKER_METRICS_DIR` to use another folder. Delete `runs.jsonl` to start a fresh measurement. Scans abandoned by closing the popup are not recorded. Cost is an estimate from the price list in `metrics.py`.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
