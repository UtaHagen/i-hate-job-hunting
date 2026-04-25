import os
import time
import re
from typing import Optional, Tuple
import random

from playwright.sync_api import sync_playwright, Page, Browser, BrowserContext

from config import (
    CHATGPT_STATE_FILE,
    CHATGPT_URL,
    VIEWPORT,
    HEADLESS,
)


def open_chatgpt_with_state() -> Tuple[Browser, BrowserContext, Page]:
    """Launch Chromium with saved ChatGPT session."""
    if not os.path.exists(CHATGPT_STATE_FILE):
        raise RuntimeError(
            f"{CHATGPT_STATE_FILE} not found. "
            "Run save_chatgpt_state.py first to log in and save your ChatGPT session."
        )

    playwright = sync_playwright().start()
    browser = playwright.chromium.launch(
        headless=HEADLESS,
        channel="chrome",
        args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
    )
    context = browser.new_context(storage_state=CHATGPT_STATE_FILE, viewport=VIEWPORT)
    page = context.new_page()

    page.goto(CHATGPT_URL)
    page.wait_for_timeout(5000)

    return browser, context, page


def find_element(page: Page, selectors: list, timeout: int = 10000):
    """Try multiple selectors in order, return the first match or None."""
    for selector in selectors:
        try:
            el = page.wait_for_selector(selector, timeout=timeout)
            if el:
                return el
        except Exception:
            continue
    return None


def check_session_valid(page: Page) -> bool:
    """Check if we're still logged in to ChatGPT."""
    login_indicators = [
        'button:has-text("Log in")',
        'button:has-text("Sign up")',
        'a:has-text("Log in")',
        '[data-testid="login-button"]',
    ]
    for selector in login_indicators:
        try:
            el = page.query_selector(selector)
            if el and el.is_visible():
                return False
        except Exception:
            continue

    # Check for the chat input area as a positive signal
    input_selectors = [
        "#prompt-textarea",
        '[data-testid="prompt-textarea"]',
        'div[contenteditable="true"]',
        "textarea",
    ]
    for selector in input_selectors:
        try:
            el = page.query_selector(selector)
            if el:
                return True
        except Exception:
            continue

    return True


def navigate_to_new_chat(page: Page) -> None:
    """Navigate to a new chat on ChatGPT."""
    page.goto(CHATGPT_URL)
    page.wait_for_timeout(3000)

    # Wait for the input area to be ready
    input_selectors = [
        "#prompt-textarea",
        '[data-testid="prompt-textarea"]',
        'div[contenteditable="true"]',
        "textarea",
    ]
    find_element(page, input_selectors, timeout=15000)
    page.wait_for_timeout(1000)


def send_message(page: Page, message: str) -> None:
    """Paste a message into ChatGPT via clipboard and send it."""
    # Focus the input area
    input_selectors = [
        "#prompt-textarea",
        '[data-testid="prompt-textarea"]',
        'div[contenteditable="true"]',
        "textarea",
    ]
    input_el = find_element(page, input_selectors, timeout=15000)
    if not input_el:
        raise RuntimeError("Could not find ChatGPT input area")

    input_el.click()
    page.wait_for_timeout(500)

    # Paste via clipboard (much faster than typing for large prompts)
    page.evaluate(
        """(text) => {
            const el = document.querySelector('#prompt-textarea')
                || document.querySelector('[data-testid="prompt-textarea"]')
                || document.querySelector('div[contenteditable="true"]')
                || document.querySelector('textarea');
            if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
                const nativeSetter = Object.getOwnPropertyDescriptor(
                    window.HTMLTextAreaElement.prototype, 'value'
                ).set;
                nativeSetter.call(el, text);
                el.dispatchEvent(new Event('input', { bubbles: true }));
            } else {
                el.focus();
                el.textContent = text;
                el.dispatchEvent(new Event('input', { bubbles: true }));
            }
        }""",
        message,
    )
    page.wait_for_timeout(1000)

    # Click send button
    send_selectors = [
        '[data-testid="send-button"]',
        'button[aria-label="Send prompt"]',
        'button[aria-label="Send"]',
        'button:has(svg path[d*="M15.192"])',
        'button:has(> svg):not([aria-label="Attach"])',
    ]
    send_btn = find_element(page, send_selectors, timeout=5000)
    if send_btn:
        send_btn.click()
    else:
        # Fallback: press Enter
        input_el.press("Enter")

    page.wait_for_timeout(2000)


