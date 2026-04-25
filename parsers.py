from playwright.sync_api import Page, ElementHandle
import random


def job_mentions_no_sponsorship(text: str) -> bool:
    """Return True if the description clearly says they do NOT sponsor."""
    t = text.lower()

    # “no sponsorship” style phrases
    if "sponsor" in t or "sponsorship" in t:
        if any(
            phrase in t
            for phrase in [
                "unable to offer visa sponsorship",
                "not provide sponsorship",
                "no sponsorship",
                "does not provide sponsorship",
                "cannot sponsor",
                "unable to sponsor",
                "will not sponsor",
                "not open to visa sponsorship",
            ]
        ):
            return True

    # “citizens/GC only” hints
    if any(
        phrase in t
        for phrase in [
            "us citizens only",
            "must be a us citizen",
            "only us citizens",
            "green card holders only",
            "permanent resident only",
        ]
    ):
        return True

    return False


def extract_title_company_from_card(
    card: ElementHandle, idx: int, page_type: str = "search"
) -> tuple[str, str]:
    """
    Extract title and company from the LEFT-SIDE job card.

    page_type="search"  -> uses p tag layout
    page_type="similar" -> uses entity lockup layout (link + subtitle)
    """
    title = "Unknown title"
    company = "Unknown company"

    if page_type == "similar":
        title_link = card.query_selector("a.job-card-container__link")
        subtitle = card.query_selector(".artdeco-entity-lockup__subtitle span")

        if title_link:
            raw = title_link.inner_text().strip()
            for suffix in [" with verification", "with verification"]:
                if raw.lower().endswith(suffix.lower()):
                    raw = raw[: -len(suffix)].strip()
            title = raw

        if subtitle:
            company = subtitle.inner_text().strip()

    else:  # search
        # Dismiss button aria-label is always clean: "Dismiss {title} job"
        # Using it as primary avoids the "Selected, " prefix LinkedIn adds to the
        # currently-selected card's span text.
        dismiss_btn = card.query_selector('button[aria-label^="Dismiss "]')
        if dismiss_btn:
            raw = dismiss_btn.get_attribute("aria-label") or ""
            raw = raw.removeprefix("Dismiss ").removesuffix(" job").strip()
            if raw:
                title = raw

        if not title or title == "Unknown title":
            # Fallback: span.c09e0d60 is the visible title span
            title_span = card.query_selector("span.c09e0d60")
            if title_span:
                t = title_span.inner_text().strip()
                if t.startswith("Selected, "):
                    t = t[len("Selected, "):]
                title = t or title

        # Company: second <p> in the card is the plain-text company name
        p_tags = card.query_selector_all("p")
        if len(p_tags) > 1:
            company = p_tags[1].inner_text().strip()

    return title, company


def extract_description_from_page(page: Page) -> str:
    """
    Extract the job description from the RIGHT-SIDE detail panel.

    Handles two layouts:
    - Search results: expandable-text-box / show-more-less-html
    - Similar jobs: #job-details / jobs-description-content__text
    """
    description = ""

    try:
        # Wait for any likely description container
        page.wait_for_selector(
            'span[data-testid="expandable-text-box"], '
            'div[data-view-name="job-details-description"] .show-more-less-html__markup, '
            "div.show-more-less-html__markup, "
            "#job-details, "
            ".jobs-description-content__text",
            timeout=10000,
        )

        # Strategy 1: Search results layout (expandable text box)
        desc_span = page.query_selector('span[data-testid="expandable-text-box"]')
        if desc_span:
            description = desc_span.inner_text().strip()
        else:
            desc_el = page.query_selector(
                'div[data-view-name="job-details-description"] .show-more-less-html__markup'
            ) or page.query_selector("div.show-more-less-html__markup")
            if desc_el:
                description = desc_el.inner_text().strip()

        # Strategy 2: Similar jobs layout (#job-details)
        if not description:
            job_details = page.query_selector("#job-details")
            if job_details:
                description = job_details.inner_text().strip()

        if not description:
            desc_content = page.query_selector(".jobs-description-content__text")
            if desc_content:
                description = desc_content.inner_text().strip()

        # Try to click "... more" once (search results layout)
        # LinkedIn's new HTML has a typo: "expandle" instead of "expandable" — handle both.
        more_btn = page.query_selector(
            'button[data-testid="expandable-text-button"], '
            'button[data-testid="expandle-text-button"]'
        )
        if more_btn:
            try:
                more_btn.scroll_into_view_if_needed()
                more_btn.click(timeout=3000, force=True)

                page.wait_for_timeout(random.randint(2000, 4000))

                expanded_span = page.query_selector(
                    'span[data-testid="expandable-text-box"]'
                )
                if expanded_span:
                    description = expanded_span.inner_text().strip()
                else:
                    desc_el = page.query_selector(
                        'div[data-view-name="job-details-description"] .show-more-less-html__markup'
                    ) or page.query_selector("div.show-more-less-html__markup")
                    if desc_el:
                        description = desc_el.inner_text().strip()

            except Exception as click_err:
                print(
                    "  -> Couldn't reliably click '... more'; using visible description only.",
                    click_err,
                )

        # Strip "About the job" header if present
        if description.startswith("About the job"):
            description = description[len("About the job") :].strip()

    except Exception as e:
        print(f"  -> Could not extract description: {e}")
        description = ""

    return description
