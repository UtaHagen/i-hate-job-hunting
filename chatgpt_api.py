import io
import csv
import json
import os
import re
import time
from typing import Optional

import requests

from config import CHATGPT_STATE_FILE, CODEX_BASE_URL, CODEX_MODEL

_cached_token: Optional[str] = None
_token_fetched_at: float = 0
_TOKEN_TTL = 1800  # re-fetch access token every 30 minutes


def _load_session_state() -> dict:
    if not os.path.exists(CHATGPT_STATE_FILE):
        raise RuntimeError(
            f"{CHATGPT_STATE_FILE} not found. Run save_chatgpt_state.py first."
        )
    with open(CHATGPT_STATE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _get_access_token() -> str:
    global _cached_token, _token_fetched_at

    if _cached_token and (time.time() - _token_fetched_at) < _TOKEN_TTL:
        return _cached_token

    # Read token saved at login time — avoids making a bare HTTP request to
    # /api/auth/session which is blocked by Cloudflare bot protection.
    state = _load_session_state()
    token = state.get("access_token")
    if not token:
        raise RuntimeError(
            "No access token in state file. Re-run save_chatgpt_state.py to capture "
            "a fresh token from within the real browser session."
        )

    _cached_token = token
    _token_fetched_at = time.time()
    return token


def score_batch(prompt: str, retries: int = 3) -> str:
    """Send prompt to ChatGPT backend API, return raw response text."""
    token = _get_access_token()

    payload = {
        "model": CODEX_MODEL,
        "input": [{"role": "user", "content": prompt}],
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0",
    }

    for attempt in range(retries):
        try:
            resp = requests.post(
                f"{CODEX_BASE_URL}/v1/responses",
                json=payload,
                headers=headers,
                timeout=120,
            )

            if resp.status_code == 429:
                wait = 30 * (attempt + 1)
                print(f"    Rate limited. Waiting {wait}s before retry {attempt + 1}/{retries}...")
                time.sleep(wait)
                continue

            if resp.status_code == 401:
                # Token may have expired mid-run; force refresh once
                global _cached_token
                _cached_token = None
                token = _get_access_token()
                headers["Authorization"] = f"Bearer {token}"
                continue

            resp.raise_for_status()
            data = resp.json()

            # Responses API: output_text is the top-level text field
            text = data.get("output_text") or _extract_text_from_output(data)
            if not text:
                raise ValueError(f"Unexpected response shape: {list(data.keys())}")
            return text

        except requests.HTTPError as e:
            if attempt < retries - 1:
                time.sleep(5 * (attempt + 1))
                continue
            raise RuntimeError(f"API request failed after {retries} attempts: {e}") from e

    raise RuntimeError("score_batch exhausted all retries")


def _extract_text_from_output(data: dict) -> str:
    """Fallback: walk response structure for text content."""
    for item in data.get("output", []):
        for part in item.get("content", []):
            if part.get("type") == "output_text":
                return part.get("text", "")
    return ""


def parse_csv_from_response(text: str) -> Optional[str]:
    """
    Extract CSV content from the response text.
    Tries code blocks first, then raw line scanning.
    """
    # Try fenced code block first
    match = re.search(r"```(?:csv)?\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if match:
        candidate = match.group(1).strip()
        if _looks_like_scored_csv(candidate):
            return candidate

    # Fall back to line-by-line scanning
    lines = text.strip().splitlines()
    csv_lines = []
    in_csv = False

    for line in lines:
        stripped = line.strip()
        if not in_csv:
            if "id" in stripped.lower() and "fit_score" in stripped.lower():
                in_csv = True
                csv_lines.append(stripped)
        else:
            if not stripped:
                break
            # Stop if we hit a line that clearly isn't CSV data
            if stripped.startswith("#") or len(stripped.split(",")) < 2:
                break
            csv_lines.append(stripped)

    if len(csv_lines) > 1:
        return "\n".join(csv_lines)
    return None


def _looks_like_scored_csv(text: str) -> bool:
    header = text.splitlines()[0].lower() if text else ""
    return "id" in header and "fit_score" in header