def wait_for_response_complete(page: Page, timeout: int = 300) -> str:
    """
    Wait for ChatGPT to finish generating its response.

    Uses layered detection:
    1. Wait for "stop generating" button to appear then disappear
    2. Fallback: poll response text for stability (no changes for 6s)

    Returns the response text.
    """
    # Wait a moment for generation to start
    page.wait_for_timeout(3000)

    stop_selectors = [
        '[data-testid="stop-button"]',
        'button[aria-label="Stop generating"]',
        'button:has-text("Stop generating")',
        'button:has(rect[fill="currentColor"])',
    ]

    # Phase 1: Try to detect the stop button appearing
    stop_found = False
    for selector in stop_selectors:
        try:
            page.wait_for_selector(selector, timeout=10000)
            stop_found = True
            break
        except Exception:
            continue

    if stop_found:
        # Wait for stop button to disappear (generation complete)
        for selector in stop_selectors:
            try:
                page.wait_for_selector(
                    selector, state="detached", timeout=timeout * 1000
                )
                break
            except Exception:
                continue
        page.wait_for_timeout(2000)
    else:
        # Phase 2: Fallback - poll for text stability
        print("  Stop button not detected, falling back to text stability check...")

    # Text stability check (works as both fallback and confirmation)
    response_selectors = [
        '[data-message-author-role="assistant"]',
        ".markdown",
        ".agent-turn",
        '[class*="message"]',
    ]

    last_text = ""
    stable_count = 0
    start_time = time.time()

    while time.time() - start_time < timeout:
        current_text = ""
        for selector in response_selectors:
            try:
                elements = page.query_selector_all(selector)
                if elements:
                    # Get the last (most recent) response
                    current_text = elements[-1].inner_text()
                    break
            except Exception:
                continue

        if current_text and current_text == last_text:
            stable_count += 1
            if stable_count >= 3:  # Stable for 6 seconds (3 * 2s)
                break
        else:
            stable_count = 0

        last_text = current_text
        time.sleep(random.uniform(2.0, 3.0))

    return last_text


def detect_and_download_csv(
    page: Page, context: BrowserContext, batch_number: int, output_dir: str
) -> Optional[str]:
    """
    Try to download the scored CSV from ChatGPT's response.

    Fallback chain:
    1. Sandbox download link
    2. Code block extraction
    3. Save raw response for manual review

    Returns the path to the saved file, or None.
    """
    os.makedirs(output_dir, exist_ok=True)
    target_path = os.path.join(output_dir, f"scored_{batch_number}.csv")

    # Strategy 1: Find and click a download link
    download_selectors = [
        'a[href*="sandbox"]',
        "a[download]",
        'a:has-text(".csv")',
        'a:has-text("Download")',
        'a:has-text("scored_")',
    ]

    for selector in download_selectors:
        try:
            link = page.query_selector(selector)
            if link and link.is_visible():
                # Use Playwright download handling
                with page.expect_download(timeout=30000) as download_info:
                    link.click()
                download = download_info.value
                download.save_as(target_path)
                print(f"  Downloaded CSV via link to {target_path}")
                return target_path
        except Exception:
            continue

    # Strategy 2: Extract CSV from code blocks
    csv_content = _extract_csv_from_code_blocks(page)
    if csv_content:
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(csv_content)
        print(f"  Extracted CSV from code block to {target_path}")
        return target_path

    # Strategy 3: Save raw response for manual review
    raw_path = os.path.join(output_dir, f"raw_response_{batch_number}.txt")
    response_text = _get_last_response_text(page)
    if response_text:
        with open(raw_path, "w", encoding="utf-8") as f:
            f.write(response_text)
        print(f"  No CSV found. Saved raw response to {raw_path}")

    return None


def _extract_csv_from_code_blocks(page: Page) -> Optional[str]:
    """Extract CSV content from code blocks in the response."""
    code_selectors = [
        '[data-message-author-role="assistant"] code',
        ".markdown code",
        "pre code",
        "code",
    ]

    for selector in code_selectors:
        try:
            blocks = page.query_selector_all(selector)
            for block in reversed(blocks):  # Check newest first
                text = block.inner_text().strip()
                # Heuristic: looks like CSV if it has commas and id/fit_score header
                if "id" in text.lower() and "fit_score" in text.lower():
                    return text
        except Exception:
            continue

    # Also try to find CSV-like content in the plain response text
    response_text = _get_last_response_text(page)
    if response_text:
        csv_match = _find_csv_in_text(response_text)
        if csv_match:
            return csv_match

    return None


def _find_csv_in_text(text: str) -> Optional[str]:
    """Try to find CSV-formatted content in plain text."""
    lines = text.strip().split("\n")
    csv_lines = []
    in_csv = False

    for line in lines:
        stripped = line.strip()
        # CSV header detection
        if not in_csv and "id" in stripped.lower() and "fit_score" in stripped.lower():
            in_csv = True
            csv_lines.append(stripped)
        elif in_csv:
            # Stop if we hit an empty line or non-CSV-looking content
            if not stripped or (
                not re.match(r"^[\d]", stripped) and len(csv_lines) > 1
            ):
                break
            csv_lines.append(stripped)

    if len(csv_lines) > 1:
        return "\n".join(csv_lines)
    return None


def _get_last_response_text(page: Page) -> str:
    """Get the text of the last assistant response."""
    response_selectors = [
        '[data-message-author-role="assistant"]',
        ".markdown",
        ".agent-turn",
    ]
    for selector in response_selectors:
        try:
            elements = page.query_selector_all(selector)
            if elements:
                return elements[-1].inner_text()
        except Exception:
            continue
    return ""
