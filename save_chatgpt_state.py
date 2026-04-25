import json
import os

from playwright.sync_api import sync_playwright

from config import CHATGPT_STATE_FILE, CHATGPT_URL


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            channel="chrome",
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context()
        page = context.new_page()

        page.goto(CHATGPT_URL)

        print(">>> Log in to ChatGPT in this window.")
        print(">>> After you see the chat interface, press Enter in the terminal.")
        input("Press Enter here AFTER you finish logging in...")

        # Save cookies + localStorage
        os.makedirs(os.path.dirname(CHATGPT_STATE_FILE), exist_ok=True)
        context.storage_state(path=CHATGPT_STATE_FILE)

        # Extract the access token from within the real browser session so we never
        # need to make a bare-requests call to /api/auth/session (blocked by Cloudflare).
        token = page.evaluate("""
            async () => {
                try {
                    const resp = await fetch('/api/auth/session');
                    const data = await resp.json();
                    return data.accessToken || null;
                } catch(e) {
                    return null;
                }
            }
        """)

        if token:
            with open(CHATGPT_STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
            state["access_token"] = token
            with open(CHATGPT_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)
            print(f"Saved login state + access token to {CHATGPT_STATE_FILE}")
        else:
            print(f"Saved login state to {CHATGPT_STATE_FILE}")
            print("Warning: could not capture access token. codex_scorer.py may fail.")

        browser.close()


if __name__ == "__main__":
    main()
