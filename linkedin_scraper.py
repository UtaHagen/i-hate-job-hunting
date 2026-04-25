import os
import random
import time
from typing import List, Dict, Tuple

from playwright.sync_api import sync_playwright, Page, Browser

from config import (
    LINKEDIN_SEARCH_URL,
    STATE_FILE,
    VIEWPORT,
    HEADLESS,
)
from parsers import (
    extract_title_company_from_card,
    extract_description_from_page,
    job_mentions_no_sponsorship,
)

# Page type detection and selector maps
PAGE_TYPES = {
    "search": {
        # Anchor on the dismiss button (semantic, survives CSS-class renames)
        "card": 'div[role="button"]:has(button[aria-label^="Dismiss "])',
        "click_target": None,  # the card div IS the button — click it directly
        "detail_panel": (
            'span[data-testid="expandable-text-box"], '
            'div[data-view-name="job-details"], '
            '.jobs-search__job-details, '
            '.job-details-jobs-unified-top-card__job-title'
        ),
        "next_button": 'button[data-testid="pagination-controls-next-button-visible"]',
    },
    "similar": {
        "card": "div[data-job-id].job-card-container",
        "click_target": "a.job-card-container__link",
        "detail_panel": ".jobs-search__job-details",
        "next_button": 'button[aria-label="View next page"]',
    },
}


def detect_page_type(url: str) -> str:
    """Detect LinkedIn page type from URL."""
    if "collections/similar-jobs" in url or "collections/" in url:
        return "similar"
    return "search"


def open_linkedin_with_state() -> Tuple[Browser, Page]:
    """Launch Chromium with saved LinkedIn session and navigate to search URL."""
    if not os.path.exists(STATE_FILE):
        raise RuntimeError(
            f"{STATE_FILE} not found. Run save_state.py first to log in and save your LinkedIn session."
        )

    playwright = sync_playwright().start()
    browser = playwright.chromium.launch(headless=HEADLESS, args=["--start-maximized"])

    context = browser.new_context(storage_state=STATE_FILE, viewport=VIEWPORT)
    page = context.new_page()

    page.goto(LINKEDIN_SEARCH_URL)
    page.wait_for_timeout(5000)  # initial load buffer

    return browser, page


def scrape_current_page(
    page: Page, page_index: int, start_job_id: int
) -> Tuple[List[Dict], int]:
    """
    Scrape the current LinkedIn search results page.

    Returns:
        (rows, next_job_id)
    """
    print(f"\n=== Scraping page {page_index} ===")
    rows: List[Dict] = []
    job_id = start_job_id

    page_type = detect_page_type(page.url)
    selectors = PAGE_TYPES[page_type]
    print(f"Page type: {page_type}")

    if page_type == "search":
        # Scroll to bottom and back to top to trigger lazy-column rendering
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(2000)
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(1000)

    job_cards = page.query_selector_all(selectors["card"])
    print(f"Found {len(job_cards)} job cards on page {page_index}")

    for idx, card in enumerate(job_cards, start=1):
        try:
            # Click card to load description in the right panel (no page navigation)
            button = (card.query_selector(selectors["click_target"]) if selectors["click_target"] else None) or card
            button.scroll_into_view_if_needed()
            button.click()

            try:
                page.wait_for_selector(selectors["detail_panel"], timeout=10000)
            except Exception:
                page.wait_for_timeout(5000)

            title, company = extract_title_company_from_card(card, idx, page_type)
            description = extract_description_from_page(page)

            link_el = page.query_selector('link[rel="canonical"]')
            link = (
                link_el.get_attribute("href")
                if link_el and link_el.get_attribute("href")
                else page.url
            )

            print(f"[{idx}] {title} at {company}")

            if not description:
                print("  -> No description, skipping.")
                continue
            if "intern" in title.lower():
                print("  -> Mentions intern. Skipping.")
                continue
            if "consulting" in description or "Consulting" in description:
                print("  -> consulting job. Skipping.")
                continue
            if job_mentions_no_sponsorship(description):
                print("  -> Mentions no sponsorship / citizens-only. Skipping.")
                continue

            rows.append(
                {
                    "job_id": job_id,
                    "title": title,
                    "company": company,
                    "link": link,
                    "description": description,
                }
            )
            job_id += 1
            time.sleep(random.uniform(1.6, 3.4))

        except Exception as e:
            print(f"Error on job card {idx} on page {page_index}: {e}")
            continue

    return rows, job_id


def click_next_page(page: Page) -> bool:
    """
    Click the 'Next' button in LinkedIn pagination.

    Returns:
        True if we successfully clicked to a next page,
        False if there is no next page.
    """
    try:
        page_type = detect_page_type(page.url)
        selectors = PAGE_TYPES[page_type]

        next_button = page.query_selector(selectors["next_button"])
        if not next_button:
            print("No 'Next' button found. Probably last page.")
            return False

        next_button.scroll_into_view_if_needed()
        next_button.click()

        # Wait a bit for new results to load
        page.wait_for_timeout(random.randint(3000, 5000))

        return True

    except Exception as e:
        print(f"Error while trying to click 'Next': {e}")
        return False
